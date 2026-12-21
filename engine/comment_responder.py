"""Anti-spam Facebook Comment Auto-Responder for ShopKoom."""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from engine.history_store import load_replied_comments, save_replied_comments

logger = logging.getLogger(__name__)
GRAPH_VERSION = "v27.0"
GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
_SPAM = ("http://", "https://", "www.", "แอดไลน์", "ไอดีไลน์", "line.me", "เว็บตรง", "สล็อต", "บาคาร่า", "คาสิโน", "กู้เงินด่วน")


def is_spam_or_noise(text: str) -> bool:
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) < 2:
        return True
    low = cleaned.lower()
    if any(p in low for p in _SPAM):
        return True
    return not re.search(r"[\u0E00-\u0E7FA-Za-z0-9]{2,}", cleaned)


def generate_reply(post_excerpt: str, comment_text: str, name: str, api_key: str) -> str:
    if api_key:
        prompt = (
            "คุณคือแอดมินเพจ 'ShopKoom - เลือกให้ดี ช้อปให้คุ้ม' ตอบคอมเมนต์ลูกเพจสั้นๆ 1-2 ประโยค (ภาษาไทย ใช้ 'ครับ') "
            "ช่วยแนะนำสเปกและความคุ้มค่าอย่างเป็นกันเอง ห้ามใส่ลิงก์ URL ห้ามขายของ\n\n"
            f"โพสต์: {post_excerpt[:300]}\nชื่อ: {name}\nคอมเมนต์: {comment_text[:250]}"
        )
        for model in GEMINI_MODELS:
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.6, "maxOutputTokens": 450}},
                    timeout=20,
                )
                if r.ok:
                    cand = (r.json().get("candidates") or [{}])[0]
                    if str(cand.get("finishReason") or "") == "MAX_TOKENS":
                        logger.warning("ShopKoom reply (%s) hit MAX_TOKENS; skipping truncated output.", model)
                        continue
                    raw_rep = str(((cand.get("content") or {}).get("parts") or [{}])[0].get("text") or "")
                    rep = " ".join(re.sub(r"https?://\S+", "", raw_rep).split()).strip().strip("\"'")
                    if 6 <= len(rep) <= 320:
                        return rep
            except Exception:
                pass
    return f"ขอบคุณครับคุณ{name}! สามารถกดเช็กสเปกและเทียบราคาล่าสุดได้ที่ลิงก์ในคอมเมนต์แรก หรือพิมพ์รุ่นที่ใช้อยู่ให้ช่วยดูได้เลยนะครับ"


def process_pending_comments(*, replied_path: Path | None = None, dry_run: bool = False) -> dict[str, Any]:
    page_id = os.environ.get("FB_PAGE_ID", "").strip()
    token = os.environ.get("FB_PAGE_TOKEN", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not (page_id and token):
        return {"status": "skipped", "replied_count": 0}
    replied_map = load_replied_comments(replied_path)
    r = requests.get(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/posts",
        params={"fields": "id,message,comments.limit(20){id,from,message,comments.limit(5){id,from}}", "limit": 10, "access_token": token},
        timeout=15,
    )
    if not r.ok:
        raise RuntimeError(f"FB comments fetch failed ({r.status_code}): {r.text[:250]}")
    replied_count, skipped_spam = 0, 0
    for post in r.json().get("data", []):
        post_msg = str(post.get("message") or "")
        for c in (post.get("comments") or {}).get("data") or []:
            if replied_count >= 5:
                break
            cid = str(c.get("id") or "")
            if not cid or cid in replied_map:
                continue
            c_from = c.get("from") or {}
            if str(c_from.get("id") or "") == page_id:
                continue
            if any(str((sc.get("from") or {}).get("id") or "") == page_id for sc in ((c.get("comments") or {}).get("data") or [])):
                continue
            msg = str(c.get("message") or "")
            if is_spam_or_noise(msg):
                skipped_spam += 1
                continue
            rep = generate_reply(post_msg, msg, str(c_from.get("name") or "คุณลูกค้า"), gemini_key)
            if not dry_run:
                pr = requests.post(f"https://graph.facebook.com/{GRAPH_VERSION}/{cid}/comments", data={"message": rep, "access_token": token}, timeout=15)
                if not pr.ok:
                    continue
                replied_map[cid] = {"reply": rep, "at": datetime.now(ZoneInfo("Asia/Bangkok")).isoformat()}
                time.sleep(1.0)
            replied_count += 1
    if replied_count and not dry_run:
        save_replied_comments(replied_map, replied_path)
    return {"status": "ok", "replied_count": replied_count, "skipped_spam": skipped_spam}
