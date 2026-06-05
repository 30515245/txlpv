#!/usr/bin/env python3
"""PV1 项目公共工具模块

包含所有共享的工具函数和常量定义
避免代码重复，统一管理配置
"""

import os
import math
import json
import logging
from typing import Optional, Tuple, Dict, List

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(BASE_DIR, "config")
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output", "rooftop_images")

COMPANIES_FILE = os.path.join(CONFIG_DIR, "companies.txt")
COORDS_FILE = os.path.join(DATA_DIR, "coords.json")
CORRECTED_COORDS_FILE = os.path.join(DATA_DIR, "corrected_coords.json")
PROGRESS_FILE = os.path.join(DATA_DIR, "progress.json")
QUALITY_LOG = os.path.join(DATA_DIR, "quality_log.json")

ZOOM_OUTPUT = 18
GRID_OUTPUT = 3

TILE_SERVERS = {
    "amap": [
        "https://webst01.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst03.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        "https://webst04.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
    ],
}

def load_env():
    """加载环境变量"""
    env_path = os.path.join(CONFIG_DIR, ".env")
    if os.path.exists(env_path):
        from dotenv import load_dotenv
        load_dotenv(env_path)

def get_api_keys() -> Dict[str, str]:
    """获取API密钥（优先从环境变量读取）"""
    load_env()
    
    keys = {
        "AMAP_KEY": os.environ.get("AMAP_API_KEY"),
        "BAIDU_KEY": os.environ.get("BAIDU_API_KEY"),
        "TIANDITU_KEY": os.environ.get("TIANDITU_API_KEY") or os.environ.get("OPENCLAWTXL_API_KEY"),
    }
    
    missing = [k for k, v in keys.items() if not v]
    if missing:
        logger.warning(f"缺少API密钥: {', '.join(missing)}")
    
    return keys

def latlng_to_tile(lat: float, lng: float, zoom: int) -> Tuple[int, int]:
    """地理坐标转瓦片坐标（整数）"""
    n = 2.0 ** zoom
    x = ((lng + 180.0) / 360.0) * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + (1 / math.cos(lat_rad))) / math.pi) / 2.0 * n
    return (int(x), int(y))

def latlng_to_pixel(lat: float, lng: float, zoom: int) -> Tuple[float, float]:
    """地理坐标转像素坐标（浮点精度）"""
    n = 2.0 ** zoom
    x = ((lng + 180.0) / 360.0) * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + (1 / math.cos(lat_rad))) / math.pi) / 2.0 * n
    return (x * 256, y * 256)

def pixel_to_latlng_precise(center_pixel_x: float, center_pixel_y: float,
                              pixel_x: int, pixel_y: int,
                              image_size: Tuple[int, int], zoom: int = 18) -> Tuple[float, float]:
    """像素坐标精确转换为地理坐标（使用反墨卡托投影）"""
    img_w, img_h = image_size
    center_x = img_w / 2.0
    center_y = img_h / 2.0
    
    target_pixel_x = center_pixel_x + (pixel_x - center_x)
    target_pixel_y = center_pixel_y + (pixel_y - center_y)
    
    n = 2.0 ** zoom
    lng = (target_pixel_x / 256.0 / n) * 360.0 - 180.0
    
    lat_rad_y = target_pixel_y / 256.0
    lat = (math.atan(math.sinh(math.pi * (1 - 2 * lat_rad_y / n)))) * (180.0 / math.pi)
    
    return (lat, lng)

