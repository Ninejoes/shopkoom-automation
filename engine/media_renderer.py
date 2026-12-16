"""ShopKoom Photo Card (1080x1350) and Shake-Free 30fps Reel (1080x1920) renderer."""
from __future__ import annotations

import asyncio
from io import BytesIO
import math
import re
import subprocess
import wave
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_tts
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from engine.content_writer import ShopKoomPost

VOICE_NAME = "th-TH-NiwatNeural"
MASCOT_POSES = (
    "01-welcome.png",
    "03-product-inspection.png",
    "04-writing-review.png",
    "05-recommendation.png",
)


def _paste_contain(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    mw, mh = max(1, x1 - x0), max(1, y1 - y0)
    im = img.convert("RGBA")
    im.thumbnail((mw, mh), Image.Resampling.LANCZOS)
    px = x0 + (mw - im.width) // 2
    py = y0 + (mh - im.height) // 2
    canvas.alpha_composite(im, (px, py))


def _load_mascot_pose(idx: int) -> Image.Image | None:
    mascot_dir = Path(__file__).resolve().parent.parent / "assets" / "mascot"
    pose_name = MASCOT_POSES[idx % len(MASCOT_POSES)]
    p = mascot_dir / pose_name
    if p.exists():
        return Image.open(p).convert("RGBA")
    return None


def _fetch_product_image(url: str, work_dir: Path | None = None) -> Image.Image | None:
    if not (url and url.startswith("http")):
        return None
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "ShopKoomBot/1.0"})
        r.raise_for_status()
        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            (work_dir / "product_img").write_bytes(r.content)
        return Image.open(BytesIO(r.content)).convert("RGBA")
    except Exception:
        return None


def _clean_kanit_text(text: str) -> str:
    """Replace CJK/tofu brackets so Kanit font renders without □ boxes."""
    t = (text or "").replace("【", "[").replace("】", "]").replace("「", '"').replace("」", '"')
    return re.sub(r"\s+", " ", t).strip()


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_w: int, max_lines: int = 3) -> list[str]:
    raw = _clean_kanit_text(text)
    if not raw:
        return []
    lines: list[str] = []
    cur = ""
    i = 0
    while i < len(raw):
        ch = raw[i]
        if font.getlength(cur + ch) <= max_w:
            cur += ch
            i += 1
            continue
        sp = cur.rfind(" ")
        if sp > len(cur) // 2:
            lines.append(cur[:sp].strip())
            cur = cur[sp + 1 :] + ch
        else:
            lines.append(cur.strip())
            cur = ch
        i += 1
        if len(lines) >= max_lines - 1:
            rem = (cur + raw[i:]).strip()
            while rem and font.getlength(rem + "…") > max_w and len(rem) > 6:
                rem = rem[:-1]
            lines.append((rem + "…") if font.getlength(cur + raw[i:]) > max_w else rem)
            return lines[:max_lines]
    if cur.strip():
        lines.append(cur.strip())
    return lines[:max_lines]


def _draw_studio_bg(w: int, h: int) -> Image.Image:
    """Bright lifestyle/studio tabletop background (light wall + clean white/wood table)."""
    bg = Image.new("RGBA", (w, h), (236, 240, 246, 255))
    d = ImageDraw.Draw(bg)
    # Soft studio wall gradient
    for y in range(0, int(h * 0.68), 8):
        t = y / (h * 0.68)
        c = int(238 - 18 * t)
        d.rectangle([0, y, w, y + 8], fill=(c, c + 4, c + 10, 255))
    # Clean tabletop surface
    table_y = int(h * 0.66)
    d.rectangle([0, table_y, w, h], fill=(247, 248, 250, 255))
    d.line([(0, table_y), (w, table_y)], fill=(212, 220, 232, 255), width=4)
    # Soft warm studio glow
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w // 2 - 420, 140, w // 2 + 420, 920], fill=(255, 255, 255, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=80))
    return Image.alpha_composite(bg, glow)


