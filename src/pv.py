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
from concurrent.futures import ThreadPoolExecutor, as_completed, ProcessPoolExecutor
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
TIANDITU_KEY = get_api_key("TIANDITU_API_KEY")

class QualityLevel(Enum):
    EXCELLENT = "excellent"
    GOOD = "good"
    ACCEPTABLE = "acceptable"
    POOR = "poor"
    INVALID = "invalid"

@dataclass
class QualityResult:
    level: QualityLevel
    score: float
    blur_score: float
    variance_score: float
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
    "南京": {"citycode": "025", "adcode": "320100"},
}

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

def load_corrected_coords() -> Dict:
    if not os.path.exists(CORRECTED_COORDS_FILE):
        return {}
    with open(CORRECTED_COORDS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def load_progress(progress_file: str = None) -> Dict:
    progress_file = progress_file or PROGRESS_FILE
    if not os.path.exists(progress_file):
        return {}
    with open(progress_file, "r", encoding="utf-8") as f:
        return json.load(f)

def save_progress(progress: Dict, progress_file: str = None) -> None:
    progress_file = progress_file or PROGRESS_FILE
    os.makedirs(os.path.dirname(progress_file), exist_ok=True)
    with open(progress_file, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)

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
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        
        if data.get("status") == "1" and data.get("pois"):
            poi = data["pois"][0]
            location = poi.get("location", "")
            if location:
                lng, lat = map(float, location.split(","))
                logger.info(f"✓ 高德POI找到: {poi.get('name', company_name)} ({lat:.6f}, {lng:.6f})")
                return (lat, lng)
        
        logger.warning(f"高德POI未找到: {company_name} (城市: {city})")
        
        for fallback_city in CITY_CONFIG.keys():
            if fallback_city != city:
                params["city"] = fallback_city
                try:
                    resp_fallback = requests.get(url, params=params, timeout=10)
                    data_fallback = resp_fallback.json()
                    if data_fallback.get("status") == "1" and data_fallback.get("pois"):
                        poi_fb = data_fallback["pois"][0]
                        location_fb = poi_fb.get("location", "")
                        if location_fb:
                            lng_fb, lat_fb = map(float, location_fb.split(","))
                            logger.info(f"✓ 在{fallback_city}找到: {poi_fb.get('name', company_name)} ({lat_fb:.6f}, {lng_fb:.6f})")
                            return (lat_fb, lng_fb)
                except Exception:
                    continue
        
        return None
        
    except Exception as e:
        logger.error(f"高德POI搜索异常: {e}")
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
    
    for url_tpl in servers:
        try:
            if source == "tianditu":
                url = url_tpl.format(x=x, y=y, z=zoom, key=TIANDITU_KEY)
            elif source == "baidu":
                url = url_tpl.format(x=x, y=y, z=zoom - 1)
            else:
                url = url_tpl.format(x=x, y=y, z=zoom)
            
            headers = TILE_HEADERS.copy()
            if source == "tianditu":
                headers["Referer"] = "http://www.tianditu.gov.cn/"
            elif source == "baidu":
                headers["Referer"] = "https://map.baidu.com/"
            
            session = requests.Session()
            session.headers.update(headers)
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
    
    green_mask = np.bool_((g > 65) & (g > r + 8) & (g > b + 8)) & (np.bool_(g - r > 15) | np.bool_(g - b > 15))
    
    water_mask = np.bool_((b > r + 8) & (b > g + 8) & (b > 75)) & np.bool_(np.std(img_array, axis=2) < 40)
    
    vegetation_index = (g - r) / (g + r + 1e-6)
    strong_green = np.bool_(vegetation_index > 0.15)
    
    natural_mask = np.bool_(green_mask | water_mask | strong_green)
    
    saturation = np.std(img_array, axis=2)
    brightness = np.mean(img_array, axis=2)
    
    low_sat_gray = np.bool_((saturation < 25) & (brightness > 70) & (brightness < 200))
    
    high_texture = np.bool_(edge_magnitude > 10)
    
    building_candidate = np.bool_(~natural_mask) & np.bool_(low_sat_gray | high_texture)
    
    dark_areas = np.bool_((r < 95) & (g < 95) & (b < 95)) & np.bool_(~green_mask)
    
    bright_uniform = np.bool_(
        (r > 115) & (r < 235) &
        (g > 115) & (g < 235) &
        (b > 115) & (b < 235) &
        (np.abs(r - g) < 35) & (np.abs(r - b) < 35) &
        (saturation < 40)
    )
    
    red_roof = np.bool_((r > 130) & (g < 120) & (b < 120) & (r - g > 20))
    blue_roof = np.bool_((b > 120) & (r < 110) & (g < 110) & (b - r > 20))
    
    building_mask = np.bool_(building_candidate | dark_areas | bright_uniform | red_roof | blue_roof)
    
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
    
    if needs_correction and best_region:
        offset_x = best_region["center"][0] - current_center[0]
        offset_y = best_region["center"][1] - current_center[1]
        offset_pixels = (offset_x, offset_y)
        
        meters_per_pixel = 156543.03392 * math.cos(math.radians(lat)) / (2 ** zoom)
        offset_north = -offset_y * meters_per_pixel
        offset_east = offset_x * meters_per_pixel
        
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
            overlay_draw.text((rx - 12, ry - 40), "✓", fill=(0, 255, 0, 250), font=font_icon)
        except:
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
        except:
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
                except:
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
            except:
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

def add_label_with_position(image: Image.Image, company: str, lat: float, lng: float, 
                           source: str = "amap", quality: Optional[QualityResult] = None,
                           correction_data: Optional[Dict] = None) -> Image.Image:
    """带位置检测和高亮的标签函数"""
    
    if correction_data:
        image = highlight_detected_regions(image, correction_data)
    
    font = find_chinese_font(26)
    font_sm = find_chinese_font(14)
    padding = 8
    
    source_names = {"amap": "高德", "baidu": "百度", "tianditu": "天地图"}
    quality_icons = {
        QualityLevel.EXCELLENT: "⭐",
        QualityLevel.GOOD: "✅",
        QualityLevel.ACCEPTABLE: "👍",
        QualityLevel.POOR: "⚠️",
        QualityLevel.INVALID: "❌"
    }
    
    lines = [
        (company, (255, 255, 0), font),
        (f"({lat:.5f}, {lng:.5f})", (180, 180, 180), font_sm),
        (f"zoom={ZOOM_OUTPUT} | {source_names.get(source, source)}", (100, 200, 255), font_sm),
    ]
    
    if quality:
        quality_icon = quality_icons.get(quality.level, "?")
        quality_text = f"质量: {quality_icon} {quality.level.value} ({quality.score:.1f})"
        q_color = (0, 255, 0) if quality.score >= 50 else (255, 165, 0)
        lines.append((quality_text, q_color, font_sm))
    
    if correction_data:
        is_manual = correction_data.get("is_manual_correction", False)
        needs_corr = correction_data.get("needs_correction", False)
        num_buildings = correction_data.get("num_buildings_found", 0)
        has_solar = correction_data.get("best_region_has_solar", False)
        is_on_green = correction_data.get("is_on_green", False)
        is_on_water = correction_data.get("is_on_water", False)
        
        if is_manual:
            offset_pix = correction_data.get("offset_pixels", (0, 0))
            lines.append(("✓ 人工校正完成", (0, 255, 100), font_sm))
            detail_text = f"   偏移: {offset_pix[0]:.0f}px, {offset_pix[1]:.0f}px"
            lines.append((detail_text, (150, 255, 150), font_sm))
        elif needs_corr:
            offset_pix = correction_data.get("offset_pixels", (0, 0))
            corr_coords = correction_data.get("corrected_coords", (lat, lng))
            pos_text = f"🎯 智能校正 → ({corr_coords[0]:.5f}, {corr_coords[1]:.5f})"
            lines.append((pos_text, (0, 255, 0), font_sm))
            
            detail_text = f"   偏移: {offset_pix[0]:.0f}px, {offset_pix[1]:.0f}px"
            lines.append((detail_text, (200, 255, 200), font_sm))
        elif has_solar:
            lines.append(("☀️ 检测到光伏板 - 坐标精准!", (255, 215, 0), font_sm))
        elif is_on_water:
            lines.append(("💧 警告: 坐标在水体上!", (100, 150, 255), font_sm))
        elif is_on_green:
            lines.append(("🌿 坐标在绿地 - 邻近建筑", (100, 200, 100), font_sm))
        elif num_buildings > 0:
            lines.append((f"🏢 位于建筑区 | 发现{num_buildings}栋建筑", (0, 150, 255), font_sm))
        else:
            lines.append(("⚠️ 未检测到建筑，请人工确认", (255, 100, 100), font_sm))
    
    draw = ImageDraw.Draw(image)
    bboxes = [draw.textbbox((0, 0), t, font=fnt) for t, _, fnt in lines]
    box_w = max(bb[2] for bb in bboxes) + padding * 2
    box_h = sum(bb[3] for bb in bboxes) + padding * (len(lines) + 1)
    
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rectangle([0, 0, box_w, box_h], fill=(0, 0, 0, 180))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    
    y_cursor = padding
    for text, color, fnt in lines:
        draw.text((padding, y_cursor), text, fill=color, font=fnt)
        y_cursor += draw.textbbox((0, 0), text, font=fnt)[3] + 4
    
    return image

def analyze_image_quality(image: Image.Image) -> QualityResult:
    """图像质量分析"""
    img_array = np.array(image.convert("L"))
    
    blur_kernel_size = 5
    blurred = image.filter(ImageFilter.GaussianBlur(radius=blur_kernel_size))
    blur_array = np.array(blurred.convert("L"))
    
    diff = np.abs(img_array.astype(float) - blur_array.astype(float))
    blur_score = np.mean(diff)
    
    variance_score = np.var(img_array)
    
    laplacian_var = np.var(cv2_laplacian_if_available(image))
    
    total_score = (blur_score * 0.3) + (min(variance_score / 1000, 100) * 0.4) + (min(laplacian_var / 500, 100) * 0.3)
    
    if total_score >= 70:
        level = QualityLevel.EXCELLENT
        details = "图像清晰，细节丰富"
    elif total_score >= 50:
        level = QualityLevel.GOOD
        details = "图像质量良好"
    elif total_score >= 30:
        level = QualityLevel.ACCEPTABLE
        details = "图像质量可接受"
    elif total_score >= 15:
        level = QualityLevel.POOR
        details = "图像模糊或缺乏细节"
    else:
        level = QualityLevel.INVALID
        details = "无效图像（可能是占位图或空白）"
    
    return QualityResult(
        level=level,
        score=total_score,
        blur_score=blur_score,
        variance_score=variance_score,
        details=details
    )

def cv2_laplacian_if_available(image: Image.Image) -> np.ndarray:
    try:
        import cv2
        gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
        laplacian = cv2.Laplacian(gray, cv2.CV_64F)
        return laplacian
    except ImportError:
        img_array = np.array(image.convert("L"))
        kernel = np.array([[-1, -1, -1], [-1, 8, -1], [-1, -1, -1]], dtype=np.float32)
        from scipy.ndimage import convolve
        return convolve(img_array.astype(np.float32), kernel)

def should_regenerate_image(quality_result: QualityResult, force: bool = False) -> bool:
    if force:
        return True
    return quality_result.level in [QualityLevel.INVALID, QualityLevel.POOR]

def log_quality_result(company: str, idx: int, quality: QualityResult, quality_log: str = None) -> None:
    quality_log = quality_log or QUALITY_LOG
    quality_data = load_quality_log(quality_log)

    entry = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "company": company,
        "quality_level": quality.level.value,
        "score": round(quality.score, 2),
        "blur_score": round(quality.blur_score, 2),
        "variance_score": round(quality.variance_score, 2),
        "details": quality.details
    }

    key = f"{idx:02d}_{company}"
    quality_data[key] = entry

    save_quality_log(quality_data, quality_log)
    
    status_icon = {
        QualityLevel.EXCELLENT: "⭐",
        QualityLevel.GOOD: "✅",
        QualityLevel.ACCEPTABLE: "👍",
        QualityLevel.POOR: "⚠️",
        QualityLevel.INVALID: "❌"
    }
    
    logger.info(f"{status_icon.get(quality.level, '?')} 质量检测: {company} [{quality.level.value}] (评分: {quality.score:.1f}) - {quality.details}")

