#!/usr/bin/env python3
"""交互式坐标标注工具 - 手工重新标注建筑位置（带蒙版预览）"""

import os
import sys
import json
import math
import time
import logging
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional, Tuple, Dict, List
from PIL import Image, ImageTk, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output", "rooftop_images")
COORDS_FILE = os.path.join(DATA_DIR, "coords.json")
CORRECTED_COORDS_FILE = os.path.join(DATA_DIR, "corrected_coords.json")

ZOOM_OUTPUT = 18
GRID_OUTPUT = 3


def load_coords() -> Dict:
    if os.path.exists(COORDS_FILE):
        with open(COORDS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_coords(coords: Dict) -> None:
    with open(COORDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)

def load_corrected_coords() -> Dict:
    if os.path.exists(CORRECTED_COORDS_FILE):
        with open(CORRECTED_COORDS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_corrected_coords(coords: Dict) -> None:
    with open(CORRECTED_COORDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)

def pixel_to_latlng(center_lat: float, center_lng: float, 
                    pixel_x: int, pixel_y: int,
                    image_size: Tuple[int, int], zoom: int = 18) -> Tuple[float, float]:
    img_w, img_h = image_size
    center_x, center_y = img_w // 2, img_h // 2
    
    offset_x = pixel_x - center_x
    offset_y = pixel_y - center_y
    
    meters_per_pixel = 156543.03392 * math.cos(math.radians(center_lat)) / (2 ** zoom)
    
    offset_north = -offset_y * meters_per_pixel
    offset_east = offset_x * meters_per_pixel
    
    earth_radius = 6378137
    new_lat = center_lat + (offset_north / earth_radius) * (180.0 / math.pi)
    new_lng = center_lng + (offset_east / earth_radius) * (180.0 / math.pi) / math.cos(math.radians(center_lat))
    
    return (new_lat, new_lng)

def latlng_to_tile(lat: float, lng: float, zoom: int) -> Tuple[int, int]:
    n = 2.0 ** zoom
    x = ((lng + 180.0) / 360.0) * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + (1 / math.cos(lat_rad))) / math.pi) / 2.0 * n
    return (int(x), int(y))

def latlng_to_pixel(lat: float, lng: float, zoom: int) -> Tuple[float, float]:
    n = 2.0 ** zoom
    x = ((lng + 180.0) / 360.0) * n
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + (1 / math.cos(lat_rad))) / math.pi) / 2.0 * n
    return (x * 256, y * 256)

def pixel_to_latlng_precise(center_lat: float, center_lng: float,
                              pixel_x: int, pixel_y: int,
                              image_size: Tuple[int, int], zoom: int = 18) -> Tuple[float, float]:
    """将图片内的像素坐标转换为地理坐标

    Args:
        center_lat: 图片中心纬度
        center_lng: 图片中心经度
        pixel_x: 点击位置的x像素坐标（相对于图片左上角）
        pixel_y: 点击位置的y像素坐标（相对于图片左上角）
        image_size: 图片尺寸 (width, height)
        zoom: 缩放级别

    Returns:
        (lat, lng): 转换后的地理坐标
    """
    img_w, img_h = image_size
    center_x = img_w / 2.0
    center_y = img_h / 2.0

    # 计算点击位置相对于图片中心的像素偏移
    offset_x = pixel_x - center_x  # 向右为正
    offset_y = pixel_y - center_y  # 向下为正

    # 计算当前zoom级别下每像素对应的米数
    # 在赤道附近，1像素 ≈ 156543.03392 * cos(lat) / (2^zoom) 米
    meters_per_pixel = 156543.03392 * math.cos(math.radians(center_lat)) / (2 ** zoom)

    # 计算偏移的米数
    # 注意：屏幕坐标系Y轴向下，地理坐标系Y轴向北，所以需要取反
    offset_east = offset_x * meters_per_pixel
    offset_north = -offset_y * meters_per_pixel

    # 将米数偏移转换为经纬度偏移
    earth_radius = 6378137  # 地球半径（米）

    # 纬度偏移：1米 = 1/地球半径 弧度 = (1/地球半径) * (180/π) 度
    delta_lat = (offset_north / earth_radius) * (180.0 / math.pi)

    # 经度偏移：需要考虑纬度圈的影响
    delta_lng = (offset_east / earth_radius) * (180.0 / math.pi) / math.cos(math.radians(center_lat))

    new_lat = center_lat + delta_lat
    new_lng = center_lng + delta_lng

    return (new_lat, new_lng)

def get_tile_servers():
    try:
        from .pv import TILE_SERVERS
        return TILE_SERVERS
    except ImportError:
        try:
            from pv import TILE_SERVERS
            return TILE_SERVERS
        except ImportError:
            pass
    except Exception as e:
        logger.warning(f"无法从pv.py加载TILE_SERVERS: {e}")
    
    return {
        "amap": [
            "https://webst01.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
            "https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
            "https://webst03.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
            "https://webst04.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
        ]
    }

