import os, requests
from dotenv import load_dotenv
load_dotenv()
H = {"Authorization": f"Bearer {os.getenv('NOTION_TOKEN')}", "Notion-Version": "2022-06-28"}
r = requests.post("https://api.notion.com/v1/search", headers=H, timeout=20,
                  json={"query": "November", "filter": {"property": "object", "value": "page"}})
for p in r.json().get("results", []):
    title = "".join(t["plain_text"] for pr in p["properties"].values() if pr["type"] == "title" for t in pr["title"])
    kids = requests.get(f"https://api.notion.com/v1/blocks/{p['id']}/children", headers=H,
                        params={"page_size": 100}, timeout=20).json()
    types = [b["type"] + ("+children" if b.get("has_children") else "") for b in kids.get("results", [])]
    print(p["id"], repr(title), "ARCHIVED" if p.get("archived") else "", types[:15])