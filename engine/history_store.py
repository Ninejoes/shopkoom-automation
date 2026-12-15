"""History & anti-duplicate store for ShopKoom Automation."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

DEFAULT_HISTORY_PATH = Path(__file__).resolve().parent.parent / "history" / "posted_items.json"
DEFAULT_REPLIED_PATH = Path(__file__).resolve().parent.parent / "history" / "replied_comments.json"


def extract_product_key(url: str) -> str:
    """Extract canonical product ID (e.g. sp-9326843) so URL slug renames still deduplicate."""
    clean = (url or "").strip().split("?")[0].split("#")[0].rstrip("/").lower()
    if not clean:
        return ""
    m = re.search(r"(?:^|/|-)(sp|sk|lz)-([a-z0-9]+)$", clean)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return clean


def load_posted_titles(history_path: Path | None = None) -> list[str]:
    path = history_path or DEFAULT_HISTORY_PATH
    titles: list[str] = []
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for row in data.get("posted", []):
                if isinstance(row, dict):
                    if row.get("title"):
                        titles.append(str(row["title"]))
                    if row.get("source_title"):
                        titles.append(str(row["source_title"]))
        except Exception:
            pass
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if page_id and token:
        try:
            r = requests.get(
                f"https://graph.facebook.com/v27.0/{page_id}/posts",
                params={"fields": "message", "limit": 15, "access_token": token},
                timeout=10,
            )
            if r.ok:
                for row in r.json().get("data", []):
                    msg = str(row.get("message") or "").splitlines()[0].strip()
                    if msg:
                        titles.append(msg)
        except Exception:
            pass
    return titles


def load_posted_urls(history_path: Path | None = None, days: int = 30) -> list[str]:
    """Load product source URLs posted within the last N days."""
    path = history_path or DEFAULT_HISTORY_PATH
    urls: list[str] = []
    cutoff = datetime.now(ZoneInfo("Asia/Bangkok")).timestamp() - days * 86400
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for row in data.get("posted", []):
                if not isinstance(row, dict):
                    continue
                su = str(row.get("source_url") or "").strip()
                if not su:
                    continue
                pub = str(row.get("published_at") or "").strip()
                if pub:
                    try:
                        if datetime.fromisoformat(pub).timestamp() < cutoff:
                            continue
                    except Exception:
                        pass
                urls.append(su)
        except Exception:
            pass
    return urls


def record_posted_item(
    title: str,
    mode: str,
    fb_url: str,
    history_path: Path | None = None,
    source_url: str = "",
    source_title: str = "",
) -> None:
    path = history_path or DEFAULT_HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"posted": []}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {"posted": []}
    entry: dict[str, str] = {
        "title": title,
        "source_url": source_url,
        "mode": mode,
        "facebook": fb_url,
        "published_at": datetime.now(ZoneInfo("Asia/Bangkok")).isoformat(),
    }
    if source_title:
        entry["source_title"] = source_title
    data.setdefault("posted", []).append(entry)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_replied_comments(replied_path: Path | None = None) -> dict[str, dict[str, str]]:
    path = replied_path or DEFAULT_REPLIED_PATH
    if not path.is_file():
        return {}
    try:
        return dict(json.loads(path.read_text(encoding="utf-8")).get("replied") or {})
    except Exception:
        return {}


def save_replied_comments(replied: dict[str, dict[str, str]], replied_path: Path | None = None) -> None:
    path = replied_path or DEFAULT_REPLIED_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"replied": replied}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
