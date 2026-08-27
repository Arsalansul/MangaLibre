import json
import urllib.parse
import urllib.request

base_url = "http://127.0.0.1:8000/api/catalog/"

for page in [1, 2, 3, 4, 5]:
    params = {
        "page": page,
        "limit": 24,
        "sort": "rating",
    }
    url = base_url + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as response:
        data = json.load(response)
    print(
        f"PAGE {page}: total={data['total']} count={len(data['items'])} "
        f"ids={[item['id'] for item in data['items'][:3]]}"
    )
