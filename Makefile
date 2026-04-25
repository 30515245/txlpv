# PV1 - 光伏屋顶卫星图识别系统
# Makefile 快捷命令

.PHONY: help install init test lint format clean run annotate export

help:
	@echo "PV1 - 光伏屋顶卫星图识别系统"
	@echo ""
	@echo "可用命令:"
	@echo "  make install    - 安装项目依赖"
	@echo "  make init       - 初始化项目配置"
	@echo "  make run        - 运行主程序下载图片"
	@echo "  make annotate   - 启动交互式标注工具"
	@echo "  make export     - 导出标注报告"
	@echo "  make clear      - 清理缓存数据"
	@echo "  make test       - 运行测试"
	@echo "  make lint       - 代码检查"
	@echo "  make format     - 代码格式化"
	@echo "  make clean      - 清理临时文件"

install:
	pip install -r requirements.txt

init:
	python src/init_project.py

run:
	python src/pv.py --zoom 18 --grid 3

annotate:
	python src/annotator.py

export:
	python src/export_report.py

clear:
	python src/clear_data.py

test:
	pytest tests/ -v

lint:
	flake8 src/ --max-line-length=100
	mypy src/

format:
	black src/ --line-length=100

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	find . -type f -name "*.pyo" -delete
	find . -type f -name "*.pyd" -delete
	find . -type d -name "*.egg-info" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