def _draw_outlined_text(
    d: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    stroke_fill: tuple[int, int, int, int] = (255, 255, 255, 255),
    stroke_width: int = 8,
) -> None:
    d.text(pos, text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
def _draw_bg(w: int, h: int) -> Image.Image:
    bg = Image.new("RGBA", (w, h), (15, 23, 38, 255))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w - 580, -140, w + 220, 660], fill=(255, 99, 36, 52))
    gd.ellipse([-240, int(h * 0.42), 500, int(h * 0.42) + 760], fill=(255, 99, 36, 30))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=90))
    return Image.alpha_composite(bg, glow)


def render_shopkoom_photo_card(*, post: ShopKoomPost, fonts_dir: Path, output_path: Path) -> Path:
    w, h = 1080, 1350
    canvas = _draw_studio_bg(w, h)
    d = ImageDraw.Draw(canvas)
    f_bold = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 48)
    f_tag = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 26)
    f_sum = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 29)
    f_bul = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 27)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 23)

    pw = int(f_tag.getlength(post.category)) + 44
    d.rounded_rectangle([56, 52, 56 + pw, 106], radius=24, fill=(22, 72, 200, 235))
    d.text((78, 61), post.category, font=f_tag, fill=(255, 255, 255, 255))

    price_text = getattr(post, "price_text", "")
    if price_text:
        ptxt = f"ราคาวันนี้ {price_text}"
        p_w = int(f_tag.getlength(ptxt)) + 44
        d.rounded_rectangle([w - 56 - p_w, 52, w - 56, 106], radius=24, fill=(239, 68, 68, 245), outline=(255, 255, 255, 220), width=3)
        d.text((w - 56 - p_w + 22, 61), ptxt, font=f_tag, fill=(255, 255, 255, 255))

    y = 136
    for line in _wrap_text(post.title, f_bold, w - 112, max_lines=2):
        _draw_outlined_text(d, (56, y), line, f_bold, fill=(22, 72, 200, 255), stroke_fill=(255, 255, 255, 255), stroke_width=8)
        y += 64

    y += 14
    for line in _wrap_text(post.summary, f_sum, w - 112, max_lines=2):
        d.text((56, y), line, font=f_sum, fill=(30, 41, 59, 255))
        y += 40

    ctop = max(y + 20, 380)
    cbot = 660
    d.rounded_rectangle([56, ctop, w - 56, cbot], radius=22, fill=(255, 255, 255, 225), outline=(22, 72, 200, 110), width=2)
    by = ctop + 24
    for b in post.bullets[:3]:
        for bl in _wrap_text(f"• {b}", f_bul, w - 150, max_lines=2):
            if by + 36 < cbot - 14:
                d.text((84, by), bl, font=f_bul, fill=(15, 23, 42, 255))
                by += 38
        by += 10

    prod_img = _fetch_product_image(getattr(post, "product_image_url", ""), output_path.parent)
    if prod_img is not None:
        _paste_contain(canvas, prod_img, (56, 690, 630, 1230))
    mascot_img = _load_mascot_pose(3)
    if mascot_img is not None:
        _paste_contain(canvas, mascot_img, (610 if prod_img is not None else 310, 710, 1024 if prod_img is not None else 770, 1240))

    d = ImageDraw.Draw(canvas)
    d.line([(56, h - 78), (w - 56, h - 78)], fill=(22, 72, 200, 90), width=2)
    d.text((56, h - 56), "ShopKoom • เลือกให้ดี ช้อปให้คุ้ม", font=f_meta, fill=(22, 72, 200, 255))
    r_txt = "เช็กสเปก & ราคาในคอมเมนต์แรก"
    d.text((w - 56 - f_meta.getlength(r_txt), h - 56), r_txt, font=f_meta, fill=(71, 85, 105, 255))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, "PNG", optimize=True)
    return output_path


