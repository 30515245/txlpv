#!/usr/bin/env python3
"""
PV1 项目初始化脚本
首次使用时运行此脚本进行环境配置
"""

import os
import sys
import shutil

def main():
    print("=" * 60)
    print("🛰️  PV1 - 光伏屋顶卫星图识别系统")
    print("   项目初始化向导")
    print("=" * 60)
    
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    
    print(f"\n📁 项目根目录: {base_dir}")
    print("\n正在检查目录结构...")
    
    dirs_to_create = [
        "config",
        "data",
        "output/rooftop_images",
        "docs"
    ]
    
    for dir_path in dirs_to_create:
        full_path = os.path.join(base_dir, dir_path)
        if not os.path.exists(full_path):
            os.makedirs(full_path, exist_ok=True)
            print(f"  ✅ 创建目录: {dir_path}/")
        else:
            print(f"  ℹ️  已存在: {dir_path}/")
    
    config_dir = os.path.join(base_dir, "config")
    
    env_example = os.path.join(config_dir, ".env.example")
    env_file = os.path.join(config_dir, ".env")
    
    if not os.path.exists(env_file):
        if os.path.exists(env_example):
            shutil.copy2(env_example, env_file)
            print("\n✅ 已从模板创建 .env 文件")
            print("   ⚠️  请编辑 config/.env 填入你的API密钥！")
        else:
            with open(env_file, 'w', encoding='utf-8') as f:
                f.write("# API Keys\n")
                f.write("AMAP_API_KEY=your_amap_key_here\n")
                f.write("BAIDU_API_KEY=your_baidu_key_here\n")
                f.write("TIANDITU_API_KEY=your_tianditu_key_here\n")
            print("\n✅ 已创建 .env 模板文件")
            print("   ⚠️  请编辑 config/.env 填入你的API密钥！")
    else:
        print("\nℹ️  .env 文件已存在")
    
    companies_file = os.path.join(config_dir, "companies.txt")
    if not os.path.exists(companies_file):
        default_companies = """# 食品类
上海东利油脂食品
上海顶盛食品工业
上海艺杏食品

# 饲料/农业
上海禾丰饲料

# 纺织类
上海嘉丰飞龙纺织
"""
        with open(companies_file, 'w', encoding='utf-8') as f:
            f.write(default_companies)
        print("✅ 已创建默认企业列表: config/companies.txt")
    else:
        print("ℹ️  企业列表已存在: config/companies.txt")
    
    req_file = os.path.join(base_dir, "requirements.txt")
    if os.path.exists(req_file):
        print("\n📦 正在检查Python依赖...")
        try:
            import subprocess
            result = subprocess.run(
                [sys.executable, "-m", "pip", "list"],
                capture_output=True,
                text=True,
                check=True
            )
            
            required_packages = ["requests", "Pillow", "pandas", "numpy"]
            missing = []
            
            for pkg in required_packages:
                if pkg.lower() not in result.stdout.lower():
                    missing.append(pkg)
            
            if missing:
                print(f"  ⚠️  缺少依赖: {', '.join(missing)}")
                print("  💡 运行以下命令安装:")
                print(f"     pip install -r requirements.txt")
            else:
                print("  ✅ 所有依赖已安装")
                
        except Exception as e:
            print(f"  ⚠️  无法检查依赖: {e}")
            print("  💡 请手动运行: pip install -r requirements.txt")
    else:
        print("\n⚠️  未找到 requirements.txt")
    
    print("\n" + "=" * 60)
    print("✅ 初始化完成！")
    print("=" * 60)
    print("\n下一步操作:")
    print("  1. 编辑 config/.env 填入API密钥")
    print("  2. 编辑 config/companies.txt 配置企业列表")
    print("  3. 运行程序:")
    print("     cd src && python pv.py          # 批量下载")
    print("     cd src && python annotator.py   # 标注工具")
    print("\n详细文档请查看 README.md")
    print("=" * 60)

if __name__ == "__main__":
    main()
