#!/usr/bin/env python3
"""数据清理工具 - 清除所有缓存和测试数据

使用场景：
- 更换了 config/companies.txt 后需要重新开始
- 清理测试数据准备正式使用
- 重置项目到初始状态（保留配置文件）
"""

import os
import sys
import json
import shutil
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from .utils import DATA_DIR, OUTPUT_DIR, COORDS_FILE, CORRECTED_COORDS_FILE, PROGRESS_FILE
except ImportError:
    from utils import DATA_DIR, OUTPUT_DIR, COORDS_FILE, CORRECTED_COORDS_FILE, PROGRESS_FILE

def clear_all_cache(backup: bool = True):
    """清除所有缓存数据"""
    
    print("=" * 60)
    print("🧹 PV1 数据清理工具")
    print("=" * 60)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    files_to_clear = {
        "坐标缓存": COORDS_FILE,
        "校正记录": CORRECTED_COORDS_FILE,
        "下载进度": PROGRESS_FILE,
        "质量日志": os.path.join(DATA_DIR, "quality_log.json"),
        "质量摘要": os.path.join(DATA_DIR, "quality_log_summary.txt"),
    }
    
    cleared_files = []
    backup_dir = None
    
    if backup:
        backup_dir = os.path.join(DATA_DIR, f"backup_{timestamp}")
        os.makedirs(backup_dir, exist_ok=True)
        print(f"\n📦 备份目录: {backup_dir}")
    
    for name, file_path in files_to_clear.items():
        if os.path.exists(file_path):
            file_size = os.path.getsize(file_path)
            
            if backup:
                try:
                    shutil.copy2(file_path, backup_dir)
                    print(f"  ✅ 已备份: {name} ({file_size/1024:.1f}KB)")
                except Exception as e:
                    print(f"  ⚠️ 备份失败: {name} - {e}")
            
            try:
                with open(file_path, 'w', encoding='utf-8') as f:
                    if file_path.endswith('.json'):
                        json.dump({}, f, ensure_ascii=False, indent=2)
                    else:
                        f.write("")
                cleared_files.append(name)
                print(f"  🗑️ 已清理: {name}")
            except Exception as e:
                print(f"  ❌ 清理失败: {name} - {e}")
        else:
            print(f"  ℹ️ 不存在: {name}")
    
    output_images_dir = os.path.join(OUTPUT_DIR)
    image_count = 0
    
    if os.path.exists(output_images_dir):
        for filename in os.listdir(output_images_dir):
            if filename.endswith(('.jpg', '.jpeg', '.png')):
                filepath = os.path.join(output_images_dir, filename)
                
                if backup and backup_dir:
                    img_backup = os.path.join(backup_dir, "images")
                    os.makedirs(img_backup, exist_ok=True)
                    try:
                        shutil.move(filepath, img_backup)
                        image_count += 1
                    except:
                        pass
                else:
                    try:
                        os.remove(filepath)
                        image_count += 1
                    except:
                        pass
    
    if image_count > 0:
        cleared_files.append(f"输出图片 ({image_count}张)")
        print(f"  🗑️ 已清理: {image_count} 张图片")
    
    print("\n" + "=" * 60)
    print(f"✅ 清理完成！共清理 {len(cleared_files)} 项")
    
    if backup and backup_dir:
        print(f"\n💾 备份位置: {backup_dir}")
        print("   如需恢复数据，请从备份目录复制回 data/")
    
    print("\n下一步操作:")
    print("  1. 运行主程序重新搜索POI:")
    print("     cd src && python pv.py")
    print("  2. 或运行标注工具:")
    print("     cd src && python annotator.py")
    print("=" * 60)
    
    return len(cleared_files)

def show_current_data_status():
    """显示当前数据状态"""
    
    print("\n📊 当前数据状态:")
    print("-" * 40)
    
    files_info = {
        "企业列表": ("config/companies.txt", lambda p: sum(1 for line in open(p, 'r', encoding='utf-8') if line.strip() and not line.startswith('#'))),
        "坐标缓存": (COORDS_FILE, lambda p: len(json.load(open(p, 'r', encoding='utf-8'))) if os.path.exists(p) else 0),
        "校正记录": (CORRECTED_COORDS_FILE, lambda p: len(json.load(open(p, 'r', encoding='utf-8'))) if os.path.exists(p) else 0),
    }
    
    for name, (path, count_func) in files_info.items():
        full_path = os.path.join(DATA_DIR, "..", path) if not os.path.isabs(path) else path
        
        if os.path.exists(full_path):
            try:
                count = count_func(full_path)
                size = os.path.getsize(full_path)
                modified = datetime.fromtimestamp(os.path.getmtime(full_path)).strftime("%Y-%m-%d %H:%M")
                
                status = "✅" if count > 0 else "⚠️ 空"
                print(f"  {status} {name:<12}: {count:>3} 条 | {size/1024:>6.1f}KB | {modified}")
            except Exception as e:
                print(f"  ❌ {name}: 读取错误 - {e}")
        else:
            print(f"  ❌ {name}: 文件不存在")
    
    output_dir = OUTPUT_DIR
    if os.path.exists(output_dir):
        images = [f for f in os.listdir(output_dir) if f.endswith(('.jpg', '.jpeg', '.png'))]
        print(f"  {'✅' if images else '⚠️'} 输出图片{'':<9}: {len(images):>3} 张")
    else:
        print(f"  ⚠️ 输出图片      : 目录不存在")

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="PV1 数据清理工具")
    parser.add_argument("--no-backup", action="store_true", help="不创建备份直接删除")
    parser.add_argument("--status", action="store_true", help="仅查看当前状态")
    
    args = parser.parse_args()
    
    if args.status:
        show_current_data_status()
    else:
        clear_all_cache(backup=not args.no_backup)
