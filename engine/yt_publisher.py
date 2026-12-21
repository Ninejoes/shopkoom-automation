"""YouTube Shorts publisher via YouTube Data API v3 for ShopKoom."""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from engine.content_writer import ShopKoomPost, clean_cut

logger = logging.getLogger(__name__)
YOUTUBE_PAUSE_UNTIL_UTC = datetime.fromisoformat("2026-12-24T03:08:00+00:00")  # 2026-12-24 10:08 ICT
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"


def publish_youtube_short(video_path: Path, post: ShopKoomPost) -> str:
    if os.environ.get("YT_DISABLE_PAUSE") != "1" and datetime.now(timezone.utc) < YOUTUBE_PAUSE_UNTIL_UTC:
        logger.info("YouTube upload paused until %s (72h cooldown; Facebook unaffected)", YOUTUBE_PAUSE_UNTIL_UTC.isoformat())
        return "paused_72h"
    cid = os.environ.get("YT_CLIENT_ID", "").strip()
    csec = os.environ.get("YT_CLIENT_SECRET", "").strip()
    rt = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    if not (cid and csec and rt):
        return "skipped"

    tr = requests.post(GOOGLE_TOKEN_URL, data={"client_id": cid, "client_secret": csec, "refresh_token": rt, "grant_type": "refresh_token"}, timeout=30)
    if not tr.ok:
        raise RuntimeError(f"YT token refresh failed ({tr.status_code}): {tr.text[:250]}")
    access_token = str(tr.json().get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError("YT token missing access_token")

    title = clean_cut(post.title.replace("<", "‹").replace(">", "›"), 95)
    shop_url = (post.source_url if str(post.source_url).startswith("http") else "") or os.environ.get("SHOPKOOM_URL", "https://shopkoom.online").strip()
    desc = f"{post.summary}\n\n🔗 เช็กสเปกและเทียบราคา: {shop_url}\n\n{' '.join(post.hashtags[:5])} #Shorts".strip()
    meta: dict[str, Any] = {
        "snippet": {
            "title": title,
            "description": desc[:4800],
            "tags": [t.lstrip("#") for t in post.hashtags[:5]] + ["Shorts", "ShopKoom"],
            "categoryId": "28",
            "defaultLanguage": "th",
            "defaultAudioLanguage": "th",
        },
        "status": {"privacyStatus": os.environ.get("YT_PRIVACY_STATUS", "public"), "selfDeclaredMadeForKids": False},
    }

    size = video_path.stat().st_size
    init = requests.post(
        YOUTUBE_UPLOAD_URL,
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
        json=meta,
        timeout=30,
    )
    if init.status_code not in (200, 201):
        raise RuntimeError(f"YT init failed ({init.status_code}): {init.text[:300]}")
    up_uri = init.headers.get("Location") or init.headers.get("location")
    if not up_uri:
        raise RuntimeError("YT init missing Location")

    chunk_size = 4 * 1024 * 1024
    offset = 0
    with video_path.open("rb") as fh:
        while offset < size:
            fh.seek(offset)
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            end = offset + len(chunk) - 1
            ur = requests.put(up_uri, headers={"Content-Length": str(len(chunk)), "Content-Range": f"bytes {offset}-{end}/{size}", "Content-Type": "video/mp4"}, data=chunk, timeout=120)
            if ur.status_code in (200, 201):
                vid = str(ur.json().get("id") or "").strip()
                return f"https://www.youtube.com/shorts/{vid}" if vid else "uploaded"
            if ur.status_code == 308:
                m = re.search(r"bytes=0-(\d+)", ur.headers.get("Range", ""))
                offset = int(m.group(1)) + 1 if m else end + 1
                continue
            raise RuntimeError(f"YT upload failed ({ur.status_code}): {ur.text[:300]}")
    raise RuntimeError("YT upload ended without confirmation")


def publish_youtube_short_safe(video_path: Path, post: ShopKoomPost) -> str:
    try:
        return publish_youtube_short(video_path, post)
    except Exception as exc:
        logger.error("YouTube upload failed (Facebook unaffected): %s", exc)
        return f"error: {exc}"
