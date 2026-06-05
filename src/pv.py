#!/usr/bin/env python3
"""卫星图像下载工具 - 高德POI搜索+多源卫星瓦片下载（增强版）

功能特性：
✓ 高德POI自动搜索精准坐标
✓ 多地图服务支持（高德/百度/天地图）
✓ 批量并发处理加速
✓ 断点续传（跳过已完成图片）
✓ 图片质量检测（自动识别模糊/无效图片）
✓ 多城市支持
"""

import logging
import math
import os
import sys
import json
import random
import time
import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from typing import Optional, Tuple, Dict, List
from dataclasses import dataclass
from enum import Enum

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from io import BytesIO
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

BASE_DIR       = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR     = os.path.join(BASE_DIR, "config")
DATA_DIR       = os.path.join(BASE_DIR, "data")
OUTPUT_DIR     = os.path.join(BASE_DIR, "output", "rooftop_images")

COMPANIES_FILE = os.path.join(CONFIG_DIR, "companies.txt")
COORDS_FILE    = os.path.join(DATA_DIR, "coords.json")
QUALITY_LOG    = os.path.join(DATA_DIR, "quality_log.json")
PROGRESS_FILE  = os.path.join(DATA_DIR, "progress.json")
CORRECTED_COORDS_FILE = os.path.join(DATA_DIR, "corrected_coords.json")

ZOOM_OUTPUT  = 18
GRID_OUTPUT  = 3
MAX_WORKERS  = 12
BATCH_SIZE   = 3
REQUEST_DELAY = 0.1

def get_api_key(key_name: str) -> Optional[str]:
    """安全获取API密钥（从 .env 文件加载）"""
    try:
        from .utils import load_env
    except ImportError:
        from utils import load_env
    load_env()
    
    key = os.environ.get(key_name)
    if not key:
        logger.warning(f"未设置环境变量: {key_name}，请在 config/.env 中配置")
    return key

AMAP_KEY = get_api_key("AMAP_API_KEY")
BAIDU_KEY = get_api_key("BAIDU_API_KEY")  
TIANDITU_KEY = get_api_key("TIANDITU_API_KEY") or get_api_key("OPENCLAWTXL_API_KEY")

class QualityLevel(Enum):
    EXCELLENT = "excellent"
    GOOD = "good"
    ACCEPTABLE = "acceptable"
    POOR = "poor"
    INVALID = "invalid"


# 质量评分阈值与归一化参数（归一化到 0-100 后按 0.3/0.4/0.3 加权）
# 这些参考值基于真实卫星瓦片图（768x768 RGB）的统计分布：
#   - blur_score (mean abs diff after GaussianBlur r=5): 5-25
#   - variance_score (灰度方差): 1000-5000
#   - laplacian_var (拉普拉斯方差): 200-15000
QUALITY_BLUR_REF      = 15.0   # 模糊度参考值
QUALITY_VARIANCE_REF  = 2500.0 # 方差参考值（达到此值认为纹理丰富）
QUALITY_LAPLACIAN_REF = 500.0  # 拉普拉斯方差参考值

QUALITY_THRESHOLDS = {
    QualityLevel.EXCELLENT:  75.0,
    QualityLevel.GOOD:       55.0,
    QualityLevel.ACCEPTABLE: 35.0,
    QualityLevel.POOR:       20.0,
    # 低于 20 为 INVALID
}


def analyze_image_quality(image: Image.Image) -> "QualityResult":
    """对卫星瓦片图做三维度质量评估，返回 QualityResult

    三个维度按 0.3/0.4/0.3 加权后归一化到 0-100，再按阈值映射到 QualityLevel
    """
    from scipy.ndimage import gaussian_filter, laplace
    img_array = np.array(image.convert("RGB"))
    gray = np.mean(img_array, axis=2).astype(float)

    # 1) 模糊度：原图与高斯模糊后图的平均绝对差
    blurred = gaussian_filter(gray, sigma=5)
    blur_score = float(np.mean(np.abs(gray - blurred)))

    # 2) 灰度方差：反映纹理/对比度
    variance_score = float(np.var(gray))

    # 3) 拉普拉斯方差：反映边缘/锐度
    lap = laplace(gray)
    laplacian_var = float(np.var(lap))

    # 归一化到 0-100
    blur_norm      = max(0.0, min(100.0, (blur_score      / QUALITY_BLUR_REF)      * 100.0))
    variance_norm  = max(0.0, min(100.0, (variance_score  / QUALITY_VARIANCE_REF)  * 100.0))
    laplacian_norm = max(0.0, min(100.0, (laplacian_var   / QUALITY_LAPLACIAN_REF) * 100.0))

    score = blur_norm * 0.3 + variance_norm * 0.4 + laplacian_norm * 0.3

    # 按阈值映射到等级
    if score >= QUALITY_THRESHOLDS[QualityLevel.EXCELLENT]:
        level = QualityLevel.EXCELLENT
    elif score >= QUALITY_THRESHOLDS[QualityLevel.GOOD]:
        level = QualityLevel.GOOD
    elif score >= QUALITY_THRESHOLDS[QualityLevel.ACCEPTABLE]:
        level = QualityLevel.ACCEPTABLE
    elif score >= QUALITY_THRESHOLDS[QualityLevel.POOR]:
        level = QualityLevel.POOR
    else:
        level = QualityLevel.INVALID

    details = (f"blur={blur_score:.1f}({blur_norm:.0f}) "
               f"var={variance_score:.0f}({variance_norm:.0f}) "
               f"lap={laplacian_var:.0f}({laplacian_norm:.0f})")
    return QualityResult(
        level=level, score=score,
        blur_score=blur_score, variance_score=variance_score,
        laplacian_var=laplacian_var, details=details,
    )


@dataclass
class QualityResult:
    level: QualityLevel
    score: float
    blur_score: float
    variance_score: float
    laplacian_var: float
    details: str

TILE_SERVERS = {
    "amap": [
        "https://webst01.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst03.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst04.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
    ],
    "baidu": [
        "http://online0.map.bdimg.com/tile/?qt=tile&x={x}&y={y}&z={z}&styles=sl",
        "http://online1.map.bdimg.com/tile/?qt=tile&x={x}&y={y}&z={z}&styles=sl",
        "http://online2.map.bdimg.com/tile/?qt=tile&x={x}&y={y}&z={z}&styles=sl",
        "http://online3.map.bdimg.com/tile/?qt=tile&x={x}&y={y}&z={z}&styles=sl",
    ],
    "tianditu": [
        "http://t0.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&format=tiles&tk={key}",
        "http://t1.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&format=tiles&tk={key}",
        "http://t2.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&format=tiles&tk={key}",
        "http://t3.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&format=tiles&tk={key}",
    ]
}

TILE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://www.amap.com/",
    "Accept": "image/webp,image/apng,image/*,*/*;q=0.8",
}

CITY_CONFIG = {
    "上海": {"citycode": "021", "adcode": "310000"},
    "北京": {"citycode": "010", "adcode": "110000"},
    "广州": {"citycode": "020", "adcode": "440100"},
    "深圳": {"citycode": "0755", "adcode": "440300"},
    "杭州": {"citycode": "0571", "adcode": "330100"},
    "南京": {"citycode": "025", "adcode": "320000"},
}

# 各地图源的 Referer（用于瓦片下载）
SOURCE_REFERER = {
    "amap":     "https://www.amap.com/",
    "baidu":    "https://map.baidu.com/",
    "tianditu": "http://www.tianditu.gov.cn/",
}

# 会话缓存：避免每次瓦片请求都建立新连接，复用连接池
_SESSION_CACHE: Dict[str, requests.Session] = {}


def _get_session(source: str) -> requests.Session:
    """获取（或创建）指定地图源的 HTTP 会话，复用 TCP 连接池"""
    if source not in _SESSION_CACHE:
        session = requests.Session()
        session.headers.update(TILE_HEADERS)
        # 适配默认 Referer
        if source in SOURCE_REFERER:
            session.headers["Referer"] = SOURCE_REFERER[source]
        # 适度扩大连接池，避免高并发时被单连接阻塞
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=MAX_WORKERS,
            pool_maxsize=MAX_WORKERS * 2,
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        _SESSION_CACHE[source] = session
    return _SESSION_CACHE[source]