def load_coords() -> Dict:
    """加载企业坐标数据"""
    if os.path.exists(COORDS_FILE):
        with open(COORDS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_coords(coords: Dict) -> None:
    """保存企业坐标数据"""
    os.makedirs(os.path.dirname(COORDS_FILE), exist_ok=True)
    with open(COORDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)

def load_corrected_coords() -> Dict:
    """加载校正后的坐标数据"""
    if os.path.exists(CORRECTED_COORDS_FILE):
        with open(CORRECTED_COORDS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_corrected_coords(coords: Dict) -> None:
    """保存校正后的坐标数据"""
    os.makedirs(os.path.dirname(CORRECTED_COORDS_FILE), exist_ok=True)
    with open(CORRECTED_COORDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)

def validate_company_name(company_name: str, city: str = "上海") -> Tuple[bool, str, Optional[Tuple[float, float]]]:
    """验证企业名称是否存在，返回 (是否有效, 原始名称, 坐标)

    通过高德POI搜索验证企业名称，如果搜索不到或匹配度太低则返回无效
    注意：返回的仍是原始名称，保持与coords.json中的键一致
    """
    import requests

    api_key = os.environ.get("AMAP_API_KEY")
    if not api_key:
        logger.warning(f"未设置AMAP_API_KEY，跳过验证: {company_name}")
        return True, company_name, None

    url = "https://restapi.amap.com/v3/place/text"
    params = {
        "key": api_key,
        "keywords": company_name,
        "city": city,
        "citylimit": "true",
        "offset": "5",
        "output": "JSON",
        "extensions": "base"
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()

        if data.get("status") != "1" or not data.get("pois"):
            logger.warning(f"❌ 验证失败: '{company_name}' - 未找到该企业")
            return False, company_name, None

        pois = data.get("pois", [])

        # 检查第一个结果的匹配度
        if pois:
            best_match = pois[0]
            poi_name = best_match.get("name", "")
            location = best_match.get("location", "")

            # 解析坐标
            coords = None
            if location:
                try:
                    lng, lat = map(float, location.split(","))
                    coords = (lat, lng)
                except:
                    pass

            # 判断匹配度：企业名称是否包含搜索词或反之
            company_clean = company_name.lower().replace("有限公司", "").replace("公司", "")
            poi_clean = poi_name.lower().replace("有限公司", "").replace("公司", "")

            # 完全匹配或包含关系
            if company_name in poi_name or poi_name in company_name:
                logger.info(f"✅ 验证通过: '{company_name}' (匹配: '{poi_name}')")
                return True, company_name, coords  # 返回原始名称，不是poi_name

            # 部分匹配（相似度检查）
            if company_clean in poi_clean or poi_clean in company_clean:
                logger.info(f"✅ 验证通过(相似): '{company_name}' (匹配: '{poi_name}')")
                return True, company_name, coords  # 返回原始名称，不是poi_name

            # 不匹配，可能是搜索到了其他企业
            logger.warning(f"❌ 验证失败: '{company_name}' - 搜索到的是 '{poi_name}'，不匹配")
            return False, company_name, None

        return False, company_name, None

    except Exception as e:
        logger.error(f"验证企业时出错: {company_name} - {e}")
        return False, company_name, None


def load_companies(validate: bool = True, city: str = "上海") -> List[str]:
    """加载企业列表，可选自动验证

    Args:
        validate: 是否验证企业名称有效性
        city: 验证时搜索的城市
    """
    if not os.path.exists(COMPANIES_FILE):
        logger.error(f"企业文件不存在: {COMPANIES_FILE}")
        return []

    companies = []
    with open(COMPANIES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                companies.append(line)

    if not validate:
        logger.info(f"已加载 {len(companies)} 家企业（未验证）")
        return companies

    # 自动验证企业名称
    logger.info(f"正在验证 {len(companies)} 家企业...")
    valid_companies = []
    invalid_companies = []

    for company in companies:
        is_valid, matched_name, coords = validate_company_name(company, city)
        if is_valid:
            valid_companies.append(matched_name)
        else:
            invalid_companies.append(company)

    # 报告验证结果
    logger.info("=" * 60)
    logger.info(f"📋 企业验证结果:")
    logger.info(f"  ✅ 有效企业: {len(valid_companies)} 家")
    if invalid_companies:
        logger.info(f"  ❌ 无效企业: {len(invalid_companies)} 家")
        for name in invalid_companies:
            logger.info(f"     - {name}")
    logger.info("=" * 60)

    if not valid_companies:
        logger.error("没有有效的企业，请检查 companies.txt 文件")
        return []

    return valid_companies

def download_tile_with_retry(tile_x: int, tile_y: int, zoom: int,
                              source: str = "amap", max_retries: int = 3,
                              timeout: int = 15) -> Optional['Image.Image']:
    """带重试机制的瓦片下载"""
    from PIL import Image
    from io import BytesIO
    
    servers = TILE_SERVERS.get(source, TILE_SERVERS["amap"])
    
    for attempt in range(max_retries):
        for server_url in servers:
            try:
                url = server_url.format(x=tile_x, y=tile_y, z=zoom)
                
                import requests
                headers = {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://www.amap.com/"
                }
                
                resp = requests.get(url, headers=headers, timeout=timeout)
                
                if resp.status_code == 200 and len(resp.content) > 1000:
                    img = Image.open(BytesIO(resp.content)).convert("RGB")
                    
                    import numpy as np
                    if np.array(img).std() > 10:
                        return img
                        
            except Exception as e:
                logger.debug(f"下载失败 [{source}] ({tile_x},{tile_y}) 第{attempt+1}次: {e}")
        
        if attempt < max_retries - 1:
            import time
            time.sleep(0.2 * (attempt + 1))
    
    logger.warning(f"瓦片下载失败 ({tile_x},{tile_y})，已重试{max_retries}次")
    return None

def build_tile_image_robust(lat: float, lng: float, zoom: int = 18, 
                             grid: int = 3) -> Tuple[Optional['Image.Image'], float, float]:
    """健壮的瓦片图片生成函数（带完整错误处理）"""
    from PIL import Image
    
    precise_px, precise_py = latlng_to_pixel(lat, lng, zoom)
    tile_x, tile_y = latlng_to_tile(lat, lng, zoom)
    
    start_x = tile_x - grid // 2
    start_y = tile_y - grid // 2
    
    img_size = 256 * grid
    result_img = Image.new('RGB', (img_size, img_size), (200, 200, 200))
    
    actual_center_pixel_x = (start_x + grid / 2.0) * 256
    actual_center_pixel_y = (start_y + grid / 2.0) * 256
    
    n = 2.0 ** zoom
    actual_center_lng = (actual_center_pixel_x / 256.0 / n) * 360.0 - 180.0
    lat_rad_y = actual_center_pixel_y / 256.0
    actual_center_lat = (math.atan(math.sinh(math.pi * (1 - 2 * lat_rad_y / n)))) * (180.0 / math.pi)
    
    success_count = 0
    
    for dy in range(grid):
        for dx in range(grid):
            tx = start_x + dx
            ty = start_y + dy
            
            tile_img = download_tile_with_retry(tx, ty, zoom, max_retries=2)
            
            if tile_img:
                result_img.paste(tile_img, (dx * 256, dy * 256))
                success_count += 1
            else:
                logger.warning(f"瓦片 ({tx},{ty}) 使用占位图")
    
    logger.info(f"图片生成完成: 成功{success_count}/{grid*grid}块 | 实际中心({actual_center_lat:.7f},{actual_center_lng:.7f})")
    
    return result_img, actual_center_lat, actual_center_lng

def calculate_offset_meters(coord1: Tuple[float, float], coord2: Tuple[float, float]) -> float:
    """计算两个坐标之间的距离（米）"""
    lat1, lng1 = coord1
    lat2, lng2 = coord2
    
    R = 6371000
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    
    a = (math.sin(dlat/2) * math.sin(dlat/2) +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng/2) * math.sin(dlng/2))
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    
    return R * c

def ensure_directories():
    """确保所有必要目录存在"""
    dirs = [CONFIG_DIR, DATA_DIR, OUTPUT_DIR]
    for dir_path in dirs:
        os.makedirs(dir_path, exist_ok=True)