def build_tile_image(lat: float, lng: float, zoom: int = 18, grid: int = 3) -> Tuple[Image.Image, float, float]:
    TILE_SERVERS = get_tile_servers()
    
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
    
    logger.info(f"图片中心: 请求({lat:.7f},{lng:.7f}) → 实际({actual_center_lat:.7f},{actual_center_lng:.7f}) | 偏差({(lat-actual_center_lat)*111000:.1f}m,{(lng-actual_center_lng)*111000*math.cos(math.radians(lat)):.1f}m)")
    
    servers = TILE_SERVERS.get("amap", ["https://webst01.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}"])
    server_idx = 0
    success_count = 0
    
    for dy in range(grid):
        for dx in range(grid):
            tx = start_x + dx
            ty = start_y + dy
            
            url = servers[server_idx % len(servers)].format(x=tx, y=ty, z=zoom)
            server_idx += 1
            
            try:
                import requests
                headers = {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://www.amap.com/"
                }
                resp = requests.get(url, headers=headers, timeout=15)
                
                if resp.status_code == 200 and len(resp.content) > 1000:
                    tile_img = Image.open(__import__('io').BytesIO(resp.content)).convert("RGB")
                    
                    import numpy as np
                    if np.array(tile_img).std() > 10:
                        result_img.paste(tile_img, (dx * 256, dy * 256))
                        success_count += 1
                    else:
                        logger.warning(f"瓦片内容异常 ({tx},{ty})")
                else:
                    logger.warning(f"瓦片请求失败 ({tx},{ty}): HTTP {resp.status_code}")
                    
            except Exception as e:
                logger.warning(f"下载瓦片失败 ({tx},{ty}): {e}")
                
                if 'retry_count' not in locals():
                    retry_count = 0
                retry_count += 1
                
                if retry_count <= 2:
                    import time
                    time.sleep(0.3 * retry_count)
                    try:
                        resp_retry = requests.get(url, timeout=20)
                        if resp_retry.status_code == 200 and len(resp_retry.content) > 1000:
                            tile_img = Image.open(__import__('io').BytesIO(resp_retry.content)).convert("RGB")
                            result_img.paste(tile_img, (dx * 256, dy * 256))
                            success_count += 1
                            logger.info(f"重试成功: 瓦片({tx},{ty})")
                    except Exception as retry_err:
                        logger.error(f"重试也失败: {retry_err}")
    
    logger.info(f"图片生成完成: {lat:.6f},{lng:.6f} | 成功{success_count}/{grid*grid}块")
    return result_img, actual_center_lat, actual_center_lng

def apply_mask_highlight(image: Image.Image, center_x: int, center_y: int, 
                         radius: int = 150, darkness: float = 0.4) -> Image.Image:
    try:
        import numpy as np
        
        img_array = np.array(image).astype(float)
        h, w = img_array.shape[:2]
        
        y_coords, x_coords = np.ogrid[:h, :w]
        
        dist_sq = (x_coords - center_x) ** 2 + (y_coords - center_y) ** 2
        radius_sq = radius ** 2
        
        mask = np.ones((h, w), dtype=float)
        outside = dist_sq > radius_sq
        
        edge_dist = np.sqrt(np.maximum(dist_sq - radius_sq, 0))
        fade_width = radius * 0.3
        fade_mask = np.clip(edge_dist / fade_width, 0, 1)
        
        mask[outside] = 1.0 - (1.0 - darkness) * fade_mask[outside]
        
        mask_3d = mask[:, :, np.newaxis]
        result = (img_array * mask_3d).clip(0, 255).astype(np.uint8)
        
        return Image.fromarray(result)
    except ImportError:
        logger.warning("numpy未安装，无法应用蒙版效果")
        return image
    except Exception as e:
        logger.error(f"蒙版处理失败: {e}")
        return image

