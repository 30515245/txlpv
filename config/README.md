# 配置说明

本目录包含项目的配置文件。

## 文件列表

### companies.txt
企业名称列表，每行一个企业名，支持注释（以 # 开头）。

示例：
```
# 食品类
上海东利油脂食品
上海顶盛食品工业

# 饲料/农业
上海禾丰饲料
```

### .env.example
环境变量模板文件（包含API密钥）。

**使用方法：**
1. 复制 `.env.example` 为 `.env`
2. 填入你的API密钥

```bash
cp .env.example .env
```

## 环境变量

| 变量名 | 说明 | 获取方式 |
|--------|------|----------|
| AMAP_API_KEY | 高德地图API密钥 | https://lbs.amap.com/ |
| BAIDU_API_KEY | 百度地图API密钥 | https://lbsyun.baidu.com/ |
| TIANDITU_API_KEY | 天地图API密钥 | https://console.tianditu.gov.cn/ |

## 注意事项

- ⚠️ **不要将包含真实API密钥的 `.env` 文件提交到版本控制系统**
- ✅ 只提交 `.env.example` 作为模板
- 🔒 敏感信息已添加到 `.gitignore`
