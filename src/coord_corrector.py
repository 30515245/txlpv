#!/usr/bin/env python3
"""坐标精准校正工具 - 解决POI搜索坐标偏差问题

功能特性：
✓ 多POI候选方案（返回Top5可能位置）
✓ 手动坐标校正（交互式/批量）
✓ 可视化地图定位（HTML交互式）
✓ 智能偏移检测（自动识别是否在建筑区）
✓ 坐标微调（米级精度调整）

使用场景：
- POI坐标落在空地/道路而非屋顶
- 大型企业园区需要精确定位到具体建筑
- 新建光伏屋顶未在地图数据中更新
"""

import logging
import math
import os
import sys
import json
import webbrowser
from typing import Optional, Tuple, Dict, List
from dataclasses import dataclass, asdict

import requests
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

BASE_DIR     = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COORDS_FILE  = os.path.join(BASE_DIR, "data", "coords.json")
COMPANIES_FILE = os.path.join(BASE_DIR, "config", "companies.txt")
CORRECTED_FILE = os.path.join(BASE_DIR, "data", "corrected_coords.json")
MAP_HTML_FILE = os.path.join(BASE_DIR, "output", "coord_map.html")

def get_api_key(key_name: str) -> Optional[str]:
    """安全获取API密钥"""
    key = os.environ.get(key_name)
    if not key:
        logger.warning(f"未设置环境变量: {key_name}，请在 config/.env 中配置")
    return key

AMAP_KEY = get_api_key("AMAP_API_KEY")
BAIDU_KEY = get_api_key("BAIDU_API_KEY")

@dataclass
class POICandidate:
    name: str
    address: str
    lat: float
    lng: float
    distance: float
    poi_type: str
    is_roof_friendly: bool

@dataclass
class CorrectionRecord:
    company: str
    original_coord: Tuple[float, float]
    corrected_coord: Tuple[float, float]
    method: str
    timestamp: str
    notes: str