class CoordinateAnnotator:
    def __init__(self, root):
        self.root = root
        self.root.title("🎯 坐标标注工具 - 点击标注+蒙版预览")
        self.root.geometry("1300x900")
        
        self.current_image_path = None
        self.original_image = None
        self.display_image_data = None
        self.current_photo = None
        self.click_position = None
        self.original_coords = None
        self.true_original_coords = None
        self.company_name = None
        self.company_index = None
        
        self.scale_factor = 1.0
        self.image_offset_x = 0
        self.image_offset_y = 0
        
        self.mask_enabled = tk.BooleanVar(value=True)
        self.mask_radius = tk.IntVar(value=100)
        
        self.coords_cache = load_coords()
        self.corrected_coords = load_corrected_coords()

        # 清理不在企业列表中的缓存数据
        self.cleanup_cache()

        self.setup_ui()
        self.load_image_list()
        self.root.after(100, self.auto_search_missing_coords)

    def cleanup_cache(self):
        """清理不在企业列表中的缓存数据和图片"""
        from utils import load_companies, save_coords, save_corrected_coords

        companies = load_companies(validate=False)
        company_set = set(companies)

        # 清理 coords_cache
        coords_removed = []
        for company in list(self.coords_cache.keys()):
            if company not in company_set:
                coords_removed.append(company)
                del self.coords_cache[company]

        # 清理 corrected_coords
        corrected_removed = []
        for company in list(self.corrected_coords.keys()):
            if company not in company_set:
                corrected_removed.append(company)
                del self.corrected_coords[company]

        # 保存清理后的数据
        if coords_removed or corrected_removed:
            save_coords(self.coords_cache)
            save_corrected_coords(self.corrected_coords)
            logger.info(f"🧹 清理缓存: 移除 {len(coords_removed)} 个坐标缓存, {len(corrected_removed)} 个修正坐标")
            for name in coords_removed:
                logger.info(f"   - 移除坐标: {name}")
            for name in corrected_removed:
                logger.info(f"   - 移除修正: {name}")

        # 清理不在列表中的图片
        self.cleanup_images(company_set)

    def cleanup_images(self, company_set):
        """清理不在企业列表中的图片文件"""
        if not os.path.exists(OUTPUT_DIR):
            return

        removed_images = []
        for filename in os.listdir(OUTPUT_DIR):
            if not filename.endswith('.jpg'):
                continue

            # 从文件名提取企业名称 (格式: 01_企业名称.jpg)
            if '_' in filename:
                company_name = filename.split('_', 1)[1].rsplit('.', 1)[0]
                if company_name not in company_set:
                    filepath = os.path.join(OUTPUT_DIR, filename)
                    try:
                        os.remove(filepath)
                        removed_images.append(filename)
                    except Exception as e:
                        logger.warning(f"无法删除图片 {filename}: {e}")

        if removed_images:
            logger.info(f"🧹 清理图片: 移除 {len(removed_images)} 张不在列表中的图片")
            for name in removed_images:
                logger.info(f"   - {name}")
        
    def auto_search_missing_coords(self):
        missing = [item for item in self.image_list if not item['has_coords']]
        if not missing:
            return
        
        import requests
        from dotenv import load_dotenv
        env_path = os.path.join(BASE_DIR, "config", ".env")
        load_dotenv(dotenv_path=env_path)
        amap_key = os.environ.get("AMAP_API_KEY", "")
        
        if not amap_key or "your_" in amap_key:
            logger.warning("未配置API密钥，无法自动搜索POI")
            return
        
        total = len(missing)
        found = 0
        
        for i, item in enumerate(missing, 1):
            company = item['company']
            
            keywords_list = [company]
            temp = company
            for suffix in ['股份有限公司', '有限责任公司', '有限公司', '股份', '集团', '公司']:
                if temp.endswith(suffix):
                    temp = temp[:-len(suffix)]
                    break
            for prefix in ['上海', '上海市']:
                if temp.startswith(prefix):
                    temp = temp[len(prefix):]
                    break
            if temp and temp != company:
                keywords_list.append(temp)
            temp2 = company
            for prefix in ['上海', '上海市']:
                if temp2.startswith(prefix):
                    temp2 = temp2[len(prefix):]
                    break
            for suffix in ['股份有限公司', '有限责任公司', '有限公司', '股份', '集团', '公司']:
                if temp2.endswith(suffix):
                    temp2 = temp2[:-len(suffix)]
                    break
            if temp2 and temp2 not in keywords_list:
                keywords_list.append(temp2)
            
            found_coord = None
            for keywords in keywords_list:
                if found_coord:
                    break
                url = "https://restapi.amap.com/v3/place/text"
                params = {
                    "key": amap_key,
                    "keywords": keywords,
                    "city": "上海",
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
                            found_coord = (lat, lng)
                            logger.info(f"✓ [{i}/{total}] {company}: ({lat:.6f}, {lng:.6f}) via '{keywords}'")
                    else:
                        logger.info(f"POI搜索无结果: '{keywords}' status={data.get('status')} info={data.get('info')}")
                except Exception as e:
                    logger.error(f"搜索异常: {keywords} - {e}")
                
                import time
                time.sleep(0.15)
                self.root.update()
            
            if found_coord:
                self.coords_cache[company] = list(found_coord)
                found += 1
            else:
                logger.warning(f"✗ [{i}/{total}] 未找到: {company}")
        
        if found > 0:
            save_coords(self.coords_cache)
            self.coords_cache = load_coords()
            self.load_image_list()
            logger.info(f"自动搜索完成，找到 {found}/{total} 个坐标")
        
    def setup_ui(self):
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        control_frame = ttk.Frame(main_frame)
        control_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(control_frame, text="选择企业:", font=('Arial', 11, 'bold')).pack(side=tk.LEFT, padx=(0, 5))
        
        self.company_var = tk.StringVar()
        self.company_combo = ttk.Combobox(control_frame, textvariable=self.company_var, 
                                          state="readonly", width=35, font=('Arial', 10))
        self.company_combo.pack(side=tk.LEFT, padx=(0, 10))
        self.company_combo.bind("<<ComboboxSelected>>", self.on_company_selected)
        
        ttk.Button(control_frame, text="◀ 上一个", command=self.prev_image, width=9).pack(side=tk.LEFT, padx=2)
        ttk.Button(control_frame, text="下一个 ▶", command=self.next_image, width=9).pack(side=tk.LEFT, padx=2)
        
        ttk.Separator(control_frame, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)

        ttk.Button(control_frame, text="✓ 保存并生成", command=self.save_and_regenerate,
                   width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(control_frame, text="↩ 撤销", command=self.undo_annotation, 
                   width=8).pack(side=tk.LEFT, padx=2)
        
        settings_frame = ttk.Frame(control_frame)
        settings_frame.pack(side=tk.RIGHT, padx=(10, 0))
        
        ttk.Checkbutton(settings_frame, text="蒙版模式", variable=self.mask_enabled,
                       command=self.refresh_display).pack(side=tk.LEFT, padx=5)
        ttk.Label(settings_frame, text="半径:").pack(side=tk.LEFT, padx=(10, 2))
        radius_spin = ttk.Spinbox(settings_frame, from_=50, to=300, width=5, 
                                   textvariable=self.mask_radius, command=self.refresh_display)
        radius_spin.pack(side=tk.LEFT)
        radius_spin.bind("<Return>", lambda e: self.refresh_display())
        
        info_frame = ttk.LabelFrame(main_frame, text="坐标信息", padding="8")
        info_frame.pack(fill=tk.X, pady=(0, 8))
        
        info_grid = ttk.Frame(info_frame)
        info_grid.pack(fill=tk.X)
        
        row = 0
        ttk.Label(info_grid, text="企业:", font=('Arial', 9, 'bold')).grid(row=row, column=0, sticky=tk.W, padx=4)
        self.label_company = ttk.Label(info_grid, text="-", font=('Arial', 9))
        self.label_company.grid(row=row, column=1, sticky=tk.W, padx=4)
        
        ttk.Label(info_grid, text="原始坐标(POI):", font=('Arial', 9, 'bold')).grid(row=row, column=2, sticky=tk.W, padx=(15, 4))
        self.label_original = ttk.Label(info_grid, text="-", font=('Arial', 9), foreground='#555555')
        self.label_original.grid(row=row, column=3, sticky=tk.W, padx=4)
        
        row += 1
        ttk.Label(info_grid, text="当前显示:", font=('Arial', 9, 'bold')).grid(row=row, column=0, sticky=tk.W, padx=4)
        self.label_current = ttk.Label(info_grid, text="-", font=('Arial', 9), foreground='#0066cc')
        self.label_current.grid(row=row, column=1, sticky=tk.W, padx=4)
        
        ttk.Label(info_grid, text="校正后坐标:", font=('Arial', 9, 'bold')).grid(row=row, column=2, sticky=tk.W, padx=(15, 4))
        self.label_new = ttk.Label(info_grid, text="-", font=('Arial', 9), foreground='green')
        self.label_new.grid(row=row, column=3, sticky=tk.W, padx=4)
        
        row += 1
        ttk.Label(info_grid, text="点击位置:", font=('Arial', 9, 'bold')).grid(row=row, column=0, sticky=tk.W, padx=4)
        self.label_click = ttk.Label(info_grid, text="未点击", font=('Arial', 9), foreground='#0066cc')
        self.label_click.grid(row=row, column=1, sticky=tk.W, padx=4)
        
        ttk.Label(info_grid, text="像素偏移:", font=('Arial', 9, 'bold')).grid(row=row, column=2, sticky=tk.W, padx=(15, 4))
        self.label_offset = ttk.Label(info_grid, text="-", font=('Arial', 9))
        self.label_offset.grid(row=row, column=3, sticky=tk.W, padx=4)
        
        row += 1
        ttk.Label(info_grid, text="状态:", font=('Arial', 9, 'bold')).grid(row=row, column=0, sticky=tk.W, padx=4)
        self.label_status = ttk.Label(info_grid, text="待标注", font=('Arial', 9), foreground='orange')
        self.label_status.grid(row=row, column=1, columnspan=3, sticky=tk.W, padx=4)
        
        canvas_frame = ttk.LabelFrame(main_frame, text="📍 图片预览（点击建筑位置进行标注）", padding="5")
        canvas_frame.pack(fill=tk.BOTH, expand=True)
        
        self.canvas = tk.Canvas(canvas_frame, bg='#1a1a1a', cursor="crosshair")
        self.canvas.pack(fill=tk.BOTH, expand=True)
        
        self.canvas.bind("<Button-1>", self.on_canvas_click)
        self.canvas.bind("<MouseWheel>", self.on_mouse_wheel)
        self.canvas.bind("<Button-4>", self.on_mouse_wheel)
        self.canvas.bind("<Button-5>", self.on_mouse_wheel)
        self.root.bind("<Left>", lambda e: self.prev_image())
        self.root.bind("<Right>", lambda e: self.next_image())
        self.root.bind("<Control-s>", lambda e: self.save_and_regenerate())
        self.root.bind("<space>", lambda e: self.toggle_mask())
        
        hint_frame = ttk.Frame(main_frame)
        hint_frame.pack(fill=tk.X, pady=(8, 0))
        
        hints = "💡 点击图片标注 | ←→ 切换 | Ctrl+S保存+生成 | Space切换蒙版 | 蒙版模式下非选中区域变暗"
        ttk.Label(hint_frame, text=hints, font=('Arial', 9), foreground='gray').pack()

    def toggle_mask(self):
        self.mask_enabled.set(not self.mask_enabled.get())
        self.refresh_display()
        
    def refresh_display(self):
        if hasattr(self, 'current_item'):
            self.display_image_with_effects()
            
    def load_image_list(self):
        self.image_list = []

        from utils import COMPANIES_FILE, load_companies

        companies = load_companies(validate=False)  # 不验证企业名称，显示所有企业
        
        if not companies:
            logger.error(f"未在 {COMPANIES_FILE} 找到任何企业！")
            return
        
        logger.info(f"从 {COMPANIES_FILE} 加载企业列表: {len(companies)} 家")
        
        for idx, company in enumerate(companies, 1):
            coords = self.coords_cache.get(company, [])
            
            if isinstance(coords, list) and len(coords) >= 2:
                orig_lat, orig_lng = coords[0], coords[1]
            elif isinstance(coords, dict) and coords.get('lat') and coords.get('lng'):
                orig_lat, orig_lng = coords['lat'], coords['lng']
            else:
                orig_lat, orig_lng = None, None
            
            corrected = self.corrected_coords.get(company, {})
            is_corrected = bool(corrected.get('lat') and corrected.get('lng'))
            
            use_lat = corrected.get('lat') if is_corrected else orig_lat
            use_lng = corrected.get('lng') if is_corrected else orig_lng
            
            self.image_list.append({
                'file': f"{idx:02d}_{company}.jpg",
                'index': idx,
                'company': company,
                'original_lat': orig_lat,
                'original_lng': orig_lng,
                'use_lat': use_lat,
                'use_lng': use_lng,
                'is_corrected': is_corrected,
                'has_coords': bool(orig_lat and orig_lng)
            })
        
        with_coords = sum(1 for item in self.image_list if item['has_coords'])
        logger.info(f"共加载 {len(self.image_list)} 家企业 | 有坐标: {with_coords} | 待搜索POI: {len(self.image_list) - with_coords}")
        
        company_names = [item['company'] for item in self.image_list]
        self.company_combo['values'] = company_names
        
        if company_names:
            self.company_combo.set(company_names[0])
            self.on_company_selected(None)
        else:
            logger.error("未找到任何企业数据！")
            messagebox.showerror("错误", 
                               "未找到企业数据！\n\n"
                               "请检查:\n"
                               f"1. {COORDS_FILE} 文件是否存在\n"
                               f"2. 文件中是否包含坐标数据\n\n"
                               "当前状态: 坐标文件存在=" + str(os.path.exists(COORDS_FILE)) + 
                               ", 数据条数=" + str(len(self.coords_cache)))
            
    def on_company_selected(self, event):
        selected = self.company_var.get()
        if not selected:
            return
            
        for item in self.image_list:
            if item['company'] == selected:
                self.load_image(item)
                break
                
    def load_image(self, item):
        self.current_item = item
        self.company_name = item['company']
        self.company_index = item['index']
        
        true_orig_lat = item.get('original_lat')
        true_orig_lng = item.get('original_lng')
        
        if not (true_orig_lat and true_orig_lng):
            logger.warning(f"企业 '{item['company']}' 暂无坐标数据，请先运行主程序搜索POI")
            self.label_company.config(text=item['company'])
            self.label_original.config(text="待搜索POI")
            self.label_status.config(text="⚠️ 无坐标", foreground='red')
            self.label_new.config(text="-")
            self.label_current.config(text="-", foreground='#999999')
            self.label_offset.config(text="-")
            self.label_click.config(text="-", foreground='#999999')

            try:
                from PIL import Image, ImageDraw, ImageFont
                placeholder = Image.new('RGB', (768, 768), color=(240, 240, 240))
                draw = ImageDraw.Draw(placeholder)

                try:
                    font_large = ImageFont.truetype(os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts', 'msyh.ttc'), 24)
                    font_small = ImageFont.truetype(os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts', 'msyh.ttc'), 16)
                except:
                    font_large = ImageFont.load_default()
                    font_small = ImageFont.load_default()

                text1 = "暂无POI坐标"
                text2 = "请运行 python pv.py 搜索坐标"
                text3 = f"企业: {item['company']}"

                bbox1 = draw.textbbox((0, 0), text1, font=font_large)
                bbox2 = draw.textbbox((0, 0), text2, font=font_small)
                bbox3 = draw.textbbox((0, 0), text3, font=font_small)

                w1 = bbox1[2] - bbox1[0]
                w2 = bbox2[2] - bbox2[0]
                w3 = bbox3[2] - bbox3[0]

                cx = 384
                cy = 300

                draw.text((cx - w1//2, cy), text1, fill='#CC0000', font=font_large)
                draw.text((cx - w2//2, cy + 50), text2, fill='#666666', font=font_small)
                draw.text((cx - w3//2, cy + 100), text3, fill='#333333', font=font_small)

                self.original_image = placeholder
                self.display_image_with_effects()
            except Exception as e:
                logger.error(f"创建占位图失败: {e}")

            return
        
        self.true_original_coords = (true_orig_lat, true_orig_lng)
        
        corrected = self.corrected_coords.get(item['company'], {})
        
        if corrected.get('lat') and corrected.get('lng'):
            use_lat = corrected['lat']
            use_lng = corrected['lng']
            self.current_image_center = (use_lat, use_lng)
        else:
            use_lat = true_orig_lat
            use_lng = true_orig_lng
            self.current_image_center = (true_orig_lat, true_orig_lng)
        
        self.original_coords = (use_lat, use_lng)
        self.click_position = None
        
        self.label_company.config(text=item['company'])
        self.label_original.config(text=f"({true_orig_lat:.6f}, {true_orig_lng:.6f})")
        
        if corrected.get('lat') and corrected.get('lng'):
            use_lat = corrected['lat']
            use_lng = corrected['lng']
            
            self.label_status.config(text="已校正（可重新标注）", foreground='#008800')
            self.label_new.config(text=f"({corrected['lat']:.6f}, {corrected['lng']:.6f})")
            self.label_current.config(text=f"({use_lat:.6f}, {use_lng:.6f})", foreground='#008800')
            pixel_off = corrected.get('pixel_offset', {'x': 0, 'y': 0})
            self.label_offset.config(text=f"({pixel_off.get('x', 0):.0f}px, {pixel_off.get('y', 0):.0f}px)")
        else:
            use_lat = true_orig_lat
            use_lng = true_orig_lng
            
            self.label_status.config(text="待标注", foreground='orange')
            self.label_new.config(text="-")
            self.label_current.config(text=f"({use_lat:.6f}, {use_lng:.6f})", foreground='#0066cc')
            self.label_offset.config(text="-")
                
        self.label_click.config(text="未点击", foreground='#0066cc')
        
        try:
            self.label_status.config(text="正在下载图片...", foreground='#6666ff')
            self.root.update()
            
            self.original_image, actual_lat, actual_lng = build_tile_image(use_lat, use_lng, ZOOM_OUTPUT, GRID_OUTPUT)

            self.current_image_center = (actual_lat, actual_lng)

            logger.info(f"当前图片实际中心: ({actual_lat:.7f}, {actual_lng:.7f})")

            # 自动保存原始图片到文件
            self.auto_save_original_image()

            self.display_image_with_effects()

            if corrected.get('lat') and corrected.get('lng'):
                self.label_status.config(text="已校正（可重新标注）", foreground='#008800')
            else:
                self.label_status.config(text="待标注", foreground='orange')
                
        except Exception as e:
            messagebox.showerror("错误", f"无法加载图片:\n\n{str(e)}\n\n请检查网络连接。")
            self.label_status.config(text="加载失败", foreground='red')
            
    def display_image_with_effects(self):
        if not self.original_image:
            return
            
        display_img = self.original_image.copy()
        
        draw = ImageDraw.Draw(display_img)
        center_x, center_y = self.original_image.size[0] // 2, self.original_image.size[1] // 2
        
        orig_cross = 18
        draw.line([(center_x - orig_cross, center_y), (center_x + orig_cross, center_y)], 
                 fill=(100, 149, 237), width=2)
        draw.line([(center_x, center_y - orig_cross), (center_x, center_y + orig_cross)], 
                 fill=(100, 149, 237), width=2)
        draw.ellipse([(center_x - 5, center_y - 5), (center_x + 5, center_y + 5)], 
                    outline=(100, 149, 237), width=2)
        
        if self.click_position and self.mask_enabled.get():
            cx, cy = self.click_position
            radius = self.mask_radius.get()
            
            display_img = apply_mask_highlight(display_img, cx, cy, radius, darkness=0.3)
            
            draw = ImageDraw.Draw(display_img)
            r = max(40, min(radius, 220))
            
            draw.ellipse(
                [(cx - r, cy - r), (cx + r, cy + r)],
                outline=(255, 200, 0),
                width=4
            )
            draw.ellipse(
                [(cx - r - 2, cy - r - 2), (cx + r + 2, cy + r + 2)],
                outline=(255, 100, 0),
                width=2
            )
            
            cross = 22
            draw.line([(cx - cross, cy), (cx + cross, cy)], fill=(255, 50, 0), width=3)
            draw.line([(cx, cy - cross), (cx, cy + cross)], fill=(255, 50, 0), width=3)
            draw.ellipse([(cx - 6, cy - 6), (cx + 6, cy + 6)], outline=(255, 200, 0), width=2)
            
            draw.line([(center_x, center_y), (cx, cy)], 
                     fill=(255, 220, 0), width=2)
        elif self.click_position:
            cx, cy = self.click_position
            r = max(40, min(self.mask_radius.get(), 150))
            draw.ellipse(
                [(cx - r, cy - r), (cx + r, cy + r)],
                outline=(255, 165, 0),
                width=3
            )
            
            cross = 25
            draw.line([(cx - cross, cy), (cx + cross, cy)], fill=(255, 80, 0), width=2)
            draw.line([(cx, cy - cross), (cx, cy + cross)], fill=(255, 80, 0), width=2)
            
            draw.line([(center_x, center_y), (cx, cy)], 
                     fill=(255, 165, 0), width=2)
        
        canvas_w = self.canvas.winfo_width()
        canvas_h = self.canvas.winfo_height()
        
        if canvas_w < 10 or canvas_h < 10:
            self.root.after(100, self.display_image_with_effects)
            return
            
        img_w, img_h = display_img.size
        
        scale_w = canvas_w / img_w
        scale_h = canvas_h / img_h
        self.scale_factor = min(scale_w, scale_h, 1.0)
        
        new_w = int(img_w * self.scale_factor)
        new_h = int(img_h * self.scale_factor)
        
        self.display_image_data = display_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        self.current_photo = ImageTk.PhotoImage(self.display_image_data)
        
        self.canvas.delete("all")
        
        x_offset = (canvas_w - new_w) // 2
        y_offset = (canvas_h - new_h) // 2
        self.image_offset_x = x_offset
        self.image_offset_y = y_offset
        
        self.canvas.create_image(x_offset, y_offset, anchor=tk.NW, image=self.current_photo)
        self.canvas.config(scrollregion=self.canvas.bbox("all"))
        
    def on_canvas_click(self, event):
        if not self.original_image or not hasattr(self, 'current_image_center'):
            return

        click_x = (event.x - self.image_offset_x) / self.scale_factor
        click_y = (event.y - self.image_offset_y) / self.scale_factor
        
        img_w, img_h = self.original_image.size
        
        if 0 <= click_x <= img_w and 0 <= click_y <= img_h:
            self.click_position = (int(click_x), int(click_y))
            
            center_lat, center_lng = self.current_image_center

            new_lat, new_lng = pixel_to_latlng_precise(
                center_lat, center_lng,
                int(click_x), int(click_y),
                (img_w, img_h), ZOOM_OUTPUT
            )
            
            offset_x = click_x - img_w // 2
            offset_y = click_y - img_h // 2
            
            logger.info(f"点击: 像素({int(click_x)},{int(click_y)}) → 地理({new_lat:.7f},{new_lng:.7f}) | 基准中心({center_lat:.7f},{center_lng:.7f})")
            
            self.label_click.config(text=f"({int(click_x)}, {int(click_y)}) px")
            self.label_new.config(text=f"({new_lat:.6f}, {new_lng:.6f})")
            self.label_offset.config(text=f"({offset_x:.0f}px, {offset_y:.0f}px)")
            self.label_status.config(text="已点击，按Ctrl+S保存并生成新图片", foreground='#ff6600')
            
            self.display_image_with_effects()
            
    def on_mouse_wheel(self, event):
        pass
        
    def prev_image(self):
        current_idx = self.company_combo.current()
        if current_idx > 0:
            self.company_combo.current(current_idx - 1)
            self.on_company_selected(None)
            
    def next_image(self):
        current_idx = self.company_combo.current()
        if current_idx < len(self.image_list) - 1:
            self.company_combo.current(current_idx + 1)
            self.on_company_selected(None)
            
    def auto_save_original_image(self):
        """自动保存原始图片到输出目录"""
        if not self.original_image or not self.company_name:
            return

        try:
            if not os.path.exists(OUTPUT_DIR):
                os.makedirs(OUTPUT_DIR, exist_ok=True)

            img_path = os.path.join(OUTPUT_DIR, f"{self.company_index:02d}_{self.company_name}.jpg")

            # 直接保存原始图片
            self.original_image.save(img_path, format='JPEG', quality=95)
            logger.info(f"✓ 原始图片已自动保存: {img_path}")

        except Exception as e:
            logger.error(f"自动保存图片失败: {e}")

    def create_annotated_output_image(self, new_lat, new_lng):
        if not self.original_image:
            return self.original_image

        img = self.original_image.copy()
        
        center_x, center_y = img.size[0] // 2, img.size[1] // 2
        
        draw = ImageDraw.Draw(img)
        
        orig_cross = 18
        draw.line([(center_x - orig_cross, center_y), (center_x + orig_cross, center_y)], 
                 fill=(100, 149, 237), width=2)
        draw.line([(center_x, center_y - orig_cross), (center_x, center_y + orig_cross)], 
                 fill=(100, 149, 237), width=2)
        draw.ellipse([(center_x - 5, center_y - 5), (center_x + 5, center_y + 5)], 
                    outline=(100, 149, 237), width=2)
        
        if self.click_position and self.mask_enabled.get():
            cx, cy = self.click_position
            radius = self.mask_radius.get()
            
            img = apply_mask_highlight(img, cx, cy, radius, darkness=0.3)
            
            draw = ImageDraw.Draw(img)
            r = max(40, min(radius, 220))
            
            draw.ellipse(
                [(cx - r, cy - r), (cx + r, cy + r)],
                outline=(255, 200, 0),
                width=4
            )
            draw.ellipse(
                [(cx - r - 2, cy - r - 2), (cx + r + 2, cy + r + 2)],
                outline=(255, 100, 0),
                width=2
            )
            
            cross = 22
            draw.line([(cx - cross, cy), (cx + cross, cy)], fill=(255, 50, 0), width=3)
            draw.line([(cx, cy - cross), (cx, cy + cross)], fill=(255, 50, 0), width=3)
            draw.ellipse([(cx - 6, cy - 6), (cx + 6, cy + 6)], outline=(255, 200, 0), width=2)
            
            draw.line([(center_x, center_y), (cx, cy)], 
                     fill=(255, 220, 0), width=2)
        
        try:
            from PIL import ImageFont
            font_path = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts', 'msyh.ttc')
            font_title = ImageFont.truetype(font_path, 16)
            font_text = ImageFont.truetype(font_path, 14)
        except:
            font_title = ImageFont.load_default()
            font_text = ImageFont.load_default()
        
        true_orig_lat, true_orig_lng = self.true_original_coords
        
        offset_x = self.click_position[0] - img.size[0] // 2 if self.click_position else 0
        offset_y = self.click_position[1] - img.size[1] // 2 if self.click_position else 0
        
        lines = [
            ("坐标信息", font_title, True),
            (f"企业: {self.company_name}", font_text, False),
            (f"当前显示: ({self.current_image_center[0]:.6f}, {self.current_image_center[1]:.6f})", font_text, False),
            (f"点击位置: ({self.click_position[0]}, {self.click_position[1]})" if self.click_position else "点击位置: 未点击", font_text, False),
            (f"状态: 已校正(可重新标注)" if self.company_name in self.corrected_coords else "状态: 待标注", font_text, False),
            (f"原始坐标(POI): ({true_orig_lat:.6f}, {true_orig_lng:.6f})", font_text, False),
            (f"校正后坐标: ({new_lat:.6f}, {new_lng:.6f})", font_text, False),
            (f"像素偏移: ({offset_x}px, {offset_y}px)", font_text, False),
        ]
        
        y_pos = 10
        x_pos = 10
        line_height = 20
        
        for text, font, is_title in lines:
            color = (255, 215, 0) if is_title else (255, 255, 0)
            
            bbox = draw.textbbox((x_pos, y_pos), text, font=font)
            padding = 4
            draw.rectangle(
                [bbox[0] - padding, bbox[1] - padding, bbox[2] + padding, bbox[3] + padding],
                fill=(0, 0, 0, 180)
            )
            
            draw.text((x_pos, y_pos), text, fill=color, font=font)
            y_pos += line_height
        
        logger.info(f"标注图片已生成: 包含蒙版、圆圈、准星标记、信息水印")
        return img
        
    def save_and_regenerate(self):
        if not self.click_position or not self.company_name:
            if self.company_name and self.company_name in self.corrected_coords:
                corrected = self.corrected_coords[self.company_name]
                if corrected.get('lat') and corrected.get('lng'):
                    self.next_image()
                    return
            messagebox.showwarning("提示", "请先在图片上点击选择新位置！\n\n在建筑屋顶中心位置点击鼠标左键。")
            return
            
        center_lat, center_lng = self.current_image_center

        new_lat, new_lng = pixel_to_latlng_precise(
            center_lat, center_lng,
            self.click_position[0], self.click_position[1],
            self.original_image.size, ZOOM_OUTPUT
        )
        
        logger.info(f"保存: 像素{self.click_position} → 地理({new_lat:.7f},{new_lng:.7f}) | 基准中心像素({center_px:.1f},{center_py:.1f})")
        
        true_orig_lat, true_orig_lng = self.true_original_coords
        
        self.corrected_coords[self.company_name] = {
            'lat': new_lat,
            'lng': new_lng,
            'original_lat': true_orig_lat,
            'original_lng': true_orig_lng,
            'pixel_offset': {
                'x': self.click_position[0] - self.original_image.size[0] // 2,
                'y': self.click_position[1] - self.original_image.size[1] // 2
            },
            'timestamp': time.strftime("%Y-%m-%d %H:%M:%S")
        }
        
        save_corrected_coords(self.corrected_coords)
        
        self.coords_cache[self.company_name] = [new_lat, new_lng]
        save_coords(self.coords_cache)
        
        self.label_status.config(text="✓ 已保存，正在下载新图片...", foreground='green')
        self.root.update()
        
        try:
            logger.info(f"开始生成标注图片: {self.company_name} @ ({new_lat:.6f}, {new_lng:.6f})")
            
            self.original_image, new_actual_lat, new_actual_lng = build_tile_image(new_lat, new_lng, ZOOM_OUTPUT, GRID_OUTPUT)
            
            logger.info(f"新图片实际中心: ({new_actual_lat:.7f}, {new_actual_lng:.7f})")
            
            annotated_img = self.create_annotated_output_image(new_lat, new_lng)
            
            self.click_position = None
            self.display_image_with_effects()
            
            self.label_status.config(text="✓ 标注图片已生成!", foreground='#00aa00')
            self.label_new.config(text=f"({new_lat:.6f}, {new_lng:.6f})")
            self.label_current.config(text=f"({new_lat:.6f}, {new_lng:.6f})", foreground='#00aa00')
            
            if not os.path.exists(OUTPUT_DIR):
                os.makedirs(OUTPUT_DIR, exist_ok=True)
                logger.info(f"创建输出目录: {OUTPUT_DIR}")
            
            import io
            
            img_buffer = io.BytesIO()
            try:
                annotated_img.save(img_buffer, format='JPEG', quality=95)
                img_data = img_buffer.getvalue()
                logger.info(f"标注图片已编码到内存: {len(img_data) / 1024:.1f} KB")
            except Exception as encode_err:
                logger.error(f"图片编码失败: {encode_err}")
                img_data = None
            
            img_path = os.path.join(OUTPUT_DIR, f"{self.company_index:02d}_{self.company_name}.jpg")
            save_success = False
            
            if img_data:
                for attempt in range(5):
                    target_path = img_path if attempt == 0 else (
                        img_path.rsplit('.', 1)[0] + f'_v{attempt}.jpg'
                    )
                    
                    try:
                        if os.path.exists(target_path):
                            try:
                                os.chmod(target_path, 0o777)
                            except:
                                pass
                            
                            for retry in range(3):
                                try:
                                    os.remove(target_path)
                                    break
                                except PermissionError:
                                    logger.warning(f"文件被占用, 等待释放... (尝试{retry+1})")
                                    time.sleep(0.5)
                        
                        with open(target_path, 'wb') as f:
                            f.write(img_data)
                        
                        actual_size = os.path.getsize(target_path)
                        save_success = True
                        logger.info(f"✓✓✓ 标注图片保存成功 (尝试{attempt+1}): {target_path}")
                        logger.info(f"  文件大小: {actual_size / 1024:.1f} KB")
                        
                        if attempt > 0:
                            try:
                                import shutil
                                shutil.copy2(target_path, img_path)
                                logger.info(f"已复制到标准路径: {img_path}")
                                os.remove(target_path)
                            except Exception as copy_err:
                                logger.warning(f"复制到标准路径失败: {copy_err}")
                        
                        break
                        
                    except PermissionError as pe:
                        logger.error(f"❌ 权限错误 (尝试{attempt+1}): {pe}")
                        logger.error(f"  目标路径: {target_path}")
                        time.sleep(1.0)
                    except OSError as oe:
                        logger.error(f"❌ 系统错误 (尝试{attempt+1}): {oe}")
                        time.sleep(0.8)
                    except Exception as write_err:
                        logger.error(f"❌ 写入失败 (尝试{attempt+1}): {write_err}")
                        time.sleep(0.5)
                
                if not save_success:
                    temp_dir = os.environ.get('TEMP', 'C:\\\\Temp')
                    fallback_paths = [
                        os.path.join(temp_dir, f"pv_{self.company_name}_{int(time.time())}.jpg"),
                        os.path.join(BASE_DIR, f"{self.company_name}_fallback.jpg"),
                        os.path.join(os.getcwd(), f"emergency_{self.company_name}.jpg")
                    ]
                    
                    saved_fallback = False
                    for fb_path in fallback_paths:
                        try:
                            with open(fb_path, 'wb') as f:
                                f.write(img_data)
                            logger.warning(f"⚠️ 已保存到备用位置: {fb_path}")
                            logger.warning(f"  请手动移动到: {img_path}")
                            messagebox.showwarning("⚠️ 保存异常", 
                                               f"原路径无法写入！\n\n"
                                               f"✅ 已保存到备用位置:\n{fb_path}\n\n"
                                               f"📋 请手动将此文件移动到:\n"
                                               f"{img_path}\n\n"
                                               f"可能原因: 文件被其他程序打开、权限不足、磁盘满")
                            saved_fallback = True
                            break
                        except Exception as fb_err:
                            logger.error(f"备用位置也失败: {fb_path}")
                    
                    if not saved_fallback:
                        logger.critical("所有保存方式都失败了!")
                        try:
                            base64_data = __import__('base64').b64encode(img_data).decode()
                            logger.info(f"Base64数据长度: {len(base64_data)} (可从日志恢复)")
                        except:
                            pass
                        messagebox.showerror("💥 致命错误", 
                                           "图片完全无法保存！\n\n"
                                           "可能原因:\n"
                                           "• 磁盘空间不足\n"
                                           "• 所有目录无写权限\n"
                                           "• 系统严重异常\n\n"
                                           "请检查系统后重试。")
            
            time.sleep(0.3)
            self.next_image()
            
        except Exception as e:
            logger.error(f"生成图片失败: {e}")
            messagebox.showerror("错误", f"生成图片失败:\n\n{str(e)}\n\n请检查网络连接后重试。")
            self.label_status.config(text="生成失败", foreground='red')
        
    def undo_annotation(self):
        if self.company_name and self.company_name in self.corrected_coords:
            del self.corrected_coords[self.company_name]
            save_corrected_coords(self.corrected_coords)
            
            true_lat, true_lng = self.true_original_coords
            self.coords_cache[self.company_name] = [true_lat, true_lng]
            save_coords(self.coords_cache)
                
            self.click_position = None
            self.label_status.config(text="已撤销，恢复原始坐标", foreground='#cc0000')
            self.label_new.config(text="-")
            self.label_click.config(text="未点击", foreground='#0066cc')
            self.label_offset.config(text="-")
            self.label_current.config(text=f"({true_lat:.6f}, {true_lng:.6f})", foreground='#0066cc')
            
            self.load_image(self.current_item)


def main():
    root = tk.Tk()
    app = CoordinateAnnotator(root)
    root.mainloop()


if __name__ == "__main__":
    main()
