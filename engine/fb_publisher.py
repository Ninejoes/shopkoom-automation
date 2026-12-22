"""Facebook Page publisher + first-comment link poster for ShopKoom."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

from engine.content_writer import ShopKoomPost, clean_cut

logger = logging.getLogger(__name__)
GRAPH_VERSION = "v27.0"


def _resolve_latest_post_id(page_id: str, token: str) -> str:
    if not (page_id and token):
        return ""
    try:
        pr = requests.get(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/posts",
            params={"fields": "id", "limit": 1, "access_token": token},
            timeout=15,
        )
        if pr.ok:
            return str((pr.json().get("data") or [{}])[0].get("id") or "").strip()
    except Exception:
        pass
    return ""


def post_first_comment(post_url_or_id: str, token: str, shopkoom_url: str = "", page_id: str = "") -> str:
    url_link = (shopkoom_url or os.environ.get("SHOPKOOM_URL", "https://shopkoom.online")).strip()
    raw = post_url_or_id.strip().rstrip("/")
    pid = raw.split("/")[-1].split("?")[0].strip()
    if not (pid and token) or pid in ("published", "render_only", "skipped"):
        return "skipped"
    # Graph API v27.0 rejects bare video/status IDs (#12); always prefer {page_id}_{post_id}.
    if "_" in pid:
        target_id = pid
    elif page_id:
        target_id = f"{page_id}_{pid}"
    else:
        target_id = pid
    msg = f"🔗 เช็กสเปกและเทียบราคาสินค้าได้ที่นี่เลยครับ: {url_link}"
    tried_fallback = False
    for attempt in range(4):
        if attempt > 0:
            time.sleep(10 * attempt)
        try:
            r = requests.post(
                f"https://graph.facebook.com/{GRAPH_VERSION}/{target_id}/comments",
                data={"message": msg, "access_token": token},
                timeout=20,
            )
            if r.ok:
                return str(r.json().get("id") or "commented")
            logger.warning("First comment HTTP %s on %s (try %d): %s", r.status_code, target_id, attempt + 1, r.text[:200])
            if r.status_code == 400 and page_id and not tried_fallback and attempt >= 1:
                latest_id = _resolve_latest_post_id(page_id, token)
                if latest_id and latest_id != target_id:
                    target_id = latest_id
                    tried_fallback = True
        except Exception as exc:
            logger.warning("First comment failed on %s: %s", target_id, exc)
    return "error"


def publish_fb_photo_post(image_path: Path, post: ShopKoomPost) -> str:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if not (page_id and token):
        return "skipped"
    r = None
    for attempt in range(1, 4):
        with image_path.open("rb") as fh:
            r = requests.post(
                f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/photos",
                data={"caption": post.caption, "published": "true", "access_token": token},
                files={"source": (image_path.name, fh, "image/png")},
                timeout=60,
            )
        if r.ok or r.status_code < 500 or attempt >= 3:
            break
        logger.warning("FB Photo Post HTTP %s; retrying in %ds...", r.status_code, 10 * attempt)
        time.sleep(10 * attempt)
    if not r.ok:
        raise RuntimeError(f"FB Photo Post failed ({r.status_code}): {r.text[:300]}")
    pid = r.json().get("post_id") or r.json().get("id") or ""
    fb_url = f"https://www.facebook.com/{pid}" if pid else "published"
    if fb_url.startswith("http"):
        post_first_comment(fb_url, token, post.source_url, page_id=page_id)
    return fb_url


def publish_fb_reel(video_path: Path, post: ShopKoomPost) -> str:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    if not (page_id and token):
        return "skipped"
    start_url = f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/video_reels"
    vbytes = video_path.read_bytes()
    raw_pid = vid = None
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            sr = requests.post(start_url, data={"upload_phase": "START", "access_token": token}, timeout=30)
            if not sr.ok:
                raise RuntimeError(f"FB Reel START failed ({sr.status_code}): {sr.text[:300]}")
            sd = sr.json()
            vid, up_url = sd.get("video_id"), sd.get("upload_url")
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
            raw_pid = fr.json().get("post_id") or fr.json().get("video_id")
            last_err = None
            break
        except Exception as exc:
            last_err = exc
            if "190" in str(exc) or attempt >= 3:
                break
            wait_s = 12 * attempt
            logger.warning("FB Reel attempt %d/3 failed (%s); retrying in %ds...", attempt, exc, wait_s)
            time.sleep(wait_s)

    if last_err is not None:
        logger.warning("FB Reel failed after 3 attempts (%s); falling back to /{page_id}/videos...", last_err)
        vr = None
        for host in ("graph-video.facebook.com", "graph.facebook.com"):
            with video_path.open("rb") as fh:
                vr = requests.post(
                    f"https://{host}/{GRAPH_VERSION}/{page_id}/videos",
                    data={"description": post.caption, "title": clean_cut(post.title, 60), "published": "true", "access_token": token},
                    files={"source": (video_path.name, fh, "video/mp4")},
                    timeout=300,
                )
            if vr.ok:
                break
            logger.warning("Fallback /{page_id}/videos on %s failed (%s): %s", host, vr.status_code, vr.text[:250])
        if not (vr and vr.ok):
            raise RuntimeError(f"{last_err} | fallback={vr.status_code if vr else 'none'}: {vr.text[:200] if vr else ''}")
        raw_pid = vr.json().get("id")
        vid = raw_pid
    pid = f"{page_id}_{raw_pid}" if raw_pid and "_" not in str(raw_pid) else (raw_pid or vid)
    fb_url = f"https://www.facebook.com/{page_id}_{raw_pid}" if raw_pid and "_" not in str(raw_pid) else f"https://www.facebook.com/{pid}"
    # Give Facebook ~18s to finish publishing the Reel object before posting the first comment
    time.sleep(18)
    post_first_comment(fb_url, token, post.source_url, page_id=page_id)
    return fb_url