def synthesize_thai_voice(text: str, out_wav: Path) -> float:
    mp3_path = out_wav.with_suffix(".mp3")

    async def _run() -> None:
        await edge_tts.Communicate(text, VOICE_NAME, rate="+5%").save(str(mp3_path))

    asyncio.run(_run())
    subprocess.run(["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "44100", "-ac", "2", str(out_wav)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mp3_path.unlink(missing_ok=True)
    dur = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(out_wav)], text=True).strip()
    return float(dur)


def _extract_env(wav_path: Path, n_frames: int, fps: int) -> np.ndarray:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr, ch = wf.getframerate(), wf.getnchannels()
            samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                samples = samples.reshape(-1, ch).mean(axis=1)
    except Exception:
        return np.full(n_frames, 0.35, dtype=np.float32)
    spf = max(1, int(sr / fps))
    env = np.array([float(np.sqrt(np.mean(samples[i * spf : min(len(samples), (i + 1) * spf)] ** 2))) if i * spf < len(samples) else 0.1 for i in range(n_frames)], dtype=np.float32)
    peak = float(np.max(env)) if env.size else 1.0
    env = np.clip(env / (peak * 0.72), 0.1, 1.0) if peak > 1e-4 else np.full(n_frames, 0.15, dtype=np.float32)
    for i in range(1, n_frames):
        env[i] = 0.55 * env[i - 1] + 0.45 * env[i]
    return env


