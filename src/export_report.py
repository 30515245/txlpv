#!/usr/bin/env python3
"""批量导出标注报告工具

生成Excel格式的完整标注报告，包含所有企业的坐标信息
"""

import os
import sys
import json
from datetime import datetime
from typing import Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from .utils import (
        BASE_DIR, DATA_DIR, OUTPUT_DIR, 
        load_coords, load_corrected_coords, load_companies,
        calculate_offset_meters
    )
except ImportError:
    from utils import (
        BASE_DIR, DATA_DIR, OUTPUT_DIR, 
        load_coords, load_corrected_coords, load_companies,
        calculate_offset_meters
    )

def export_annotation_report(output_file: str = None) -> str:
    """导出完整的标注报告"""
    
    if output_file is None:
        output_file = os.path.join(OUTPUT_DIR, f"annotation_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")
    
    coords = load_coords()
    corrected = load_corrected_coords()
    companies = load_companies()
    
    try:
        import pandas as pd
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils.dataframe import dataframe_to_rows
    except ImportError:
        print("❌ 需要安装依赖: pip install pandas openpyxl")
        return None
    
    report_data = []
    
    for idx, company in enumerate(companies, 1):
        original_coord = coords.get(company)
        corrected_data = corrected.get(company, {})
        
        row = {
            "序号": idx,
            "企业名称": company,
            "原始纬度": original_coord[0] if original_coord else None,
            "原始经度": original_coord[1] if original_coord else None,
            "校正后纬度": corrected_data.get("lat"),
            "校正后经度": corrected_data.get("lng"),
            "像素偏移X": corrected_data.get("pixel_offset", {}).get("x"),
            "像素偏移Y": corrected_data.get("pixel_offset", {}).get("y"),
            "校正时间": corrected_data.get("timestamp"),
            "状态": "已校正" if corrected_data.get("lat") else "待标注",
        }
        
        if original_coord and corrected_data.get("lat"):
            distance = calculate_offset_meters(
                tuple(original_coord),
                (corrected_data["lat"], corrected_data["lng"])
            )
            row["偏移距离(米)"] = round(distance, 2)
        else:
            row["偏移距离(米)"] = None
        
        img_path = os.path.join(OUTPUT_DIR, f"{idx:02d}_{company}.jpg")
        row["图片已生成"] = os.path.exists(img_path)
        row["图片路径"] = img_path if os.path.exists(img_path) else ""
        
        report_data.append(row)
    
    df = pd.DataFrame(report_data)
    
    wb = Workbook()
    ws = wb.active
    ws.title = "标注报告"
    
    for r_idx, row in enumerate(dataframe_to_rows(df, index=False, header=True), 1):
        for c_idx, value in enumerate(row, 1):
            cell = ws.cell(row=r_idx, column=c_idx, value=value)
            
            if r_idx == 1:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                if c_idx == 10:  # 状态列
                    if value == "已校正":
                        cell.fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                        cell.font = Font(color="006100")
                    else:
                        cell.fill = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
                        cell.font = Font(color="9C5700")
                
                if c_idx == 11:  # 图片已生成
                    if value == True:
                        cell.value = "✓"
                        cell.fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
                    else:
                        cell.value = "✗"
                        cell.fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
                
                cell.alignment = Alignment(horizontal="center" if c_idx != 2 else "left", vertical="center")
    
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    for row in ws.iter_rows():
        for cell in row:
            cell.border = thin_border
    
    ws.column_dimensions['A'].width = 8
    ws.column_dimensions['B'].width = 25
    for col in ['C', 'D', 'E', 'F']:
        ws.column_dimensions[col].width = 15
    ws.column_dimensions['G'].width = 12
    ws.column_dimensions['H'].width = 12
    ws.column_dimensions['I'].width = 20
    ws.column_dimensions['J'].width = 12
    ws.column_dimensions['K'].width = 12
    ws.column_dimensions['L'].width = 50
    
    summary_sheet = wb.create_sheet(title="统计摘要")
    
    total = len(companies)
    corrected_count = sum(1 for d in report_data if d["状态"] == "已校正")
    generated_count = sum(1 for d in report_data if d["图片已生成"])
    avg_offset = df["偏移距离(米)"].mean() if "偏移距离(米)" in df.columns and not df["偏移距离(米)"].isna().all() else 0
    
    summary_data = [
        ["统计项目", "数值"],
        ["总企业数", total],
        ["已校正数", corrected_count],
        ["待标注数", total - corrected_count],
        ["校正率", f"{corrected_count/total*100:.1f}%" if total > 0 else "0%"],
        ["图片已生成", generated_count],
        ["平均偏移距离", f"{avg_offset:.2f}米" if avg_offset > 0 else "N/A"],
        ["报告生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")],
    ]
    
    for r_idx, row in enumerate(summary_data, 1):
        for c_idx, value in enumerate(row, 1):
            cell = summary_sheet.cell(row=r_idx, column=c_idx, value=value)
            if r_idx == 1:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    
    summary_sheet.column_dimensions['A'].width = 20
    summary_sheet.column_dimensions['B'].width = 25
    
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    wb.save(output_file)
    
    print(f"\n{'='*60}")
    print(f"📊 标注报告已生成!")
    print(f"{'='*60}")
    print(f"   文件位置: {output_file}")
    print(f"   总企业数: {total}")
    print(f"   已校正: {corrected_count} ({corrected_count/total*100:.1f}%)")
    print(f"   图片已生成: {generated_count}")
    print(f"   平均偏移: {avg_offset:.2f}米" if avg_offset > 0 else "")
    print(f"{'='*60}\n")
    
    return output_file

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="批量导出标注报告")
    parser.add_argument("-o", "--output", help="输出文件路径", default=None)
    
    args = parser.parse_args()
    
    export_annotation_report(args.output)
