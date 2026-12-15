"""Master pipeline for ShopKoom Facebook Automation."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from engine.comment_responder import process_pending_comments
from engine.content_writer import select_next_shopkoom_post
from engine.fb_publisher import publish_fb_photo_post, publish_fb_reel
from engine.history_store import load_posted_titles, load_posted_urls, record_posted_item
from engine.yt_publisher import publish_youtube_short_safe


def _renderers():
    from engine.media_renderer import render_shopkoom_photo_card, render_shopkoom_reel
    return render_shopkoom_photo_card, render_shopkoom_reel


def run_publish_pipeline(*, mode: str = "photo-post", topic_prompt: str | None = None, output_path: Path | None = None, publish: bool = False, history_path: Path | None = None) -> dict[str, str]:
    repo_root = Path(__file__).resolve().parent.parent
    fonts_dir = repo_root / "assets" / "fonts"
    posted_titles = load_posted_titles(history_path)
    posted_urls = load_posted_urls(history_path)
    post = select_next_shopkoom_post(topic_prompt=topic_prompt, posted_titles=posted_titles, posted_urls=posted_urls, api_key=os.environ.get("GEMINI_API_KEY", "").strip())

    with tempfile.TemporaryDirectory(prefix="shopkoom-") as tmp_str:
        work_dir = Path(tmp_str)
        duration = "0.0s"
        if mode == "reel":
            out = output_path or (repo_root / "outputs" / "shopkoom-reel.mp4")
            tmp_mp4 = work_dir / "reel.mp4"
            _, dur = _renderers()[1](post=post, fonts_dir=fonts_dir, work_dir=work_dir, output_path=tmp_mp4)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tmp_mp4, out)
            duration = f"{dur:.1f}s"
            yt = publish_youtube_short_safe(out, post) if publish else "render_only"
            fb = publish_fb_reel(out, post) if publish else "render_only"
        else:
            out = output_path or (repo_root / "outputs" / "shopkoom-photo.png")
            _renderers()[0](post=post, fonts_dir=fonts_dir, output_path=out)
            fb = publish_fb_photo_post(out, post) if publish else "render_only"
            yt = "skip_photo_post"

        if publish and str(fb).startswith("http"):
            record_posted_item(post.title, mode, fb, history_path=history_path, source_url=post.source_url, source_title=post.source_title)

        return {"title": post.title, "mode": mode, "output_path": str(out), "size": str(out.stat().st_size), "duration": duration, "facebook": fb, "youtube": yt}


def run_comment_responder_pipeline(*, replied_path: Path | None = None, dry_run: bool = False) -> dict[str, object]:
    return process_pending_comments(replied_path=replied_path, dry_run=dry_run)