def _waveform_strip(level: float, frame_idx: int, width: int = 280, height: int = 44) -> np.ndarray:
    im = Image.new("RGB", (width, height), (15, 23, 38))
    d = ImageDraw.Draw(im)
    n_bars, gap = 16, 6
    bw = (width - (n_bars - 1) * gap) // n_bars
    cy = height // 2
    for b in range(n_bars):
        hf = min(1.0, max(0.18, level * (0.55 + 0.45 * math.sin(frame_idx * 0.24 + b * 0.65)) * 1.15))
        bh = max(6, int(hf * (height - 8)))
        x0 = b * (bw + gap)
        col = (255, 99, 36) if level > 0.2 else (140, 62, 30)
        d.rounded_rectangle([x0, cy - bh // 2, x0 + bw, cy + bh // 2], radius=bw // 2, fill=col)
    return np.asarray(im, dtype=np.uint8)


def render_shopkoom_reel(*, post: ShopKoomPost, fonts_dir: Path, work_dir: Path, output_path: Path) -> tuple[Path, float]:
    w, h, fps, fade_frames = 1080, 1920, 30, 9
    f_brand = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 32)
    f_step = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 24)
    f_bold = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 52)
    f_sub = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 34)
    f_cap = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 30)

    prod_img = _fetch_product_image(getattr(post, "product_image_url", ""), work_dir)
    beat_arrays, beat_envs, aligned_wavs = [], [], []
    for idx, beat in enumerate(post.beats):
        wav = work_dir / f"beat_{idx:02d}.wav"
        dur = synthesize_thai_voice(beat.spoken_script, wav)
        n_f = max(fps, int(round((dur + (0.12 if idx < len(post.beats) - 1 else 0.35)) * fps)))
        beat_envs.append(_extract_env(wav, n_f, fps))
        pad_wav = work_dir / f"beat_aligned_{idx:02d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-af", f"apad=whole_dur={n_f / fps:.4f}", "-ar", "44100", "-ac", "2", str(pad_wav)], check=True)
        aligned_wavs.append(pad_wav)

        canvas = _draw_studio_bg(w, h)
        d = ImageDraw.Draw(canvas)
        f_hook = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 68)

        # Top brand pill + today's price badge
        d.rounded_rectangle([68, 72, 310, 130], radius=29, fill=(22, 72, 200, 235))
        d.text((96, 82), "SHOPKOOM", font=f_brand, fill=(255, 255, 255, 255))
        price_text = getattr(post, "price_text", "")
        if price_text:
            ptxt = f"ราคาวันนี้ {price_text}"
            pw = int(f_brand.getlength(ptxt)) + 52
            d.rounded_rectangle([w - 68 - pw, 72, w - 68, 130], radius=29, fill=(239, 68, 68, 245), outline=(255, 255, 255, 220), width=3)
            d.text((w - 68 - pw + 26, 82), ptxt, font=f_brand, fill=(255, 255, 255, 255))

        # Big outlined Thai headline at top-center
        hy = 230
        for hl in _wrap_text(beat.headline or post.title, f_hook, 940, max_lines=3):
            tw = f_hook.getlength(hl)
            _draw_outlined_text(
                d,
                ((w - tw) / 2, hy),
                hl,
                f_hook,
                fill=(22, 72, 200, 255),
                stroke_fill=(255, 255, 255, 255),
                stroke_width=10,
            )
            hy += 86

        # Supporting bullet pill below headline
        if beat.bullet:
            by = max(hy + 16, 460)
            for bl in _wrap_text(beat.bullet, f_sub, 880, max_lines=2):
                bw = f_sub.getlength(bl)
                _draw_outlined_text(
                    d,
                    ((w - bw) / 2, by),
                    bl,
                    f_sub,
                    fill=(30, 41, 59, 255),
                    stroke_fill=(255, 255, 255, 255),
                    stroke_width=6,
                )
                by += 46

        # Product large on the tabletop (left-center) + Koom cat mascot (right)
        if prod_img is not None:
            _paste_contain(canvas, prod_img, (48, 760, 670, 1440))
        mascot_img = _load_mascot_pose(idx)
        if mascot_img is not None:
            _paste_contain(canvas, mascot_img, (540 if prod_img is not None else 240, 810, 1040 if prod_img is not None else 840, 1460))

        # Clean subtitle bar at bottom
        d.rounded_rectangle([68, 1500, 1012, 1690], radius=24, fill=(15, 23, 42, 225), outline=(255, 255, 255, 160), width=2)
        cy = 1528
        for sline in _wrap_text(beat.spoken_script, f_cap, 876, max_lines=3):
            d.text(((w - f_cap.getlength(sline)) / 2, cy), sline, font=f_cap, fill=(255, 255, 255, 255))
            cy += 44
        beat_arrays.append(np.asarray(canvas.convert("RGB"), dtype=np.uint8))

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text("".join(f"file '{p.resolve()}'\n" for p in aligned_wavs), encoding="utf-8")
    voice_wav = work_dir / "voice_full.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(voice_wav)], check=True)

    total_frames = sum(len(e) for e in beat_envs)
    total_dur = total_frames / fps
    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{w}x{h}", "-framerate", str(fps), "-i", "-",
            "-i", str(voice_wav),
            "-c:v", "libx264", "-profile:v", "high", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", "-shortest", "-movflags", "+faststart", str(output_path),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    wx0, wy0, ww, wh = 336, 79, 280, 44
    gf = 0
    for b_idx, (arr, env) in enumerate(zip(beat_arrays, beat_envs)):
        prev = beat_arrays[b_idx - 1] if b_idx > 0 else None
        for fi in range(len(env)):
            frame = ((1.0 - (fi + 1) / (fade_frames + 1)) * prev + ((fi + 1) / (fade_frames + 1)) * arr).astype(np.uint8) if (prev is not None and fi < fade_frames) else arr.copy()
            frame[wy0 : wy0 + wh, wx0 : wx0 + ww] = _waveform_strip(float(env[fi]), gf, ww, wh)
            frame[1600:1608, 68 : w - 68] = (30, 41, 59)
            fx = 68 + int((w - 136) * min(1.0, (gf + 1) / max(1, total_frames)))
            if fx > 68:
                frame[1600:1608, 68:fx] = (255, 99, 36)
            proc.stdin.write(frame.tobytes())
            gf += 1
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg pipe failed")
    return output_path, round(total_dur, 1)