def load_quality_log(quality_log: str = None) -> Dict:
    quality_log = quality_log or QUALITY_LOG
    if not os.path.exists(quality_log):
        return {}
    with open(quality_log, "r", encoding="utf-8") as f:
        return json.load(f)

def save_quality_log(data: Dict, quality_log: str = None) -> None:
    quality_log = quality_log or QUALITY_LOG
    os.makedirs(os.path.dirname(quality_log), exist_ok=True)
    with open(quality_log, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def find_chinese_font(size: int):
    for path in [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()

def add_label(image: Image.Image, company: str, lat: float, lng: float, source: str = "amap", 
              quality: Optional[QualityResult] = None) -> Image.Image:
    font    = find_chinese_font(28)
    font_sm = find_chinese_font(16)
    padding = 8
    
    source_names = {"amap": "高德", "baidu": "百度", "tianditu": "天地图"}
    quality_icons = {
        QualityLevel.EXCELLENT: "⭐",
        QualityLevel.GOOD: "✅",
        QualityLevel.ACCEPTABLE: "👍",
        QualityLevel.POOR: "⚠️",
        QualityLevel.INVALID: "❌"
    }
    
    lines = [
        (company,                    (255, 255,   0), font),
        (f"({lat:.5f}, {lng:.5f})", (180, 180, 180), font_sm),
        (f"zoom={ZOOM_OUTPUT} | {source_names.get(source, source)}", (100, 200, 255), font_sm),
    ]
    
    if quality:
        quality_icon = quality_icons.get(quality.level, "?")
        quality_text = f"质量: {quality_icon} {quality.level.value} ({quality.score:.1f})"
        lines.append((quality_text, (0, 255, 0) if quality.score >= 50 else (255, 165, 0), font_sm))
    
    draw   = ImageDraw.Draw(image)
    bboxes = [draw.textbbox((0, 0), t, font=fnt) for t, _, fnt in lines]
    box_w  = max(bb[2] for bb in bboxes) + padding * 2
    box_h  = sum(bb[3] for bb in bboxes) + padding * (len(lines) + 1)
    
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rectangle([0, 0, box_w, box_h], fill=(0, 0, 0, 160))
    image  = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw   = ImageDraw.Draw(image)
    
    y_cursor = padding
    for text, color, fnt in lines:
        draw.text((padding, y_cursor), text, fill=color, font=fnt)
        y_cursor += draw.textbbox((0, 0), text, font=fnt)[3] + 4
    
    cx, cy = image.size[0] // 2, image.size[1] // 2
    draw.line([(cx-25, cy), (cx+25, cy)], fill=(255, 0, 0), width=2)
    draw.line([(cx, cy-25), (cx, cy+25)], fill=(255, 0, 0), width=2)
    draw.ellipse([(cx-6, cy-6), (cx+6, cy+6)], outline=(255, 0, 0), width=2)
    
    return image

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

        img = add_label_with_position(img, company, lat, lng, source, quality, position_analysis)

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

def generate_summary_report(results: List[Dict], output_path: str) -> None:
    excellent = sum(1 for r in results if r.get("quality", {}).get("level") == "excellent")
    good = sum(1 for r in results if r.get("quality", {}).get("level") == "good")
    acceptable = sum(1 for r in results if r.get("quality", {}).get("level") == "acceptable")
    poor = sum(1 for r in results if r.get("quality", {}).get("level") == "poor")
    invalid = sum(1 for r in results if r.get("quality", {}).get("level") == "invalid")
    
    summary = f"""
╔══════════════════════════════════════════════════════════════╗
║             光伏屋顶卫星图下载报告                          ║
╠══════════════════════════════════════════════════════════════╣
║  生成时间: {time.strftime("%Y-%m-%d %H:%M:%S")}                        
║  总计处理: {len(results)} 张图片                                                    
╠══════════════════════════════════════════════════════════════╣
║  质量分布:                                                    ║
║    ⭐ 优秀: {excellent:>3}  ✅ 良好: {good:>3}  👍 可接受: {acceptable:>3}              
║    ⚠️ 较差: {poor:>3}  ❌ 无效: {invalid:>3}                                     
╠══════════════════════════════════════════════════════════════╣
║  详细结果:                                                    ║
"""
    
    for r in sorted(results, key=lambda x: x["idx"]):
        status = "✅" if r["success"] else "❌"
        quality_info = r.get("quality", {})
        quality_level = quality_info.get("level", "N/A")
        quality_score = quality_info.get("score", 0)
        
        summary += f"║  {status} [{r['idx']:>2}] {r['company']:<25} 质量: {quality_level:<10} ({quality_score:>5.1f})\n"
    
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