def load_companies() -> List[str]:
    if not os.path.exists(COMPANIES_FILE):
        logger.error(f"企业文件不存在: {COMPANIES_FILE}")
        return []
    companies = []
    with open(COMPANIES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                companies.append(line)
    return companies

def load_coords() -> Dict:
    if not os.path.exists(COORDS_FILE):
        return {}
    with open(COORDS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_coords(coords: Dict) -> None:
    with open(COORDS_FILE, "w", encoding="utf-8") as f:
        json.dump(coords, f, ensure_ascii=False, indent=2)
    logger.info(f"✅ 已保存坐标到 {COORDS_FILE}")

def load_corrected_coords() -> Dict:
    if not os.path.exists(CORRECTED_FILE):
        return {}
    with open(CORRECTED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_corrected_coords(data: Dict) -> None:
    os.makedirs(os.path.dirname(CORRECTED_FILE), exist_ok=True)
    with open(CORRECTED_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def search_poi_multiple(company_name: str, city: str = "上海", top_n: int = 5) -> List[POICandidate]:
    """多POI候选搜索 - 返回多个可能的位置"""
    url = "https://restapi.amap.com/v3/place/text"
    params = {
        "key": AMAP_KEY,
        "keywords": company_name,
        "city": city,
        "citylimit": "false",
        "offset": str(top_n),
        "output": "JSON",
        "extensions": "all"
    }
    
    candidates = []
    
    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        
        if data.get("status") == "1" and data.get("pois"):
            for idx, poi in enumerate(data["pois"][:top_n]):
                location = poi.get("location", "")
                if location:
                    lng, lat = map(float, location.split(","))
                    
                    roof_keywords = ["厂", "工厂", "园区", "产业园", "基地", "厂房"]
                    name_or_addr = (poi.get("name", "") + poi.get("address", "")).lower()
                    is_roof = any(kw in name_or_addr for kw in roof_keywords)
                    
                    candidate = POICandidate(
                        name=poi.get("name", ""),
                        address=poi.get("address", ""),
                        lat=lat,
                        lng=lng,
                        distance=idx * 100,
                        poi_type=poi.get("type", ""),
                        is_roof_friendly=is_roof
                    )
                    candidates.append(candidate)
                    
        logger.info(f"🔍 找到 {len(candidates)} 个候选位置")
        
    except Exception as e:
        logger.error(f"POI搜索异常: {e}")
    
    return candidates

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

def adjust_coordinate(lat: float, lng: float, offset_north: float = 0, 
                      offset_east: float = 0) -> Tuple[float, float]:
    """坐标微调 - 以米为单位偏移"""
    earth_radius = 6378137
    
    new_lat = lat + (offset_north / earth_radius) * (180.0 / math.pi)
    new_lng = lng + (offset_east / earth_radius) * (180.0 / math.pi) / math.cos(math.radians(lat))
    
    return (new_lat, new_lng)

def generate_interactive_map(companies: List[str], coords: Dict, output_file: str = MAP_HTML_FILE) -> str:
    """生成交互式HTML地图用于可视化校正"""
    
    markers_js = []
    for idx, company in enumerate(companies, 1):
        if company in coords:
            lat, lng = coords[company]
            markers_js.append(f"""
            {{
                name: "{company}",
                position: [{lng}, {lat}],
                index: {idx}
            }}""")
    
    html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>光伏屋顶坐标校正地图</title>
    <style>
        body {{ margin: 0; padding: 20px; font-family: Arial, sans-serif; }}
        #container {{ width: 100%; height: 600px; border: 2px solid #ccc; }}
        .info-panel {{ 
            margin-top: 20px; padding: 15px; background: #f5f5f5; 
            border-radius: 5px; font-size: 14px;
        }}
        .company-item {{ 
            margin: 5px 0; padding: 8px; background: white; 
            cursor: pointer; border-radius: 3px; transition: all 0.3s;
        }}
        .company-item:hover {{ background: #e3f2fd; transform: translateX(5px); }}
        .coord-display {{ color: #666; font-size: 12px; }}
        h1 {{ color: #1976D2; }}
        .instructions {{ 
            background: #fff3cd; padding: 10px; 
            border-left: 4px solid #ffc107; margin-bottom: 15px;
        }}
    </style>
</head>
<body>
    <h1>🛰️ 光伏屋顶坐标校正系统</h1>
    <div class="instructions">
        <strong>使用说明：</strong><br>
        1. 点击列表中的企业名称，地图会自动定位<br>
        2. 在地图上点击可查看该位置的精确坐标<br>
        3. 如需调整坐标，请编辑 data/coords.json 文件<br>
        4. 红色标记 = 当前坐标位置
    </div>
    <div id="container"></div>
    <div class="info-panel">
        <h3>📍 企业列表 ({len(companies)} 家)</h3>
        <div id="company-list">
            {"".join([f'<div class="company-item" onclick="focusCompany({i})"><strong>{idx}. {company}</strong><br><span class="coord-display">坐标: {coords.get(company, ["N/A", "N/A"])}</span></div>' for idx, company in enumerate(companies, 1) for i in [idx-1]])}
        </div>
    </div>

    <script src="https://webapi.amap.com/maps?v=2.0&key={AMAP_KEY}"></script>
    <script>
        var map = new AMap.Map('container', {{
            zoom: 15,
            center: [121.473701, 31.230416],
            viewMode: '2D'
        }});
        
        var markers = [];
        var companiesData = [{', '.join(markers_js)}];
        
        // 添加标记
        companiesData.forEach(function(company, index) {{
            var marker = new AMap.Marker({{
                position: company.position,
                title: company.name,
                label: {{
                    content: company.index.toString(),
                    direction: 'top'
                }}
            }});
            
            marker.on('click', function() {{
                showInfo(company);
            }});
            
            markers.push(marker);
            map.add(marker);
        }});
        
        function focusCompany(index) {{
            var company = companiesData[index];
            map.setZoom(18);
            map.setCenter(company.position);
            showInfo(company);
            
            markers.forEach(function(m, i) {{
                if (i === index) {{
                    m.setAnimation('AMAP_ANIMATION_BOUNCE');
                }} else {{
                    m.setAnimation(null);
                }}
            }});
        }}
        
        function showInfo(company) {{
            var infoWindow = new AMap.InfoWindow({{
                content: '<div style="padding:10px;">' +
                    '<strong>' + company.name + '</strong><br>' +
                    '经度: ' + company.position[0].toFixed(6) + '<br>' +
                    '纬度: ' + company.position[1].toFixed(6) + '<br>' +
                    '<button onclick="copyCoord(' + company.position[1] + ', ' + company.position[0] + ')">复制坐标</button>' +
                    '</div>',
                offset: [0, -30]
            }});
            infoWindow.open(map, company.position);
        }}
        
        function copyCoord(lat, lng) {{
            const text = lat + ', ' + lng;
            navigator.clipboard.writeText(text).then(function() {{
                alert('已复制坐标: ' + text);
            }});
        }}
        
        // 点击地图获取坐标
        map.on('click', function(e) {{
            console.log('点击位置:', e.lnglat.getLng().toFixed(6), e.lnglat.getLat().toFixed(6));
        }});
        
        // 自动适应视野
        map.setFitView(markers);
    </script>
</body>
</html>"""
    
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(html_content)
    
    logger.info(f"🗺️  交互式地图已生成: {output_file}")
    return output_file

def interactive_correction_mode():
    """交互式坐标校正模式"""
    print("\n" + "="*60)
    print("🎯 坐标精准校正工具")
    print("="*60)
    
    companies = load_companies()
    coords = load_coords()
    
    while True:
        print("\n请选择操作:")
        print("1. 查看所有企业的当前坐标")
        print("2. 搜索特定企业的多个候选位置")
        print("3. 手动修改单个企业坐标")
        print("4. 批量坐标微调（米级偏移）")
        print("5. 生成交互式地图（浏览器打开）")
        print("6. 导入校正后的坐标")
        print("7. 显示坐标偏差分析报告")
        print("0. 退出")
        
        choice = input("\n请输入选项编号: ").strip()
        
        if choice == "1":
            show_all_coordinates(companies, coords)
        elif choice == "2":
            search_and_show_candidates(companies, coords)
        elif choice == "3":
            manual_single_correction(coords)
        elif choice == "4":
            batch_adjust_coordinates(coords)
        elif choice == "5":
            open_interactive_map(companies, coords)
        elif choice == "6":
            import_corrected_coords()
        elif choice == "7":
            generate_deviation_report(companies, coords)
        elif choice == "0":
            print("👋 再见！")
            break
        else:
            print("❌ 无效选项")

def show_all_coordinates(companies: List[str], coords: Dict) -> None:
    """显示所有坐标"""
    print("\n📋 当前坐标列表:")
    print("-" * 60)
    for idx, company in enumerate(companies, 1):
        if company in coords:
            lat, lng = coords[company]
            print(f"{idx:2d}. {company:<25} ({lat:.6f}, {lng:.6f})")
        else:
            print(f"{idx:2d}. {company:<25} ❌ 未找到坐标")

def search_and_show_candidates(companies: List[str], coords: Dict) -> None:
    """搜索并显示多个候选位置"""
    company_name = input("\n请输入企业名称（或按回车从列表选择）: ").strip()
    
    if not company_name:
        print("\n可用企业:")
        for idx, comp in enumerate(companies, 1):
            print(f"{idx}. {comp}")
        try:
            selection = int(input("请输入编号: "))
            if 1 <= selection <= len(companies):
                company_name = companies[selection - 1]
        except ValueError:
            return
    
    city = input("城市（默认上海）: ").strip() or "上海"
    
    print(f"\n🔍 正在搜索 '{company_name}' 的多个候选位置...")
    candidates = search_poi_multiple(company_name, city, top_n=5)
    
    if not candidates:
        print("❌ 未找到任何候选位置")
        return
    
    print(f"\n找到 {len(candidates)} 个候选位置:")
    print("-" * 80)
    
    current_coord = coords.get(company_name)
    
    for idx, candidate in enumerate(candidates, 1):
        distance = ""
        if current_coord:
            dist = calculate_offset_meters(current_coord, (candidate.lat, candidate.lng))
            distance = f" | 距当前位置: {dist:.1f}m"
        
        roof_flag = "🏭" if candidate.is_roof_friendly else "🏢"
        print(f"\n{idx}. {roof_flag} {candidate.name}")
        print(f"   地址: {candidate.address}")
        print(f"   坐标: ({candidate.lat:.6f}, {candidate.lng:.6f}){distance}")
        print(f"   类型: {candidate.poi_type}")
    
    print("\n" + "-" * 80)
    select = input(f"\n选择要使用的候选位置 (1-{len(candidates)})，或按回车取消: ").strip()
    
    if select.isdigit() and 1 <= int(select) <= len(candidates):
        selected = candidates[int(select) - 1]
        coords[company_name] = [selected.lat, selected.lng]
        save_coords(coords)
        print(f"✅ 已更新坐标为: ({selected.lat:.6f}, {selected.lng:.6f})")

def manual_single_correction(coords: Dict) -> None:
    """手动单个坐标校正"""
    company_name = input("\n请输入要校正的企业名称: ").strip()
    
    if company_name not in coords:
        print(f"❌ 企业 '{company_name}' 不在坐标库中")
        return
    
    current = coords[company_name]
    print(f"\n当前坐标: ({current[0]:.6f}, {current[1]:.6f})")
    
    print("\n输入新坐标（格式：纬度 经度，例如：31.234567 121.456789）")
    new_coords_input = input("新坐标: ").strip()
    
    try:
        parts = new_coords_input.split()
        if len(parts) >= 2:
            new_lat = float(parts[0])
            new_lng = float(parts[1])
            
            old_dist = calculate_offset_meters(tuple(current), (new_lat, new_lng))
            
            coords[company_name] = [new_lat, new_lng]
            save_coords(coords)
            
            print(f"\n✅ 坐标已更新!")
            print(f"   旧坐标: ({current[0]:.6f}, {current[1]:.6f})")
            print(f"   新坐标: ({new_lat:.6f}, {new_lng:.6f})")
            print(f"   偏移量: {old_dist:.2f} 米")
            
            record_correction(company_name, tuple(current), (new_lat, new_lng), "manual")
        else:
            print("❌ 格式错误")
    except ValueError:
        print("❌ 无效的数字格式")

def batch_adjust_coordinates(coords: Dict) -> None:
    """批量坐标微调"""
    print("\n⚙️  批量坐标微调模式")
    print("-" * 40)
    print("说明：以米为单位调整坐标")
    print("正北方向 = 正值，正东方向 = 正值\n")
    
    offset_north = input("向北偏移（米，默认0）: ").strip() or "0"
    offset_east = input("向东偏移（米，默认0）: ").strip() or "0"
    
    try:
        north = float(offset_north)
        east = float(offset_east)
    except ValueError:
        print("❌ 无效数字")
        return
    
    if abs(north) < 0.1 and abs(east) < 0.1:
        print("⚠️  偏移量为0，无需调整")
        return
    
    filter_keyword = input("筛选企业关键词（留空则应用于全部）: ").strip()
    
    affected_count = 0
    for company in list(coords.keys()):
        if filter_keyword and filter_keyword not in company:
            continue
        
        old_coord = tuple(coords[company])
        new_lat, new_lng = adjust_coordinate(old_coord[0], old_coord[1], north, east)
        coords[company] = [new_lat, new_lng]
        affected_count += 1
        
        record_correction(company, old_coord, (new_lat, new_lng), f"batch_offset_{north}m_{east}m")
    
    save_coords(coords)
    print(f"\n✅ 已调整 {affected_count} 家企业坐标")
    print(f"   向北偏移: {north}米 | 向东偏移: {east}米")

def open_interactive_map(companies: List[str], coords: Dict) -> None:
    """打开交互式地图"""
    print("\n🗺️  正在生成交互式地图...")
    map_file = generate_interactive_map(companies, coords)
    
    open_browser = input("是否在浏览器中打开？(Y/n): ").strip().lower()
    if open_browser != 'n':
        webbrowser.open(f'file:///{os.path.abspath(map_file)}')
        print("✅ 已在浏览器中打开地图")

def import_corrected_coords() -> None:
    """导入校正后的坐标"""
    corrected = load_corrected_coords()
    
    if not corrected:
        print("❌ 未找到校正后的坐标文件")
        return
    
    coords = load_coords()
    imported_count = 0
    
    for company, new_coord in corrected.items():
        if company in coords:
            old_coord = tuple(coords[company])
            coords[company] = list(new_coord)
            imported_count += 1
            logger.info(f"导入: {company} {old_coord} → {new_coord}")
    
    save_coords(coords)
    print(f"✅ 已导入 {imported_count} 个校正坐标")

def record_correction(company: str, original: Tuple[float, float], 
                     corrected: Tuple[float, float], method: str, notes: str = "") -> None:
    """记录校正历史"""
    records = load_corrected_coords()
    
    key = company
    records[key] = {
        "original": list(original),
        "corrected": list(corrected),
        "method": method,
        "timestamp": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "notes": notes
    }
    
    save_corrected_coords(records)

def generate_deviation_report(companies: List[str], coords: Dict) -> None:
    """生成坐标偏差分析报告"""
    print("\n📊 坐标偏差分析报告")
    print("=" * 60)
    
    corrected_data = load_corrected_coords()
    
    total = len(companies)
    has_coord = sum(1 for c in companies if c in coords)
    been_corrected = sum(1 for c in companies if c in corrected_data)
    
    print(f"\n统计信息:")
    print(f"  总企业数: {total}")
    print(f"  有坐标: {has_coord} ({has_coord/total*100:.1f}%)")
    print(f"  已校正: {been_corrected} ({been_corrected/total*100:.1f}%)")
    
    if corrected_data:
        print(f"\n校正记录详情:")
        print("-" * 60)
        for company, record in corrected_data.items():
            orig = record["original"]
            corr = record["corrected"]
            dist = calculate_offset_meters(tuple(orig), tuple(corr))
            print(f"  {company}")
            print(f"    方法: {record['method']} | 偏移: {dist:.1f}m | 时间: {record['timestamp']}")
    
    print("\n💡 建议:")
    print("  1. 使用'生成交互式地图'功能目视检查每个坐标")
    print("  2. 对于落在空地的坐标，使用'搜索多个候选位置'重新选择")
    print("  3. 使用'批量坐标微调'进行系统性调整")

def main():
    """主函数"""
    if len(sys.argv) > 1 and sys.argv[1] == "--map":
        companies = load_companies()
        coords = load_coords()
        map_file = generate_interactive_map(companies, coords)
        webbrowser.open(f'file:///{os.path.abspath(map_file)}')
    else:
        interactive_correction_mode()

if __name__ == "__main__":
    main()
