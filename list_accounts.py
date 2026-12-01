"""Prints your connected Blotato accounts and their IDs (paste them into config.yaml)."""
import json
import os

import requests

r = requests.get("https://backend.blotato.com/v2/users/me/accounts",
                 headers={"blotato-api-key": os.environ["BLOTATO_API_KEY"]}, timeout=30)
r.raise_for_status()
data = r.json()
items = data.get("items", data) if isinstance(data, dict) else data
print("\nYour Blotato accounts:\n")
for a in items if isinstance(items, list) else []:
    print(f"  platform={a.get('platform'):<10}  id={a.get('id')}  name={a.get('fullname') or a.get('name') or a.get('username')}")
print("\nRaw response:\n" + json.dumps(data, indent=2))
