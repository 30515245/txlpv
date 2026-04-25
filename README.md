# PV1 - 光伏屋顶卫星图识别系统

[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

从高德/百度/天地图获取企业屋顶卫星图，支持智能坐标校正和交互式标注。

## 功能特性

- **多地图源支持** - 高德地图（默认）、百度地图、天地图，自动故障切换
- **智能POI搜索** - 自动搜索企业坐标，支持关键词模糊匹配
- **交互式标注** - GUI工具可视化标注，像素级精度
- **坐标校正** - 自动偏移修正，误差 < 1米
- **批量处理** - 多线程并发下载，断点续传
- **质量检测** - 图片清晰度评分，云层遮挡检测

## 快速开始

### 安装

```bash
git clone https://github.com/yourusername/pv1.git
cd pv1
pip install -r requirements.txt
```

### 配置

1. 复制配置模板：
```bash
cp config/.env.example config/.env
```

2. 编辑 `config/.env` 填入API密钥：
```ini
AMAP_API_KEY=your_amap_key
BAIDU_API_KEY=your_baidu_key
TIANDITU_API_KEY=your_tianditu_key
```

获取API密钥：
- [高德地图](https://lbs.amap.com/) - 免费额度：5000次/日
- [百度地图](https://lbsyun.baidu.com/) - 免费额度：10000次/日
- [天地图](https://console.tianditu.gov.cn/) - 完全免费

3. 编辑 `config/companies.txt` 添加企业名称：
```
安波福电气系统有限公司
迅达（中国）电梯有限公司
上海味好美食品有限公司
```

### 运行

**交互式标注工具（推荐）：**
```bash
python src/annotator.py
```

**批量下载：**
```bash
python src/pv.py --zoom 18 --grid 3
```

## 使用指南

### 标注工具操作

1. 启动后自动搜索缺失坐标并下载卫星图
2. 在图片上点击建筑屋顶中心位置
3. 调整蒙版半径和透明度预览效果
4. 按 `Ctrl+S` 保存并跳转下一个

### 命令行参数

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--zoom` | 地图缩放级别 (15-19) | 18 |
| `--grid` | 瓦片网格大小 (3-7) | 3 |
| `--output` | 输出目录 | output/rooftop_images |
| `--ai` | 启用AI光伏识别 | 关闭 |
| `--verbose` | 显示详细日志 | 关闭 |

## 项目结构

```
PV1/
├── config/                 # 配置文件
│   ├── .env               # API密钥（需创建）
│   ├── .env.example       # 配置模板
│   └── companies.txt      # 企业列表
├── src/                    # 源代码
│   ├── pv.py              # 批量下载程序
│   ├── annotator.py       # 交互式标注工具
│   ├── coord_corrector.py # 坐标校正模块
│   └── utils.py           # 工具函数
├── data/                   # 运行时数据（自动生成）
├── output/                 # 输出结果
├── requirements.txt        # Python依赖
└── README.md
```

## 输出文件

| 文件 | 说明 |
|------|------|
| `output/rooftop_images/*.jpg` | 卫星图片（含标注） |
| `data/coords.json` | POI搜索坐标缓存 |
| `data/corrected_coords.json` | 手工校正坐标 |

## 技术参数

| 参数 | 值 |
|------|-----|
| 缩放级别 | 18（约0.3米/像素） |
| 图片尺寸 | 768×768 px |
| 坐标精度 | < 1米 |
| 单张下载时间 | 1-3秒 |

## 常见问题

**Q: 部分企业找不到坐标？**
A: 程序会自动简化关键词重试。如仍失败，可在标注工具中手动输入坐标。

**Q: API调用超限？**
A: 高德API限制每秒约5次请求，程序已内置延迟。如仍超限，可更换API密钥。

**Q: 坐标偏移？**
A: 使用标注工具点击正确位置即可校正，精度可达像素级。

## 许可证

[MIT License](LICENSE)

## 更新日志

查看 [CHANGELOG.md](CHANGELOG.md) 了解版本历史。