def load_companies() -> List[str]:
    if not os.path.exists(COMPANIES_FILE):
        logger.error(f"企业配置文件不存在: {COMPANIES_FILE}")
        sys.exit(1)
    companies = []
    with open(COMPANIES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                companies.append(line)
    logger.info(f"已加载 {len(companies)} 家企业")
    return companies


# #9 字体 LRU 缓存：避免每次标注都触发文件系统 IO
@lru_cache(maxsize=16)
def find_chinese_font(size: int):
    """返回指定字号的中文字体对象，命中缓存直接返回

    缓存键为 size；同 size 多次调用只读一次磁盘。
    """
    for path in [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except (OSError, ValueError) as e:
                logger.debug(f"加载字体失败 {path}: {e}")
                continue
    return ImageFont.load_default()


# #3 Web Mercator 投影下指定纬度/缩放级别的米/像素
M_PER_PX_AT_EQUATOR = 156543.03392

def meters_per_pixel(lat: float, zoom: int) -> float:
    """Web Mercator 投影下，指定纬度/缩放级别的米/像素"""
    return M_PER_PX_AT_EQUATOR * math.cos(math.radians(lat)) / (2 ** zoom)

def load_coords() -> Dict:
    if not os.path.exists(COORDS_FILE):
        logger.warning(f"坐标文件不存在: {COORDS_FILE}，将使用POI搜索获取坐标")
        return {}
    with open(COORDS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_coords(coords: Dict) -> None:
    os.makedirs(os.path.dirname(COORDS_FILE), exist_ok=True)
    with open(COORDS_FILE, "w", encoding="utf-8") as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)

# 文件级互斥锁：保护并发线程同时写入 progress.json / quality_log.json / corrected_coords.json
_FILE_LOCKS: Dict[str, threading.Lock] = {}
_FILE_LOCKS_GUARD = threading.Lock()


def _file_lock(path: str) -> threading.Lock:
    """获取（或惰性创建）指定文件路径对应的写锁"""
    with _FILE_LOCKS_GUARD:
        lock = _FILE_LOCKS.get(path)
        if lock is None:
            lock = threading.Lock()
            _FILE_LOCKS[path] = lock
        return lock


def _atomic_write_json(path: str, data) -> None:
    """原子写入 JSON：先写临时文件再 os.replace，避免并发/中断造成损坏"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _safe_read_json(path: str, default):
    """读取 JSON，文件损坏时记录警告并返回 default（不抛出）"""
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError) as e:
        logger.warning(f"JSON文件损坏，已使用默认值: {path} - {e}")
        # 备份损坏文件，便于事后排查（#11 加纳秒后缀，避免同秒多次损坏时备份相互覆盖）
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000_000:09d}"
            backup = f"{path}.corrupted.{stamp}"
            os.replace(path, backup)
            logger.warning(f"损坏文件已备份: {backup}")
        except OSError:
            pass
        return default


def load_corrected_coords() -> Dict:
    return _safe_read_json(CORRECTED_COORDS_FILE, {})


def load_progress(progress_file: str = None) -> Dict:
    progress_file = progress_file or PROGRESS_FILE
    return _safe_read_json(progress_file, {})


def save_progress(progress: Dict, progress_file: str = None) -> None:
    progress_file = progress_file or PROGRESS_FILE
    with _file_lock(progress_file):
        _atomic_write_json(progress_file, progress)


def is_image_completed(company: str, idx: int, output_dir: str = None, progress_file: str = None) -> bool:
    output_dir = output_dir or OUTPUT_DIR
    progress_file = progress_file or PROGRESS_FILE
    img_path = os.path.join(output_dir, f"{idx:02d}_{company}.jpg")
    progress = load_progress(progress_file)

    if os.path.exists(img_path):
        file_hash = calculate_file_hash(img_path)
        progress_key = f"{idx:02d}_{company}"

        if progress.get(progress_key) == file_hash:
            return True

    return False

def should_regenerate_image(quality, force_regenerate: bool) -> bool:
    """是否需要重新生成图片：force 模式强制重生成，或质量低于 acceptable"""
    if force_regenerate:
        return True
    if quality is None:
        return False
    try:
        from enum import Enum
        if isinstance(quality.level, Enum):
            level = quality.level
        else:
            level = quality.level
        return level in (QualityLevel.POOR, QualityLevel.INVALID)
    except (AttributeError, TypeError):
        return False


# 质量等级对应的图标（与 _draw_quality_badge 同源）
_QUALITY_ICONS = {
    QualityLevel.EXCELLENT:  ("🟢", "excellent"),
    QualityLevel.GOOD:       ("🔵", "good"),
    QualityLevel.ACCEPTABLE: ("🟡", "acceptable"),
    QualityLevel.POOR:       ("🟠", "poor"),
    QualityLevel.INVALID:    ("🔴", "invalid"),
}

def log_quality_result(company: str, idx: int, quality, quality_log: Optional[str] = None) -> None:
    """追加一条质量记录到 quality_log.json（带文件锁 + 原子写入）"""
    quality_log = quality_log or QUALITY_LOG
    icon, level_name = _QUALITY_ICONS.get(
        quality.level, ("⚪", "unknown")
    )
    entry = {
        "ts":        time.strftime("%Y-%m-%d %H:%M:%S"),
        "company":   company,
        "idx":       idx,
        "level":     level_name,
        "score":     round(quality.score, 2),
        "icon":      icon,
        "blur":      round(quality.blur_score, 2),
        "variance":  round(quality.variance_score, 2),
        "laplacian": round(quality.laplacian_var, 2),
        "details":   quality.details,
    }
    try:
        log = _safe_read_json(quality_log, default=[])
    except (OSError, ValueError):
        log = []
    # 兼容旧版 dict 格式：自动迁移为 list
    if isinstance(log, dict):
        log = list(log.values())
    elif not isinstance(log, list):
        log = []
    log.append(entry)
    _atomic_write_json(quality_log, log)

def calculate_file_hash(file_path: str) -> str:
    sha256 = hashlib.sha256()
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            sha256.update(chunk)
    return sha256.hexdigest()

def mark_image_completed(company: str, idx: int, output_dir: str = None, progress_file: str = None) -> None:
    output_dir = output_dir or OUTPUT_DIR
    progress_file = progress_file or PROGRESS_FILE
    img_path = os.path.join(output_dir, f"{idx:02d}_{company}.jpg")
    if os.path.exists(img_path):
        file_hash = calculate_file_hash(img_path)
        progress = load_progress(progress_file)
        progress[f"{idx:02d}_{company}"] = file_hash
        save_progress(progress, progress_file)

def _parse_poi_response(resp: requests.Response, company_name: str) -> Optional[Dict]:
    """解析 POI 搜索响应，失败时打印调试信息"""
    try:
        return resp.json()
    except ValueError as e:
        preview = resp.text[:200].replace("\n", " ")
        logger.error(
            f"高德POI响应非JSON: {company_name} | status={resp.status_code} | "
            f"err={e} | body[:200]={preview!r}"
        )
        return None


def search_poi_amap(company_name: str, city: str = "上海") -> Optional[Tuple[float, float]]:
    url = "https://restapi.amap.com/v3/place/text"
    params = {
        "key": AMAP_KEY,
        "keywords": company_name,
        "city": city,
        "citylimit": "true",
        "offset": "1",
        "output": "JSON",
        "extensions": "base"
    }

    try:
        session = _get_session("amap")
        resp = session.get(url, params=params, timeout=10)
        data = _parse_poi_response(resp, company_name)

        if data and data.get("status") == "1" and data.get("pois"):
            poi = data["pois"][0]
            location = poi.get("location", "")
            if location:
                lng, lat = map(float, location.split(","))
                logger.info(f"✓ 高德POI找到: {poi.get('name', company_name)} ({lat:.6f}, {lng:.6f})")
                return (lat, lng)

        if data:
            logger.warning(
                f"高德POI未找到: {company_name} (城市: {city}, "
                f"status={data.get('status')}, info={data.get('info')})"
            )

        for fallback_city in CITY_CONFIG.keys():
            if fallback_city != city:
                params["city"] = fallback_city
                try:
                    resp_fallback = session.get(url, params=params, timeout=10)
                    data_fallback = _parse_poi_response(resp_fallback, company_name)
                    if data_fallback and data_fallback.get("status") == "1" and data_fallback.get("pois"):
                        poi_fb = data_fallback["pois"][0]
                        location_fb = poi_fb.get("location", "")
                        if location_fb:
                            lng_fb, lat_fb = map(float, location_fb.split(","))
                            logger.info(f"✓ 在{fallback_city}找到: {poi_fb.get('name', company_name)} ({lat_fb:.6f}, {lng_fb:.6f})")
                            return (lat_fb, lng_fb)
                except (requests.RequestException, ValueError, KeyError):
                    continue

        return None

    except Exception as e:
        logger.error(f"高德POI搜索异常: {company_name} - {e}")
        return None

def get_company_coords(company: str, coords_cache: Dict, city: str = "上海") -> Optional[Tuple[float, float]]:
    cache_key = f"{city}_{company}" if city != "上海" else company
    
    if cache_key in coords_cache:
        lat, lng = coords_cache[cache_key]
        logger.info(f"使用缓存坐标: {company} ({lat:.6f}, {lng:.6f})")
        return (lat, lng)
    
    result = search_poi_amap(company, city)
    if result:
        coords_cache[cache_key] = result
        save_coords(coords_cache)
        return result
    
    return None

def latlng_to_tile(lat: float, lng: float, zoom: int) -> Tuple[int, int]:
    n = 2 ** zoom
    x = int((lng + 180) / 360 * n)
    y = int((1 - math.log(
        math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))
    ) / math.pi) / 2 * n)
    return x, y

def download_tile_with_retry(x: int, y: int, zoom: int, source: str = "amap", max_retries: int = 3) -> Optional[Image.Image]:
    for attempt in range(max_retries):
        img = download_tile(x, y, zoom, source)
        if img and np.array(img).std() > 10:
            return img
        time.sleep(0.1 * (attempt + 1))
    return None

def download_tile(x: int, y: int, zoom: int, source: str = "amap") -> Image.Image:
    servers = TILE_SERVERS.get(source, TILE_SERVERS["amap"]).copy()
    random.shuffle(servers)

    session = _get_session(source)

    for url_tpl in servers:
        try:
            if source == "tianditu":
                url = url_tpl.format(x=x, y=y, z=zoom, key=TIANDITU_KEY)
            elif source == "baidu":
                url = url_tpl.format(x=x, y=y, z=zoom - 1)
            else:
                url = url_tpl.format(x=x, y=y, z=zoom)

            resp = session.get(url, timeout=15)

            if resp.status_code == 200 and len(resp.content) > 1000:
                img = Image.open(BytesIO(resp.content)).convert("RGB")
                if np.array(img).std() > 10:
                    return img
                    
        except Exception as e:
            logger.debug(f"瓦片异常 [{source}] ({x},{y}): {e}")
    
    for backup_source in ["baidu", "tianditu"]:
        if backup_source != source:
            backup_img = download_tile_with_retry(x, y, zoom, backup_source, max_retries=2)
            if backup_img and np.array(backup_img).std() > 10:
                logger.info(f"使用备用源 {backup_source} 成功下载瓦片 ({x},{y})")
                return backup_img
    
    logger.warning(f"所有源均失败，使用占位图 ({x},{y})")
    return Image.new("RGB", (256, 256), (128, 128, 128))

def build_tile_image_optimized(lat: float, lng: float, zoom: int, grid: int, source: str = "amap") -> Image.Image:
    cx, cy = latlng_to_tile(lat, lng, zoom)
    half   = grid // 2
    x0, y0 = cx - half, cy - half
    canvas = Image.new("RGB", (256 * grid, 256 * grid))
    
    all_coords = [
        (x0 + col, y0 + row, zoom, col, row)
        for row in range(grid) for col in range(grid)
    ]
    
    def process_batch(batch_coords):
        batch_results = {}
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(batch_coords))) as executor:
            futures = {
                executor.submit(download_tile_with_retry, x, y, z, source): (col, row)
                for x, y, z, col, row in batch_coords
            }
            for future in as_completed(futures):
                col, row = futures[future]
                try:
                    result = future.result(timeout=30)
                    batch_results[(col, row)] = result
                except Exception as e:
                    logger.error(f"批次处理失败 ({col},{row}): {e}")
                    batch_results[(col, row)] = Image.new("RGB", (256, 256), (128, 128, 128))
        return batch_results
    
    for i in range(0, len(all_coords), BATCH_SIZE):
        batch = all_coords[i:i + BATCH_SIZE]
        results = process_batch(batch)
        for (col, row), img in results.items():
            canvas.paste(img, (col * 256, row * 256))
        time.sleep(REQUEST_DELAY)
    
    return canvas

def smart_coordinate_correction(image: Image.Image, lat: float, lng: float, zoom: int = 18) -> Dict:
    """全自动智能坐标校正 - 自动检测并优化到最佳屋顶位置"""
    img_array = np.array(image.convert("RGB"))
    h, w = img_array.shape[:2]
    
    from scipy.ndimage import label, convolve, binary_dilation, binary_erosion
    gray = np.mean(img_array, axis=2).astype(float)
    
    edge_x = convolve(gray, np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]]))
    edge_y = convolve(gray, np.array([[-1, -2, -1], [0, 0, 0], [1, 2, 1]]))
    edge_magnitude = np.sqrt(edge_x**2 + edge_y**2)
    
    r, g, b = img_array[:, :, 0].astype(float), img_array[:, :, 1].astype(float), img_array[:, :, 2].astype(float)

    # #7 np.bool_ 在 numpy>=1.24 已移除，改用 Python 内置 bool
    green_mask = ((g > 65) & (g > r + 8) & (g > b + 8)) & ((g - r > 15) | (g - b > 15))

    water_mask = ((b > r + 8) & (b > g + 8) & (b > 75)) & (np.std(img_array, axis=2) < 40)

    vegetation_index = (g - r) / (g + r + 1e-6)
    strong_green = vegetation_index > 0.15

    natural_mask = green_mask | water_mask | strong_green

    saturation = np.std(img_array, axis=2)
    brightness = np.mean(img_array, axis=2)

    low_sat_gray = (saturation < 25) & (brightness > 70) & (brightness < 200)

    high_texture = edge_magnitude > 10

    building_candidate = (~natural_mask) & (low_sat_gray | high_texture)

    dark_areas = ((r < 95) & (g < 95) & (b < 95)) & (~green_mask)

    bright_uniform = (
        (r > 115) & (r < 235) &
        (g > 115) & (g < 235) &
        (b > 115) & (b < 235) &
        (np.abs(r - g) < 35) & (np.abs(r - b) < 35) &
        (saturation < 40)
    )

    red_roof = (r > 130) & (g < 120) & (b < 120) & (r - g > 20)
    blue_roof = (b > 120) & (r < 110) & (g < 110) & (b - r > 20)

    building_mask = building_candidate | dark_areas | bright_uniform | red_roof | blue_roof
    
    kernel = np.ones((3,3), dtype=bool)
    building_mask = binary_dilation(building_mask, kernel, iterations=4)
    building_mask = binary_erosion(building_mask, kernel, iterations=2)
    
    labeled_buildings, num_buildings = label(building_mask)
    
    building_regions = []
    for build_id in range(1, num_buildings + 1):
        region_mask = (labeled_buildings == build_id)
        coords = np.where(region_mask)
        
        if len(coords[0]) < 80:
            continue
            
        center_y = int(np.median(coords[0]))
        center_x = int(np.median(coords[1]))
        area = len(coords[0])
        
        min_y, max_y = np.min(coords[0]), np.max(coords[0])
        min_x, max_x = np.min(coords[1]), np.max(coords[1])
        bbox_size = (max_x - min_x) * (max_y - min_y)
        
        if bbox_size < 800:
            continue
        
        region_sample = img_array[max(0,center_y-25):min(h,center_y+25), 
                                  max(0,center_x-25):min(w,center_x+25)]
        has_solar = detect_solar_panel_pattern(region_sample) if region_sample.size > 0 else False
        
        avg_brightness = np.mean(img_array[region_mask])
        avg_edge = np.mean(edge_magnitude[region_mask])
        
        building_regions.append({
            "center": (center_x, center_y),
            "area": area,
            "bbox_size": bbox_size,
            "avg_edge": avg_edge,
            "has_solar_panels": has_solar,
            "brightness": avg_brightness,
            "id": build_id,
            "bbox": (min_x, min_y, max_x, max_y)
        })
    
    current_center = (w // 2, h // 2)
    
    is_on_green = bool(green_mask[current_center[1], current_center[0]] or strong_green[current_center[1], current_center[0]])
    is_on_water = bool(water_mask[current_center[1], current_center[0]])
    is_on_building_raw = bool(building_mask[current_center[1], current_center[0]])
    
    check_radius = 35
    y_min_c = max(0, current_center[1] - check_radius)
    y_max_c = min(h, current_center[1] + check_radius)
    x_min_c = max(0, current_center[0] - check_radius)
    x_max_c = min(w, current_center[0] + check_radius)
    
    local_build = building_mask[y_min_c:y_max_c, x_min_c:x_max_c]
    build_ratio = np.sum(local_build) / local_build.size if local_build.size > 0 else 0
    
    is_current_on_building = is_on_building_raw and (build_ratio > 0.2)
    
    needs_correction = (is_on_green or is_on_water or not is_current_on_building) and len(building_regions) > 0
    
    best_region = None
    if needs_correction or not is_current_on_building:
        best_score = float('inf')
        
        for region in building_regions:
            cx, cy = region["center"]
            dist = math.sqrt((cx - current_center[0])**2 + (cy - current_center[1])**2)
            
            score = dist * 1.0
            
            if region["has_solar_panels"]:
                score -= 500
            elif region["area"] > 1500:
                score -= 250
            elif region["bbox_size"] > 25000:
                score -= 150
            
            if dist < 300:
                score -= 120
            elif dist < 450:
                score -= 60
            
            if region["avg_edge"] > 35:
                score -= 70
            
            if score < best_score:
                best_score = score
                best_region = region
        
        if best_region is None and len(building_regions) > 0:
            building_regions.sort(key=lambda x: x["area"], reverse=True)
            best_region = building_regions[0]
    
    corrected_lat = lat
    corrected_lng = lng
    offset_pixels = None
    # #12 边界修正：当 needs_correction=True 但 best_region=None（理论上不应发生，
    # 但 building_regions 全部被 bbox/area 过滤掉时可能），应回退为无校正。
    if needs_correction and best_region is None:
        needs_correction = False

    if needs_correction and best_region:
        offset_x = best_region["center"][0] - current_center[0]
        offset_y = best_region["center"][1] - current_center[1]
        offset_pixels = (offset_x, offset_y)

        # #3 复用公共辅助函数，避免与 M_PER_PX_AT_EQUATOR 常量不同步
        mpp = meters_per_pixel(lat, zoom)
        offset_north = -offset_y * mpp
        offset_east = offset_x * mpp

        earth_radius = 6378137
        corrected_lat = lat + (offset_north / earth_radius) * (180.0 / math.pi)
        corrected_lng = lng + (offset_east / earth_radius) * (180.0 / math.pi) / math.cos(math.radians(lat))
    
    return {
        "needs_correction": needs_correction,
        "original_position": current_center,
        "corrected_position": best_region["center"] if best_region else current_center,
        "building_regions": building_regions,
        "green_mask": green_mask,
        "water_mask": water_mask,
        "building_mask": building_mask,
        "corrected_coords": (corrected_lat, corrected_lng) if needs_correction else (lat, lng),
        "offset_pixels": offset_pixels,
        "num_buildings_found": num_buildings,
        "is_current_on_building": is_current_on_building,
        "best_region_has_solar": best_region["has_solar_panels"] if best_region else False,
        "is_on_green": is_on_green,
        "is_on_water": is_on_water,
        "building_ratio_at_center": round(build_ratio, 3)
    }

def highlight_detected_regions(image: Image.Image, correction_data: Dict) -> Image.Image:
    """框选检测到的区域（人工校正模式带蒙版效果）"""
    img = image.copy()
    
    is_manual_correction = correction_data.get("is_manual_correction", False)
    
    if is_manual_correction:
        corrected_pos = correction_data.get("corrected_position", (image.size[0]//2, image.size[1]//2))
        rx, ry = corrected_pos
        
        img_array = np.array(img).astype(float)
        h, w = img_array.shape[:2]
        
        y_coords, x_coords = np.ogrid[:h, :w]
        dist_sq = (x_coords - rx) ** 2 + (y_coords - ry) ** 2
        
        radius = max(100, min(180, int(image.size[0] / 4)))
        radius_sq = radius ** 2
        
        mask = np.ones((h, w), dtype=float)
        outside = dist_sq > radius_sq
        
        edge_dist = np.sqrt(np.maximum(dist_sq - radius_sq, 0))
        fade_width = radius * 0.35
        fade_mask = np.clip(edge_dist / fade_width, 0, 1)
        
        mask[outside] = 1.0 - (1.0 - 0.40) * fade_mask[outside]
        
        mask_3d = mask[:, :, np.newaxis]
        img_array = (img_array * mask_3d).clip(0, 255).astype(np.uint8)
        img = Image.fromarray(img_array)
    
    overlay = Image.new('RGBA', image.size, (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    
    if is_manual_correction:
        corrected_pos = correction_data.get("corrected_position", (image.size[0]//2, image.size[1]//2))
        rx, ry = corrected_pos
        
        r = max(80, min(150, int(image.size[0] / 4)))
        overlay_draw.ellipse(
            [(rx - r, ry - r), (rx + r, ry + r)],
            fill=None,
            outline=(255, 215, 0, 240),
            width=4
        )
        
        cross = 22
        overlay_draw.line([(rx - cross, ry), (rx + cross, ry)], fill=(255, 140, 0, 250), width=3)
        overlay_draw.line([(rx, ry - cross), (rx, ry + cross)], fill=(255, 140, 0, 250), width=3)
        
        try:
            font_icon = find_chinese_font(24)
            overlay_draw.text((rx - 12, ry - 40), "√", fill=(0, 255, 0, 250), font=font_icon)
        except (OSError, ValueError):
            pass
        
        center_x, center_y = image.size[0] // 2, image.size[1] // 2
        
        overlay_draw.line([(center_x-30, center_y), (center_x+30, center_y)], fill=(100, 100, 100, 180), width=2)
        overlay_draw.line([(center_x, center_y-30), (center_x, center_y+30)], fill=(100, 100, 100, 180), width=2)
        
        overlay_draw.line([(rx-30, ry), (rx+30, ry)], fill=(0, 200, 0, 230), width=3)
        overlay_draw.line([(rx, ry-30), (rx, ry+30)], fill=(0, 200, 0, 230), width=3)
        
        arrow_color = (255, 140, 0, 200)
        draw_line_with_arrow(overlay_draw, center_x, center_y, rx, ry, arrow_color, 2)
        
        mid_x = (center_x + rx) // 2
        mid_y = (center_y + ry) // 2
        try:
            font_corr = find_chinese_font(16)
            
            offset_pix = correction_data.get("offset_pixels", (0, 0))
            corr_text = f"人工 {offset_pix[0]:.0f},{offset_pix[1]:.0f}px"
            
            text_bbox = overlay_draw.textbbox((0, 0), corr_text, font=font_corr)
            text_w = text_bbox[2] - text_bbox[0]
            text_h = text_bbox[3] - text_bbox[1]
            
            pad = 3
            bg_x1 = mid_x + 6
            bg_y1 = mid_y - text_h // 2 - pad
            bg_x2 = bg_x1 + text_w + pad * 2
            bg_y2 = bg_y1 + text_h + pad * 2
            
            overlay_draw.rectangle([bg_x1, bg_y1, bg_x2, bg_y2], fill=(40, 40, 40, 170))
            overlay_draw.text((bg_x1 + pad, bg_y1 + pad), corr_text, fill=(100, 255, 100, 245), font=font_corr)
        except (OSError, ValueError):
            pass
    else:
        building_regions = correction_data.get("building_regions", [])
        
        for region in building_regions:
            cx, cy = region["center"]
            
            outline_color = (255, 165, 0) if region["has_solar_panels"] else (0, 150, 255)
            
            radius = max(40, min(int(math.sqrt(region["area"]) / 2), 150))
            overlay_draw.ellipse(
                [(cx - radius, cy - radius), (cx + radius, cy + radius)],
                fill=None,
                outline=outline_color + (200,),
                width=3
            )
            
            if region["has_solar_panels"]:
                try:
                    font_icon = find_chinese_font(24)
                    overlay_draw.text((cx - 12, cy - 30), "☀️", fill=(255, 215, 0, 220), font=font_icon)
                except (OSError, ValueError):
                    pass
        
        original_pos = correction_data.get("original_position", (image.size[0]//2, image.size[1]//2))
        ox, oy = original_pos
        
        is_on_green = correction_data.get("is_on_green", False)
        is_on_water = correction_data.get("is_on_water", False)
        
        pos_color = (139, 69, 19) if is_on_water else ((34, 139, 34) if is_on_green else (220, 20, 60))
        
        overlay_draw.line([(ox-35, oy), (ox+35, oy)], fill=pos_color + (230,), width=3)
        overlay_draw.line([(ox, oy-35), (ox, oy+35)], fill=pos_color + (230,), width=3)
        overlay_draw.ellipse([(ox-10, oy-10), (ox+10, oy+10)], outline=pos_color + (240,), width=3)
        
        if correction_data.get("needs_correction"):
            corrected_pos = correction_data.get("corrected_position", original_pos)
            rx, ry = corrected_pos
            
            overlay_draw.line([(rx-28, ry), (rx+28, ry)], fill=(0, 180, 0, 230), width=3)
            overlay_draw.line([(rx, ry-28), (rx, ry+28)], fill=(0, 180, 0, 230), width=3)
            overlay_draw.ellipse([(rx-8, ry-8), (rx+8, ry+8)], outline=(0, 200, 0, 250), width=3)
            
            arrow_color = (255, 140, 0, 180)
            draw_line_with_arrow(overlay_draw, ox, oy, rx, ry, arrow_color, 2)
            
            mid_x = (ox + rx) // 2
            mid_y = (oy + ry) // 2
            try:
                font_corr = find_chinese_font(16)
                
                offset_pix = correction_data.get("offset_pixels", (0, 0))
                corr_text = f"→ {offset_pix[0]:.0f},{offset_pix[1]:.0f}px"
                
                text_bbox = overlay_draw.textbbox((0, 0), corr_text, font=font_corr)
                text_w = text_bbox[2] - text_bbox[0]
                text_h = text_bbox[3] - text_bbox[1]
                
                pad = 3
                bg_x1 = mid_x + 6
                bg_y1 = mid_y - text_h // 2 - pad
                bg_x2 = bg_x1 + text_w + pad * 2
                bg_y2 = bg_y1 + text_h + pad * 2
                
                overlay_draw.rectangle([bg_x1, bg_y1, bg_x2, bg_y2], fill=(40, 40, 40, 170))
                overlay_draw.text((bg_x1 + pad, bg_y1 + pad), corr_text, fill=(100, 255, 100, 245), font=font_corr)
            except (OSError, ValueError):
                pass
    
    img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
    return img

def draw_line_with_arrow(draw, x1, y1, x2, y2, color, width):
    """绘制带箭头的线"""
    draw.line([(x1, y1), (x2, y2)], fill=color, width=width)
    
    angle = math.atan2(y2 - y1, x2 - x1)
    arrow_len = 12
    arrow_angle = math.pi / 6
    
    ax1 = x2 - arrow_len * math.cos(angle - arrow_angle)
    ay1 = y2 - arrow_len * math.sin(angle - arrow_angle)
    ax2 = x2 - arrow_len * math.cos(angle + arrow_angle)
    ay2 = y2 - arrow_len * math.sin(angle + arrow_angle)
    
    draw.polygon([(x2, y2), (ax1, ay1), (ax2, ay2)], fill=color)

def detect_solar_panel_pattern(region: np.ndarray) -> bool:
    """检测太阳能光伏板特征模式"""
    if region.size == 0 or len(region.shape) < 2:
        return False
    
    if len(region.shape) == 3:
        gray = np.mean(region, axis=2)
    else:
        gray = region.astype(float)
    
    if gray.shape[0] < 10 or gray.shape[1] < 10:
        return False
    
    lines = []
    for i in range(gray.shape[0]):
        line = gray[i, :]
        if len(line) > 10:
            diff = np.abs(np.diff(line))
            transitions = np.sum(diff > 20)
            if transitions > 5:
                lines.append(transitions)
    
    if len(lines) > len(gray) * 0.3:
        return True
    
    var_along_rows = np.var(gray, axis=1)
    var_along_cols = np.var(gray, axis=0)
    
    if (np.mean(var_along_rows) > 300 and 
        np.std(var_along_rows) > 100 and
        abs(np.mean(var_along_rows) - np.mean(var_along_cols)) < 200):
        return True
    
    return False


# ---------- 标注系统辅助函数 ----------

def _nice_round(value: float) -> int:
    """把任意正数四舍五入到 1/2/5 × 10^n"""
    if value <= 0:
        return 1
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    frac = value / base
    if frac < 1.5:
        return int(1 * base)
    if frac < 3.5:
        return int(2 * base)
    if frac < 7.5:
        return int(5 * base)
    return int(10 * base)


def pick_nice_scale(m_per_px: float, target_px: int = 180) -> int:
    """选择让比例尺在视觉上接近 target_px 像素的整十/百/千米长度"""
    raw = m_per_px * target_px
    if raw >= 1000:
        return _nice_round(raw / 1000) * 1000  # 仍以米为单位
    return _nice_round(raw)


def _format_correction_summary(correction_data: Optional[Dict], lat: float, lng: float) -> List[Dict]:
    """生成右下角校正/位置状态文本行"""
    lines: List[Dict] = []
    if not correction_data:
        return lines

    if correction_data.get("is_manual_correction"):
        method = correction_data.get("method", "manual")
        lines.append({
            "text": "已人工校正位置",
            "icon": "●",
            "color": (255, 200, 80, 255),
            "type": "title",
        })
        lines.append({
            "text": f"方法: {method}",
            "icon": "※",
            "color": (220, 220, 220, 255),
            "type": "metric",
        })
    elif correction_data.get("needs_correction"):
        lines.append({
            "text": "已自动校正位置",
            "icon": "◎",
            "color": (100, 255, 100, 255),
            "type": "title",
        })

    if "offset_meters" in correction_data and correction_data["offset_meters"] is not None:
        dx, dy = correction_data["offset_meters"]
        dist = math.hypot(dx, dy)
        if dist > 0.5:
            lines.append({
                "text": f"偏移 {dist:.1f} m ({dx:+.1f}, {dy:+.1f})",
                "icon": "↔",
                "color": (180, 220, 255, 255),
                "type": "metric",
            })

    if "position_accuracy" in correction_data and correction_data["position_accuracy"] is not None:
        try:
            acc = float(correction_data["position_accuracy"])
            lines.append({
                "text": f"定位精度 ±{acc:.1f} m",
                "icon": "▦",
                "color": (180, 180, 180, 255),
                "type": "metric",
            })
        except (TypeError, ValueError):
            pass

    if not lines:
        lines.append({
            "text": f"位置 OK ({lat:.5f}, {lng:.5f})",
            "icon": "√",
            "color": (180, 255, 180, 255),
            "type": "metric",
        })
    return lines


def _draw_info_panel(draw, x: int, y: int, lines: List[Dict]) -> Tuple[int, int]:
    """绘制左上角标题面板，返回 (width, height)

    渲染策略：每行拆为「图标 + 文本」两次绘制，使图标用稍大字号更醒目；
    图标颜色继承行的 color 并提亮，避免缩到 13pt 后像噪点。
    """
    if not lines:
        return 0, 0
    try:
        font_title  = find_chinese_font(22)
        font_body   = find_chinese_font(15)
        font_metric = find_chinese_font(13)
        font_icon_lg = find_chinese_font(20)  # 标题行图标
        font_icon_md = find_chinese_font(15)  # 正文/指标行图标（比正文略大）
    except (OSError, ValueError):
        return 0, 0

    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    widths, heights = [], []
    icon_widths = []
    for item in lines:
        line_type = item.get("type", "")
        font = {"title": font_title, "metric": font_metric}.get(line_type, font_body)
        icon_font = font_icon_lg if line_type == "title" else font_icon_md
        text = item.get("text", "")
        prefix = item.get("icon", "")
        # 测量图标宽度
        if prefix:
            ibb = tmp.textbbox((0, 0), prefix, font=icon_font)
            iw = ibb[2] - ibb[0]
        else:
            iw = 0
        icon_widths.append(iw)
        full = f"{prefix} {text}" if prefix else text
        bb = tmp.textbbox((0, 0), text, font=font)
        widths.append(iw + 6 + (bb[2] - bb[0]))
        heights.append(bb[3] - bb[1])
    pad = 12
    panel_w = max(widths) + pad * 2
    panel_h = sum(heights) + 6 * (len(lines) - 1) + pad * 2
    # 背景
    draw.rounded_rectangle(
        [(x, y), (x + panel_w, y + panel_h)],
        radius=8, fill=(0, 0, 0, 200), outline=(255, 255, 255, 180), width=1,
    )
    cur_y = y + pad
    for item, h_text, iw in zip(lines, heights, icon_widths):
        line_type = item.get("type", "")
        font = {"title": font_title, "metric": font_metric}.get(line_type, font_body)
        icon_font = font_icon_lg if line_type == "title" else font_icon_md
        text = item.get("text", "")
        prefix = item.get("icon", "")
        color = item.get("color", (255, 255, 255, 255))
        # 图标略提亮（白化）以增强对比
        icon_color = tuple(min(255, c + 60) for c in color[:3])
        if len(color) > 3:
            icon_color = icon_color + (color[3],)
        cur_x = x + pad
        if prefix:
            draw.text((cur_x, cur_y - 2), prefix, fill=icon_color, font=icon_font)
            ibb = tmp.textbbox((0, 0), prefix, font=icon_font)
            cur_x += ibb[2] - ibb[0] + 6
        draw.text((cur_x, cur_y), text, fill=color, font=font)
        cur_y += h_text + 6
    return panel_w, panel_h


# 质量等级到颜色的映射（用于质量徽章）
_QUALITY_BADGE_COLORS = {
    "excellent": ((50, 200, 80, 255),   "优秀"),
    "good":      ((80, 200, 255, 255),  "良好"),
    "fair":      ((255, 200, 80, 255),  "合格"),
    "poor":      ((255, 120, 80, 255),  "偏差"),
    "invalid":   ((220, 60, 60, 255),   "无效"),
}

def _draw_quality_badge(draw, right_x: int, y: int, quality) -> Tuple[int, int]:
    """右上角彩色质量徽章，返回 (width, height)"""
    key = quality.level.name.lower() if hasattr(quality.level, "name") else str(quality.level).lower()
    color, label = _QUALITY_BADGE_COLORS.get(key, ((120, 120, 120, 255), str(quality.level)))
    try:
        font_lg = find_chinese_font(20)
        font_sm = find_chinese_font(13)
    except (OSError, ValueError):
        return 0, 0
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    score_text = f"{quality.score:.0f}分"
    bb1 = tmp.textbbox((0, 0), score_text, font=font_lg)
    bb2 = tmp.textbbox((0, 0), label, font=font_sm)
    w = max(bb1[2] - bb1[0], bb2[2] - bb2[0]) + 24
    h = (bb1[3] - bb1[1]) + (bb2[3] - bb2[1]) + 24
    x0 = right_x - w
    draw.rounded_rectangle([(x0, y), (right_x, y + h)], radius=8, fill=color)
    draw.text((x0 + 12, y + 6), score_text, fill=(255, 255, 255, 255), font=font_lg)
    draw.text((x0 + 12, y + 6 + (bb1[3] - bb1[1]) + 4), label, fill=(255, 255, 255, 230), font=font_sm)
    return w, h


def _draw_scale_bar(draw, x: int, y: int, m_per_px: float, total_meters: int) -> int:
    """绘制左下角比例尺，返回总占用宽度 box_w（用于指北针位置联动）"""
    bar_px = max(20, int(total_meters / m_per_px))
    bar_height = 8
    # 黑白分段
    half = bar_px // 2
    draw.rectangle([(x, y), (x + half, y + bar_height)], fill=(255, 255, 255, 255))
    draw.rectangle([(x + half, y), (x + bar_px, y + bar_height)], fill=(0, 0, 0, 255))
    draw.rectangle([(x, y), (x + bar_px, y + bar_height)], outline=(0, 0, 0, 255), width=1)
    # 文本
    try:
        font = find_chinese_font(13)
    except (OSError, ValueError):
        return bar_px + 8
    if total_meters >= 1000:
        label = f"{total_meters / 1000:.1f} km"
    else:
        label = f"{total_meters} m"
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bb = tmp.textbbox((0, 0), label, font=font)
    text_w = bb[2] - bb[0]
    text_h = bb[3] - bb[1]
    text_x = x + (bar_px - text_w) // 2
    text_y = y + bar_height + 4
    # 文本底框
    draw.rectangle(
        [(text_x - 4, text_y - 2), (text_x + text_w + 4, text_y + text_h + 2)],
        fill=(255, 255, 255, 220),
    )
    draw.text((text_x, text_y), label, fill=(0, 0, 0, 255), font=font)
    return bar_px + 8


def _draw_north_arrow(draw, cx: int, cy: int, size: int = 32) -> None:
    """在 (cx, cy) 中心绘制指北箭头"""
    half = size // 2
    # 三角形指针（向上）
    tip = (cx, cy - half)
    left = (cx - half // 2, cy + half // 2)
    right = (cx + half // 2, cy + half // 2)
    draw.polygon([tip, left, right], fill=(220, 30, 30, 255), outline=(255, 255, 255, 255))
    # 字母 N
    try:
        font = find_chinese_font(13)
    except (OSError, ValueError):
        return
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bb = tmp.textbbox((0, 0), "N", font=font)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    draw.rectangle(
        [(cx - tw // 2 - 2, cy - half - th - 2), (cx + tw // 2 + 2, cy - half + 2)],
        fill=(255, 255, 255, 230),
    )
    draw.text((cx - tw // 2, cy - half - th), "N", fill=(0, 0, 0, 255), font=font)


def _draw_center_marker(draw, cx: int, cy: int,
                        corrected_pix: Optional[Tuple[int, int]] = None,
                        original_pix: Optional[Tuple[int, int]] = None) -> None:
    """中心标记：十字 + 校正环 + 原始环 + 校正轨迹"""
    # 校正后位置
    tx, ty = corrected_pix if corrected_pix else (cx, cy)
    # 原始位置
    ox, oy = original_pix if original_pix else (cx, cy)
    # 校正轨迹
    if (tx, ty) != (ox, oy):
        draw.line([(ox, oy), (tx, ty)], fill=(255, 255, 0, 200), width=2)
        # 原始点（虚线环）
        draw.ellipse([(ox - 8, oy - 8), (ox + 8, oy + 8)], outline=(255, 80, 80, 220), width=2)
    # 十字
    draw.line([(tx - 14, ty), (tx + 14, ty)], fill=(255, 255, 0, 255), width=2)
    draw.line([(tx, ty - 14), (tx, ty + 14)], fill=(255, 255, 0, 255), width=2)
    # 校正点环
    draw.ellipse([(tx - 10, ty - 10), (tx + 10, ty + 10)], outline=(0, 255, 0, 255), width=2)


# 标注布局常量
NORTH_ARROW_SIZE = 32
NORTH_ARROW_MARGIN = 30
TITLE_PANEL_PAD = 16
SCALE_BAR_BOTTOM_MARGIN = 56
RIGHT_BOTTOM_RESERVED = 60  # 右下为指北针预留的高度

def add_label_with_position(image: Image.Image, company: str, lat: float, lng: float,
                            source: str = "amap", quality: Optional[QualityResult] = None,
                            correction_data: Optional[Dict] = None,
                            capture_time: Optional[str] = None,
                            original_lat: Optional[float] = None,
                            original_lng: Optional[float] = None) -> Image.Image:
    """为卫星图添加增强型标注：
       - 左上：标题面板（名称、坐标、瓦片源、捕获时间）
       - 右上：彩色质量评分徽章
       - 左下：比例尺 + 分辨率
       - 右下：校正/位置状态说明
       - 中心：十字标记 + 校正位置环 + 原始位置环 + 校正轨迹

    参数:
        image             输入卫星图（RGB）
        company           学校/企业名称
        lat, lng          校正后的中心坐标
        source            瓦片来源（amap/baidu/tianditu）
        quality           质量分析结果
        correction_data   位置检测/校正数据（含 offset_pixels/offset_meters 等）
        capture_time      抓图时间字符串（默认 now）
        original_lat/lng  原始 POI 坐标（用于计算中点纬度的精确 m/px 换算）
    """
    # 人工校正模式：先在原图上叠加圆形蒙版（非建筑区淡出 40%）
    if correction_data and correction_data.get("is_manual_correction"):
        image = highlight_detected_regions(image, correction_data)

    w, h = image.size
    cx, cy = w // 2, h // 2

    source_names = {"amap": "高德", "baidu": "百度", "tianditu": "天地图"}
    src_name = source_names.get(source, source)

    # 像素/米换算使用中点纬度（更精确反映从原始到校正的物理距离）
    mid_lat = ((original_lat if original_lat is not None else lat) + lat) / 2
    m_per_px = meters_per_pixel(mid_lat, ZOOM_OUTPUT)
    capture_time = capture_time or time.strftime("%Y-%m-%d %H:%M:%S")
    nice_meters = pick_nice_scale(m_per_px, target_px=180)

    # 准备信息面板
    title_lines: List[Dict] = [
        {"text": company, "icon": "●", "color": (255, 255, 0, 255), "type": "title"},
        {"text": f"({lat:.5f}, {lng:.5f})", "icon": "→",
         "color": (220, 220, 220, 255), "type": "metric"},
        {"text": f"{src_name} 卫星瓦片 · 缩放 Z{ZOOM_OUTPUT} · 网格 {GRID_OUTPUT}x{GRID_OUTPUT}",
         "icon": "◆", "color": (100, 200, 255, 255), "type": "metric"},
        {"text": f"抓取 {capture_time}", "icon": "▷",
         "color": (180, 180, 180, 255), "type": "metric"},
    ]

    # 校正/位置状态（独立显示在右下）
    status_lines = _format_correction_summary(correction_data, lat, lng)

    # 解析校正位置（图像坐标）
    corrected_pix: Optional[Tuple[int, int]] = None
    original_pix: Optional[Tuple[int, int]] = None
    if correction_data:
        if "corrected_position" in correction_data:
            corrected_pix = tuple(int(v) for v in correction_data["corrected_position"])
        # 原始 POI 像素位置 = 中心 (因为原图就是以原始 lat/lng 为中心裁剪的)
        original_pix = (cx, cy)
        # 自动从像素偏移换算米偏移（若未提供）
        if "offset_pixels" in correction_data and "offset_meters" not in correction_data:
            op = correction_data["offset_pixels"]
            if op is not None:
                dx, dy = op
                correction_data["offset_meters"] = (dx * m_per_px, dy * m_per_px)

    # 创建覆盖层
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)

    # 1) 左上：标题面板
    _draw_info_panel(overlay_draw, TITLE_PANEL_PAD, TITLE_PANEL_PAD, title_lines)

    # 2) 右上：质量徽章
    if quality:
        bw, bh = _draw_quality_badge(overlay_draw, w - TITLE_PANEL_PAD, TITLE_PANEL_PAD, quality)
        if quality.level != QualityLevel.EXCELLENT:
            # 在徽章下方加一行质量指标
            try:
                font_sm = find_chinese_font(12)
                metrics_text = (f"清晰 {quality.blur_score:.1f}  方差 {quality.variance_score:.0f}  "
                                f"边缘 {quality.laplacian_var:.0f}")
                # 背景
                bb = overlay_draw.textbbox((0, 0), metrics_text, font=font_sm)
                mw = bb[2] - bb[0]
                mh = bb[3] - bb[1]
                overlay_draw.rectangle(
                    [(w - TITLE_PANEL_PAD - mw - 10, TITLE_PANEL_PAD + bh + 4),
                     (w - TITLE_PANEL_PAD, TITLE_PANEL_PAD + bh + 4 + mh + 8)],
                    fill=(0, 0, 0, 200), outline=(255, 255, 255, 150), width=1,
                )
                overlay_draw.text((w - TITLE_PANEL_PAD - mw - 5, TITLE_PANEL_PAD + bh + 6), metrics_text,
                                  fill=(220, 220, 220, 255), font=font_sm)
            except (OSError, ValueError):
                pass

    # 3) 左下：比例尺 + 分辨率（返回实际 box_w 用于指北针定位联动）
    scale_box_w = _draw_scale_bar(overlay_draw, TITLE_PANEL_PAD, h - SCALE_BAR_BOTTOM_MARGIN,
                                  m_per_px, nice_meters)

    # 4) 左下角：北方箭头（位置联动到比例尺宽度）
    _draw_north_arrow(
        overlay_draw,
        TITLE_PANEL_PAD + scale_box_w + NORTH_ARROW_MARGIN,
        h - SCALE_BAR_BOTTOM_MARGIN + 16,  # 与比例尺中线对齐
        size=NORTH_ARROW_SIZE,
    )

    # 5) 右下：校正/位置状态（右对齐；y 起点由代码计算，避免魔数）
    if status_lines:
        try:
            font_title  = find_chinese_font(22)
            font_body   = find_chinese_font(15)
            font_metric = find_chinese_font(13)
            font_icon_lg = find_chinese_font(20)
            font_icon_md = find_chinese_font(15)
        except (OSError, ValueError):
            font_title = font_body = font_metric = ImageFont.load_default()
            font_icon_lg = font_icon_md = font_title

        tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        widths = []
        heights = []
        icon_widths = []
        for item in status_lines:
            line_type = item.get("type", "")
            font = {"title": font_title, "metric": font_metric}.get(line_type, font_body)
            icon_font = font_icon_lg if line_type == "title" else font_icon_md
            text = item.get("text", "")
            prefix = item.get("icon", "")
            if prefix:
                ibb = tmp.textbbox((0, 0), prefix, font=icon_font)
                iw = ibb[2] - ibb[0]
            else:
                iw = 0
            icon_widths.append(iw)
            bb = tmp.textbbox((0, 0), text, font=font)
            widths.append(iw + 6 + (bb[2] - bb[0]))
            heights.append(bb[3] - bb[1])
        text_w = max(widths) if widths else 0
        pad = 12
        panel_w = text_w + pad * 2
        panel_h = sum(heights) + 4 * (len(status_lines) - 1) + 16
        panel_h = max(40, panel_h)

        # 面板底部 y 坐标（避开指北针覆盖区）
        panel_bottom = h - TITLE_PANEL_PAD - RIGHT_BOTTOM_RESERVED + 6
        panel_top    = panel_bottom - panel_h
        panel_right  = w - TITLE_PANEL_PAD
        panel_left   = panel_right - panel_w

        overlay_draw.rounded_rectangle(
            [(panel_left, panel_top), (panel_right, panel_bottom)],
            radius=8, fill=(0, 0, 0, 200), outline=(255, 255, 255, 180), width=1,
        )
        cur_y = panel_top + 8
        for item, h_text, iw in zip(status_lines, heights, icon_widths):
            line_type = item.get("type", "")
            font = {"title": font_title, "metric": font_metric}.get(line_type, font_body)
            icon_font = font_icon_lg if line_type == "title" else font_icon_md
            text = item.get("text", "")
            prefix = item.get("icon", "")
            color = item.get("color", (255, 255, 255, 255))
            icon_color = tuple(min(255, c + 60) for c in color[:3])
            if len(color) > 3:
                icon_color = icon_color + (color[3],)
            # 右对齐布局：先算整行总宽，再右移图标和文字
            ibb = tmp.textbbox((0, 0), prefix, font=icon_font) if prefix else None
            iw_actual = (ibb[2] - ibb[0]) if ibb else 0
            bb = tmp.textbbox((0, 0), text, font=font)
            tw_actual = bb[2] - bb[0]
            total_w = iw_actual + 6 + tw_actual
            right_x = panel_right - pad
            text_x = right_x - tw_actual
            if prefix:
                icon_x = right_x - tw_actual - 6 - iw_actual
                overlay_draw.text((icon_x, cur_y - 2), prefix, fill=icon_color, font=icon_font)
            overlay_draw.text((text_x, cur_y), text, fill=color, font=font)
            cur_y += h_text + 4

    # 6) 中心标记
    _draw_center_marker(overlay_draw, cx, cy, corrected_pix, original_pix)

    # 合成
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

def process_single_company(args_tuple) -> Dict:
    idx, company, coords_cache, source, city, skip_existing, force_regenerate, output_dir, quality_log, progress_file = args_tuple

    output_dir = output_dir or OUTPUT_DIR
    quality_log = quality_log or QUALITY_LOG
    progress_file = progress_file or PROGRESS_FILE

    result = {
        "idx": idx,
        "company": company,
        "success": False,
        "skipped": False,
        "regenerated": False,
        "error": None,
        "quality": None,
        "position_accuracy": None,
        "lat": None,
        "lng": None
    }

    try:
        if skip_existing and is_image_completed(company, idx, output_dir, progress_file) and not force_regenerate:
            logger.info(f"⏭️  跳过已存在: [{idx}] {company}")
            result["skipped"] = True
            result["success"] = True
            return result
        
        coord_result = get_company_coords(company, coords_cache, city)
        if not coord_result:
            result["error"] = "无法获取坐标"
            return result
        
        lat, lng = coord_result
        result["lat"] = lat
        result["lng"] = lng
        # #12 保留原始 POI 坐标，供标注函数做中点纬度的 m/px 换算
        original_lat, original_lng = lat, lng

        corrected_coords_cache = load_corrected_coords()
        is_using_corrected = False
        manual_correction_data = None

        if company in corrected_coords_cache:
            corrected = corrected_coords_cache[company]
            if corrected.get('lat') and corrected.get('lng'):
                old_lat, old_lng = lat, lng
                lat, lng = corrected['lat'], corrected['lng']
                is_using_corrected = True
                
                pixel_offset = corrected.get('pixel_offset', {'x': 0, 'y': 0})
                
                img_w = 256 * GRID_OUTPUT
                img_h = 256 * GRID_OUTPUT
                center_x = img_w // 2
                center_y = img_h // 2
                
                new_center_x = center_x + pixel_offset['x']
                new_center_y = center_y + pixel_offset['y']
                
                manual_correction_data = {
                    "is_manual_correction": True,
                    "needs_correction": True,
                    "original_position": (center_x, center_y),
                    "corrected_position": (new_center_x, new_center_y),
                    "corrected_coords": (lat, lng),
                    "offset_pixels": (pixel_offset['x'], pixel_offset['y']),
                    "num_buildings_found": 1,
                    "is_current_on_building": True,
                    "best_region_has_solar": False,
                    "is_on_green": False,
                    "is_on_water": False,
                    "building_ratio_at_center": 1.0
                }
                
                logger.info(f"📍 使用人工校正坐标: ({old_lat:.6f}, {old_lng:.6f}) → ({lat:.6f}, {lng:.6f})")
        
        logger.info(f"[{idx}/{'?'}] 处理: {company}")
        logger.info(f"坐标: ({lat:.6f}, {lng:.6f})")
        
        img = build_tile_image_optimized(lat, lng, ZOOM_OUTPUT, GRID_OUTPUT, source)
        
        quality = analyze_image_quality(img)
        result["quality"] = {
            "level": quality.level.value,
            "score": quality.score,
            "details": quality.details
        }
        
        if is_using_corrected and manual_correction_data:
            position_analysis = manual_correction_data
            logger.info(f"✅ 人工校正已应用: 偏移 ({manual_correction_data['offset_pixels'][0]:.0f}px, {manual_correction_data['offset_pixels'][1]:.0f}px)")
            result["position_accuracy"] = {
                "needs_correction": True,
                "num_buildings_found": 1,
                "is_current_on_building": True,
                "best_region_has_solar": False,
                "is_manual_correction": True
            }
        else:
            position_analysis = smart_coordinate_correction(img, lat, lng, ZOOM_OUTPUT)
            result["position_accuracy"] = {
                "needs_correction": position_analysis.get("needs_correction", False),
                "num_buildings_found": position_analysis.get("num_buildings_found", 0),
                "is_current_on_building": position_analysis.get("is_current_on_building", False),
                "best_region_has_solar": position_analysis.get("best_region_has_solar", False)
            }
            
            if position_analysis.get("needs_correction"):
                logger.warning(f"🎯 智能校正: {company} - 检测到坐标偏差，自动校正到建筑区域")
                corr_coords = position_analysis.get("corrected_coords", (lat, lng))
                offset_pix = position_analysis.get("offset_pixels", (0, 0))
                logger.info(f"   校正后坐标: ({corr_coords[0]:.6f}, {corr_coords[1]:.6f})")
                logger.info(f"   像素偏移: ({offset_pix[0]:.0f}px, {offset_pix[1]:.0f}px)")
                
                is_on_green = position_analysis.get("is_on_green", False)
                is_on_water = position_analysis.get("is_on_water", False)
                if is_on_water:
                    logger.warning(f"   ⚠️ 原始坐标位于水体上!")
                elif is_on_green:
                    logger.info(f"   🌿 原始坐标位于绿地")
            elif position_analysis.get("best_region_has_solar"):
                logger.info(f"🎯 位置检测: {company} - ☀️ 检测到光伏板，坐标精准!")
            elif position_analysis.get("is_on_building"):
                logger.info(f"🎯 位置检测: {company} - 🏢 位于建筑区域")
            else:
                is_on_water = position_analysis.get("is_on_water", False)
                is_on_green = position_analysis.get("is_on_green", False)
                if is_on_water:
                    logger.warning(f"🎯 位置检测: {company} - 💧 位于水体（无建筑可校正）")
                elif is_on_green:
                    logger.info(f"🎯 位置检测: {company} - 🌿 位于绿地")
                else:
                    logger.info(f"🎯 位置检测: {company} - ⚠️ 未检测到建筑")
        
        regenerate = should_regenerate_image(quality, force_regenerate)
        if regenerate and is_image_completed(company, idx, output_dir, progress_file):
            result["regenerated"] = True
            logger.info(f"🔄 重新生成低质量图片: {company}")

        # #12 把原始 POI 坐标（未校正）传入标注函数，使 meters/像素换算使用中点纬度
        img = add_label_with_position(
            img, company, lat, lng, source, quality, position_analysis,
            original_lat=original_lat,
            original_lng=original_lng,
        )

        img_path = os.path.join(output_dir, f"{idx:02d}_{company}.jpg")
        img.save(img_path, "JPEG", quality=95)

        mark_image_completed(company, idx, output_dir, progress_file)
        log_quality_result(company, idx, quality, quality_log)
        
        result["success"] = True
        logger.info(f"✅ 已保存: {img_path}")
        
    except Exception as e:
        result["error"] = str(e)
        logger.error(f"❌ 处理失败: {company} - {e}")
    
    time.sleep(REQUEST_DELAY)
    return result

def main(source: str = "amap", city: str = "上海", skip_existing: bool = True,
         force_regenerate: bool = False, max_concurrent: int = 3, group: str = None) -> None:
    start_time = time.time()

    # 根据查询单位动态设置输出目录
    if group:
        output_dir = os.path.join(BASE_DIR, "output", f"rooftop_images_{group}")
        quality_log = os.path.join(DATA_DIR, f"quality_log_{group}.json")
        progress_file = os.path.join(DATA_DIR, f"progress_{group}.json")
    else:
        output_dir = OUTPUT_DIR
        quality_log = QUALITY_LOG
        progress_file = PROGRESS_FILE

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(os.path.dirname(COORDS_FILE), exist_ok=True)
    os.makedirs(os.path.dirname(quality_log), exist_ok=True)

    companies = load_companies()
    coords_cache = load_coords()

    logger.info("=" * 60)
    logger.info("🛰️  光伏屋顶卫星图下载工具（增强版）")
    if group:
        logger.info(f"📁 查询单位: {group}")
    logger.info(f"📍 城市: {city} | 🗺️  数据源: {source} | 📊 企业数: {len(companies)}")
    logger.info(f"⚡ 并发数: {max_concurrent} | ⏭️  断点续传: {'开启' if skip_existing else '关闭'}")
    logger.info("=" * 60)
    
    tasks = [
        (idx, company, coords_cache, source, city, skip_existing, force_regenerate, output_dir, quality_log, progress_file)
        for idx, company in enumerate(companies, 1)
    ]

    results = []
    success_count = 0
    fail_count = 0
    skipped_count = 0
    regenerated_count = 0

    with ThreadPoolExecutor(max_workers=max_concurrent) as executor:
        futures = {executor.submit(process_single_company, task): task for task in tasks}

        for future in as_completed(futures):
            task = futures[future]
            try:
                result = future.result(timeout=120)
                results.append(result)

                if result["success"]:
                    success_count += 1
                    if result["skipped"]:
                        skipped_count += 1
                    if result["regenerated"]:
                        regenerated_count += 1
                else:
                    fail_count += 1

            except Exception as e:
                logger.error(f"任务执行异常: {task[1]} - {e}")
                fail_count += 1

    elapsed_time = time.time() - start_time

    logger.info("=" * 60)
    logger.info("📈 执行统计:")
    logger.info(f"  ✅ 成功: {success_count} (其中跳过: {skipped_count}, 重生成: {regenerated_count})")
    logger.info(f"  ❌ 失败: {fail_count}")
    logger.info(f"  ⏱️  总耗时: {elapsed_time:.1f}秒")
    if success_count > 0:
        avg_time = elapsed_time / (success_count - skipped_count) if (success_count - skipped_count) > 0 else 0
        logger.info(f"  ⚡ 平均耗时: {avg_time:.2f}秒/张")
    logger.info(f"📁 图片保存在: {output_dir}/")
    logger.info(f"📊 质量日志: {quality_log}")
    logger.info("=" * 60)

    generate_summary_report(results, quality_log.replace('.json', '_summary.txt'))

def _quality_level_of(result: Dict) -> str:
    """安全获取结果中的质量等级，失败任务返回 N/A"""
    q = result.get("quality")
    if isinstance(q, dict):
        return q.get("level", "N/A")
    return "N/A"


def _quality_score_of(result: Dict) -> float:
    """安全获取结果中的质量评分，失败任务返回 0"""
    q = result.get("quality")
    if isinstance(q, dict):
        return q.get("score", 0)
    return 0.0


def generate_summary_report(results: List[Dict], output_path: str) -> None:
    excellent = sum(1 for r in results if _quality_level_of(r) == "excellent")
    good = sum(1 for r in results if _quality_level_of(r) == "good")
    acceptable = sum(1 for r in results if _quality_level_of(r) == "acceptable")
    poor = sum(1 for r in results if _quality_level_of(r) == "poor")
    invalid = sum(1 for r in results if _quality_level_of(r) == "invalid")
    failed = sum(1 for r in results if not r.get("success"))

    # 质量等级对应的图标（与 log_quality_result 中的图标保持一致）
    quality_icon = {
        "excellent":  "⭐",
        "good":       "✅",
        "acceptable": "👍",
        "poor":       "⚠️",
        "invalid":    "❌",
        "N/A":        "💥",
    }

    summary = f"""
╔══════════════════════════════════════════════════════════════╗
║             光伏屋顶卫星图下载报告                          ║
╠══════════════════════════════════════════════════════════════╣
║  生成时间: {time.strftime("%Y-%m-%d %H:%M:%S")}
║  总计处理: {len(results)} 张图片 (失败: {failed})
╠══════════════════════════════════════════════════════════════╣
║  质量分布:
║    ⭐ 优秀: {excellent:>3}  ✅ 良好: {good:>3}  👍 可接受: {acceptable:>3}
║    ⚠️ 较差: {poor:>3}  ❌ 无效: {invalid:>3}  💥 未完成: {failed:>3}
╠══════════════════════════════════════════════════════════════╣
║  详细结果:
"""

    for r in sorted(results, key=lambda x: x["idx"]):
        quality_level = _quality_level_of(r)
        quality_score = _quality_score_of(r)
        # 优先使用质量等级图标；只有缺失质量信息时才回退到 success 图标
        icon = quality_icon.get(quality_level, "✅" if r.get("success") else "❌")

        company_disp = r['company'][:25]
        if r.get("success") and quality_level != "N/A":
            detail = f"质量: {quality_level:<10} ({quality_score:>5.1f})"
        else:
            err = (r.get("error") or "未知错误")[:40]
            detail = f"{'失败' if not r.get('success') else '跳过'}: {err}"
        summary += f"║  {icon} [{r['idx']:>2}] {company_disp:<25} {detail}\n"

    summary += "╚══════════════════════════════════════════════════════════════╝\n"

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(summary)

    logger.info(f"📋 报告已生成: {output_path}")

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="光伏屋顶卫星图下载工具（增强版）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  python pv.py                              # 使用默认设置运行
  python pv.py --source baidu               # 使用百度地图数据源
  python pv.py --city 北京                   # 搜索北京的企业
  python pv.py --force                      # 强制重新生成所有图片
  python pv.py --no-skip                    # 不跳过已存在的图片
  python pv.py --concurrent 5               # 设置并发数为5
  python pv.py --group 上海组                # 指定查询单位，生成独立文件夹
        """
    )

    parser.add_argument("--source", choices=["amap", "baidu", "tianditu"],
                       default="amap", help="地图数据源 (默认: amap)")
    parser.add_argument("--city", type=str, default="上海",
                       help="目标城市 (默认: 上海)")
    parser.add_argument("--force", action="store_true",
                       help="强制重新生成所有图片（忽略断点续传）")
    parser.add_argument("--no-skip", action="store_true",
                       help="不跳过已存在的图片")
    parser.add_argument("--concurrent", type=int, default=3,
                       help="最大并发数 (默认: 3)")
    parser.add_argument("--group", type=str, default=None,
                       help="查询单位名称，用于生成独立的输出文件夹 (例如: 上海组)")

    args = parser.parse_args()

    main(
        source=args.source,
        city=args.city,
        skip_existing=not args.no_skip,
        force_regenerate=args.force,
        max_concurrent=args.concurrent,
        group=args.group
    )
