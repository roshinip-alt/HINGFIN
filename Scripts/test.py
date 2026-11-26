import requests
import json

symbol = "ADANIENT"

url = "https://www.moneycontrol.com/mccode/common/autosuggestion_solr.php"

params = {
    "classic": "true",
    "query": symbol,
    "type": "1",
    "format": "json"
}

headers = {
    "User-Agent": "Mozilla/5.0"
}

response = requests.get(
    url,
    params=params,
    headers=headers,
    timeout=20
)

print("Status:", response.status_code)
print()
print(response.text)