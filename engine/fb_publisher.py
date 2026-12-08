"""Facebook Page publisher + first-comment link poster for ShopKoom."""
from __future__ import annotations

import logging
import os
from pathlib import Path

import requests

from engine.content_writer import ShopKoomPost, clean_cut

logger = logging.getLogger(__name__)
GRAPH_VERSION = "v27.0"


def post_first_comment(post_url_or_id: str, token: str, shopkoom_url: str = "") -> str:
    url_link = (shopkoom_url or os.environ.get("SHOPKOOM_URL", "https://shopkoom.online")).strip()
    raw = post_url_or_id.strip().rstrip("/")
    pid = raw.split("/")[-1].split("?")[0].strip()
    if not (pid and token) or pid in ("published", "render_only", "skipped"):
        return "skipped"
    try:
        r = requests.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{pid}/comments",
            data={"message": f"🔗 เช็กสเปกและเทียบราคาสินค้าได้ที่นี่เลยครับ: {url_link}", "access_token": token},
            timeout=20,
        )
        if r.ok:
            return str(r.json().get("id") or "commented")
    except Exception as exc:
        logger.warning("First comment failed: %s", exc)
    return "error"


def publish_fb_photo_post(image_path: Path, post: ShopKoomPost) -> str:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if not (page_id and token):
        return "skipped"
    with image_path.open("rb") as fh:
        r = requests.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/photos",
            data={"caption": post.caption, "published": "true", "access_token": token},
            files={"source": (image_path.name, fh, "image/png")},
            timeout=60,
        )
    if not r.ok:
        raise RuntimeError(f"FB Photo Post failed ({r.status_code}): {r.text[:300]}")
    pid = r.json().get("post_id") or r.json().get("id") or ""
    fb_url = f"https://www.facebook.com/{pid}" if pid else "published"
    if fb_url.startswith("http"):
        post_first_comment(fb_url, token, post.source_url)
    return fb_url


def publish_fb_reel(video_path: Path, post: ShopKoomPost) -> str:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if not (page_id and token):
        return "skipped"
    start_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/video_reels"
    sr = requests.post(start_url, data={"upload_phase": "START", "access_token": token}, timeout=30)
    if not sr.ok:
        raise RuntimeError(f"FB Reel START failed ({sr.status_code}): {sr.text[:300]}")
    sd = sr.json()
    vid, up_url = sd.get("video_id"), sd.get("upload_url")
    vbytes = video_path.read_bytes()
    ur = requests.post(
        up_url,
        headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(vbytes)), "Content-Type": "application/octet-stream"},
        data=vbytes,
        timeout=300,
    )
    if not ur.ok:
        raise RuntimeError(f"FB Reel upload failed ({ur.status_code}): {ur.text[:300]}")
    fin = {"upload_phase": "FINISH", "video_id": vid, "video_state": "PUBLISHED", "title": clean_cut(post.title, 60), "description": post.caption, "access_token": token}
    fr = requests.post(start_url, data=fin, timeout=30)
    if not fr.ok and "1363143" in fr.text:
        fin.pop("title", None)
        fr = requests.post(start_url, data=fin, timeout=30)
    if not fr.ok:
        raise RuntimeError(f"FB Reel FINISH failed ({fr.status_code}): {fr.text[:300]}")
    pid = fr.json().get("post_id") or fr.json().get("video_id") or vid
    fb_url = f"https://www.facebook.com/{pid}"
    post_first_comment(fb_url, token, post.source_url)
    return fb_url
