import os
import requests
from dotenv import load_dotenv

# 加载API密钥
env_path = os.path.join('config', '.env')
load_dotenv(dotenv_path=env_path)
amap_key = os.environ.get('AMAP_API_KEY', '')

company = '上海嘉定互感器厂有限公司'

print('搜索企业:', company)
print('API Key:', amap_key[:10] + '...' if amap_key else '未设置')
print()

if amap_key and 'your_' not in amap_key:
    url = 'https://restapi.amap.com/v3/place/text'
    params = {
        'key': amap_key,
        'keywords': company,
        'city': '上海',
        'citylimit': 'true',
        'offset': 5,
        'page': 1
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()

        if data.get('status') == '1' and data.get('pois'):
            print('找到', len(data['pois']), '个结果:')
            for i, poi in enumerate(data['pois'], 1):
                name = poi.get('name', '')
                address = poi.get('address', '')
                location = poi.get('location', '')
                print(f"  {i}. {name}")
                print(f"     地址: {address}")
                print(f"     坐标: {location}")
                print()
        else:
            print('未找到结果:', data.get('info', '未知错误'))
    except Exception as e:
        print('请求失败:', e)
else:
    print('API密钥未配置，跳过搜索')
