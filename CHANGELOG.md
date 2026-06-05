# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [2.1.0] - 2026-06-05

### Changed
- 质量检测公式重写：引入 `QUALITY_BLUR_REF / QUALITY_VARIANCE_REF / QUALITY_LAPLACIAN_REF` 常量，三维度按 0.3/0.4/0.3 加权归一化到 0-100，阈值调整为 75/55/35/20
- 汇总结报图标按质量等级渲染（不再误用 success 状态）
- HTTP 会话复用：使用 `requests.Session()` 减少瓦片下载握手开销
- 标注函数升级为增强版：比例尺、指北箭头、彩色质量徽章、四角信息面板
- 字体加载添加 LRU 缓存（`@lru_cache(maxsize=16)`）
- `meters_per_pixel` 抽出为公共函数，常量 `M_PER_PX_AT_EQUATOR` 集中管理
- 所有 bare except 替换为具体异常类型 `(OSError, ValueError, AttributeError, TypeError)`
- 单元测试从根目录迁移到 `tests/` 目录，新增 `conftest.py`

### Fixed
- 修复质量检测公式 bug（旧公式分母过小导致所有图片被误判为 invalid）
- 修复并发写入导致 `progress.json / quality_log.json` 损坏的竞态条件
  - 新增 `_file_lock` + `_atomic_write_json`：写临时文件 + `os.replace` 原子替换
  - 新增 `_safe_read_json`：损坏文件自动备份并返回默认值
  - 备份文件名加纳秒时间戳（`time.time_ns()`）避免同秒覆盖
- 修复 `process_single_company` 未传原始坐标给标注函数的问题（中点纬度计算更准）
- 修复 `needs_correction=True` 但 `best_region=None` 时的边界条件
- 修复 `np.bool_` 在 numpy>=1.24 中已移除的兼容性问题，改用 Python 内置 `bool`
- 修复 `add_label_with_position` 与状态面板高度计算中硬编码字体对象导致 TypeError
- 修复 `offset_pixels=None` 时解包错误
- 修复 `generate_summary_report` 在 `quality=None` 时崩溃
- 修复 POI 搜索响应 JSON 解析失败时缺乏调试信息
- 修复图片标注中 Emoji（🏫📍🗺️🕐✋🔧🎯📐✓）在微软雅黑下渲染为豆腐框的乱码问题
  - 全部替换为 微软雅黑 / SimHei 字体支持的 Unicode 符号（●→◆▷※◎▦√）
- 重构 `_draw_info_panel` / 右下状态面板渲染：图标与文本分别用不同字号（图标 20pt/15pt，文本 22pt/15pt/13pt），
  且图标颜色相对行色提亮 60 个单位，避免在 13pt 字号下退化为噪点
- 恢复 `highlight_detected_regions` 蒙版效果（误删回归）

### Added
- `should_regenerate_image(quality, force_regenerate)`：低质量自动重生成判定
- `log_quality_result`：质量日志追加（带文件锁 + 原子写入，兼容旧 dict 格式自动迁移）
- `meters_per_pixel(lat, zoom)`：Web Mercator 米/像素公共计算
- 增强标注辅助函数：`_draw_north_arrow` / `_draw_scale_bar` / `_draw_quality_badge`
- `data/.gitkeep`：保留运行时数据目录结构

### Removed
- 旧的 `add_label_with_position` 死代码
- 未使用的 `ProcessPoolExecutor` 导入
- 一次性调试脚本：`check_files.py` / `check_poi.py` / `cleanup_corrupted.py`
- 临时冒烟脚本：`test_e2e.py` / `test_summary.py`
- 旧版 `data/corrupted/` 备份（秒级时间戳格式，已被纳秒格式替代）
- 运行时产物：`output/` 目录、quality_log_summary 报告

## [2.0.0] - 2026-04-16

### Added
- Auto POI search on startup - no need to run separate scripts
- Smart keyword simplification for better POI matching
- API rate limiting protection (150ms delay between requests)
- Debug logging for POI search results

### Changed
- Combined pv.py and annotator.py into single workflow
- Improved keyword matching: removes company suffixes (有限公司, 股份, etc.)
- Optimized README for better readability

### Fixed
- API rate limit exceeded error (CUQPS_HAS_EXCEEDED_THE_LIMIT)
- Missing coordinates for companies with complex names
- Path issues when loading .env file

## [1.0.0] - 2026-04-15

### Added
- Initial release
- Multi-map source support (Amap, Baidu, Tianditu)
- POI automatic coordinate search
- Smart coordinate correction algorithm
- Interactive annotation tool (GUI)
- Batch processing with concurrent downloads
- Excel report export
- Auto failover between map sources
- Resume from breakpoint
- Image quality detection

### Features
- Enterprise coordinate cache management
- Corrected coordinates persistence
- Concurrent tile downloads
- Auto retry mechanism
- Progress save and restore
