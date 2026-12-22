"""ShopKoom UGC 4-Panel Review Collage Photo Card (1080x1350) & 30fps Reel (1080x1920) renderer.

Inspired by high-trust Thai UGC affiliate review collages:
- Warm, natural home-lifestyle backdrop with per-slot editorial accents
- Clean 2x2 square 4-panel product review grid (crisp white hairline gutters, rounded card)
- Minimalist Thai marker typography, green circular checkmarks, curved hand-drawn white arrows,
  tiny yellow highlight ticks, and organic heart doodle (zero spammy red discount stickers!)
"""
from __future__ import annotations

import asyncio
import base64
import logging
import math
import os
import re
import subprocess
import time
import wave
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_tts
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from engine.content_writer import ShopKoomPost

logger = logging.getLogger(__name__)
VOICE_NAME = "th-TH-NiwatNeural"
GEMINI_TTS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_TTS_VOICE = "Puck"  # Warm, friendly, human-like young Thai product reviewer voice
MASCOT_POSES = (
    "01-welcome.png",
    "03-product-inspection.png",
    "04-writing-review.png",
    "05-recommendation.png",
)
_LEADING_VOWELS = frozenset("เแโใไ")

# Per-slot warm editorial themes for ShopKoom (organic home-lifestyle feel)
SHOPKOOM_SLOT_PALETTES: dict[str, dict[str, object]] = {
    "08:00": {  # Morning Coffee Review — Warm Linen & Espresso
        "bg": (247, 241, 232, 255),
        "bg_bot": (235, 224, 208, 255),
        "accent": (146, 64, 14, 255),
        "pill": (68, 42, 24, 242),
        "tape": (229, 204, 170, 242),
        "label": "รีวิวเช้าน่าใช้",
    },
    "12:00": {  # Midday Value Pick — Soft Sage & Forest Olive
        "bg": (238, 245, 239, 255),
        "bg_bot": (220, 234, 223, 255),
        "accent": (4, 120, 87, 255),
        "pill": (17, 68, 52, 242),
        "tape": (214, 229, 210, 242),
        "label": "ของคุ้มเที่ยงนี้",
    },
    "16:00": {  # Afternoon Deal Check — Warm Cream & Terracotta
        "bg": (253, 243, 235, 255),
        "bg_bot": (244, 223, 207, 255),
        "accent": (234, 88, 12, 255),
        "pill": (124, 45, 18, 242),
        "tape": (244, 210, 178, 242),
        "label": "เช็กสเปกก่อนซื้อ",
    },
    "20:00": {  # Evening Deep Review — Soft Mist & Warm Slate
        "bg": (240, 243, 248, 255),
        "bg_bot": (222, 228, 238, 255),
        "accent": (30, 64, 175, 255),
        "pill": (24, 34, 56, 242),
        "tape": (218, 222, 230, 242),
        "label": "สรุปคุ้มค่ำนี้",
    },
}


def resolve_shopkoom_palette(slot_time: str | None = None, now_bkk: datetime | None = None) -> dict[str, object]:
    st = (slot_time or os.environ.get("SHOPKOOM_SLOT_TIME", "")).strip()
    if st in SHOPKOOM_SLOT_PALETTES:
        return SHOPKOOM_SLOT_PALETTES[st]
    now = now_bkk or datetime.now(ZoneInfo("Asia/Bangkok"))
    h = now.hour
    if h < 11:
        return SHOPKOOM_SLOT_PALETTES["08:00"]
    if h < 14:
        return SHOPKOOM_SLOT_PALETTES["12:00"]
    if h < 18:
        return SHOPKOOM_SLOT_PALETTES["16:00"]
    return SHOPKOOM_SLOT_PALETTES["20:00"]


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


def _fetch_product_gallery(post: ShopKoomPost, work_dir: Path | None = None, limit: int = 4) -> list[Image.Image]:
    """Fetch up to 4 real distinct gallery images from the product page (fallback to main image)."""
    urls: list[str] = []
    main_u = getattr(post, "product_image_url", "") or ""
    if main_u:
        urls.append(main_u)
    for u in (getattr(post, "gallery_image_urls", None) or []):
        if u and u not in urls:
            urls.append(u)
    out: list[Image.Image] = []
    for idx, u in enumerate(urls[:limit]):
        if idx == 0:
            im = _fetch_product_image(u, work_dir)
            if im is not None:
                out.append(im)
        else:
            try:
                r = requests.get(u, timeout=12, headers={"User-Agent": "ShopKoomBot/1.0"})
                r.raise_for_status()
                im = Image.open(BytesIO(r.content)).convert("RGBA")
                if im.width >= 200 and im.height >= 200:
                    out.append(im)
            except Exception:
                continue
    return out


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
            back = 0
            while back < min(2, len(cur) - 1) and cur[-1 - back] in _LEADING_VOWELS:
                back += 1
            if back:
                split_at = len(cur) - back
                lines.append(cur[:split_at].strip())
                cur = cur[split_at:] + ch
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


def _draw_lifestyle_bg(w: int, h: int, palette: dict[str, object]) -> Image.Image:
    """Warm daylight linen/home background (clean organic feel, never sterile blue studio)."""
    top = palette["bg"]  # type: ignore[assignment]
    bot = palette["bg_bot"]  # type: ignore[assignment]
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    t = np.linspace(0.0, 1.0, h)[:, None]
    for ch in range(3):
        arr[:, :, ch] = (top[ch] + (bot[ch] - top[ch]) * t).astype(np.uint8)  # type: ignore[index]
    arr[:, :, 3] = 255
    bg = Image.fromarray(arr, "RGBA")
    # Soft warm window sunlight glow
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-120, -140, w // 2 + 260, h // 2], fill=(255, 250, 238, 125))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=95))
    return Image.alpha_composite(bg, glow)


def _draw_studio_bg(w: int, h: int) -> Image.Image:
    """Backwards-compatible helper returning warm daylight background."""
    return _draw_lifestyle_bg(w, h, resolve_shopkoom_palette())


def _draw_outlined_text(
    d: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    stroke_fill: tuple[int, int, int, int] = (28, 22, 18, 235),
    stroke_width: int = 6,
) -> None:
    d.text(pos, _clean_kanit_text(text), font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def _warm_grade(rgb: Image.Image, brightness: float = 1.02, warmth: float = 1.03) -> Image.Image:
    """Apply subtle natural daylight warmth so white-background packshots feel organic UGC."""
    im = ImageEnhance.Contrast(rgb).enhance(1.06)
    im = ImageEnhance.Brightness(im).enhance(brightness)
    arr = np.asarray(im, dtype=np.float32)
    arr[:, :, 0] = np.clip(arr[:, :, 0] * warmth, 0, 255)
    arr[:, :, 2] = np.clip(arr[:, :, 2] * (2.0 - warmth), 0, 255)
    # Soft warm paper base blend so pure stark #FFFFFF becomes cozy daylight #FAF6F0
    arr = arr * 0.96 + np.array([248, 242, 232], dtype=np.float32) * 0.04
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _apply_panel_scrim(panel: Image.Image, top_alpha: int = 90, bot_alpha: int = 135) -> Image.Image:
    w, h = panel.size
    scrim = np.zeros((h, w, 4), dtype=np.uint8)
    ys = np.linspace(0.0, 1.0, h)
    a = np.zeros(h, dtype=np.float32)
    top_n = int(h * 0.34)
    if top_n > 0:
        a[:top_n] = top_alpha * (1.0 - ys[:top_n] / 0.34) ** 1.4
    bot_s = int(h * 0.56)
    if bot_s < h:
        a[bot_s:] = np.maximum(a[bot_s:], bot_alpha * ((ys[bot_s:] - 0.56) / 0.44) ** 1.3)
    scrim[:, :, 0] = 24
    scrim[:, :, 1] = 18
    scrim[:, :, 2] = 14
    scrim[:, :, 3] = a[:, None].astype(np.uint8)
    return Image.alpha_composite(panel.convert("RGBA"), Image.fromarray(scrim, "RGBA"))


def _make_ugc_shot(prod_img: Image.Image | None, size: tuple[int, int], variant: int) -> Image.Image:
    """Create 4 distinct camera-distance shots (Hero, Macro Detail, Side Angle, Lifestyle Summary)."""
    pw, ph = size
    if prod_img is None:
        # Cozy warm placeholder if product photo unavailable
        ph_im = Image.new("RGB", (pw, ph), (242, 234, 222))
        d = ImageDraw.Draw(ph_im)
        d.ellipse([pw // 4, ph // 4, pw * 3 // 4, ph * 3 // 4], fill=(224, 210, 192))
        return _apply_panel_scrim(ph_im, top_alpha=75, bot_alpha=120)

    rgba = prod_img.convert("RGBA")
    # Flatten transparent PNGs onto warm home-daylight cream
    bg = Image.new("RGB", rgba.size, (249, 244, 236))
    bg.paste(rgba, mask=rgba.split()[3])
    iw, ih = bg.size

    if variant == 0:
        # Hero full view — slightly padded warm daylight frame
        shot = ImageOps.fit(bg, (pw, ph), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        shot = _warm_grade(shot, brightness=1.02, warmth=1.03)
    elif variant == 1:
        # Macro detail close-up (upper-center zoom!)
        cw, ch = max(40, int(iw * 0.62)), max(40, int(ih * 0.62))
        left = max(0, (iw - cw) // 2)
        top = max(0, int((ih - ch) * 0.25))
        shot = bg.crop((left, top, left + cw, top + ch)).resize((pw, ph), Image.Resampling.LANCZOS)
        shot = _warm_grade(shot, brightness=1.03, warmth=1.02)
    elif variant == 2:
        # Alternate angle / lower feature zoom
        cw, ch = max(40, int(iw * 0.72)), max(40, int(ih * 0.72))
        left = max(0, int((iw - cw) * 0.20))
        top = max(0, int((ih - ch) * 0.70))
        shot = bg.crop((left, top, left + cw, top + ch)).resize((pw, ph), Image.Resampling.LANCZOS)
        shot = _warm_grade(shot, brightness=1.01, warmth=1.04)
    else:
        # Cozy blurred home backdrop + crisp floating mini product card (unboxed summary feel!)
        blur = ImageOps.fit(bg, (pw, ph), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(radius=18))
        blur = ImageEnhance.Brightness(blur).enhance(0.86)
        blur = _warm_grade(blur, brightness=0.98, warmth=1.04).convert("RGBA")
        inner_sz = int(min(pw, ph) * 0.68)
        mini = bg.copy()
        mini.thumbnail((inner_sz, inner_sz), Image.Resampling.LANCZOS)
        px = (pw - mini.width) // 2
        py = int((ph - mini.height) * 0.36)
        # Soft drop shadow under mini product card
        sh = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([px - 4, py + 8, px + mini.width + 4, py + mini.height + 14], radius=18, fill=(24, 18, 12, 95))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=10))
        blur = Image.alpha_composite(blur, sh)
        mask = Image.new("L", mini.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, mini.width - 1, mini.height - 1], radius=16, fill=255)
        blur.paste(mini, (px, py), mask)
        shot = blur.convert("RGB")

    return _apply_panel_scrim(shot, top_alpha=90, bot_alpha=140)


def _draw_green_check(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 14) -> None:
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(34, 197, 94, 255), outline=(255, 255, 255, 240), width=2)
    pts = [(cx - r * 0.45, cy + r * 0.05), (cx - r * 0.12, cy + r * 0.40), (cx + r * 0.48, cy - r * 0.34)]
    d.line(pts, fill=(255, 255, 255, 255), width=max(2, r // 4), joint="curve")


def _draw_doodle_arrow(d: ImageDraw.ImageDraw, start: tuple[int, int], ctrl: tuple[int, int], end: tuple[int, int], color: tuple[int, int, int, int] = (255, 255, 255, 245)) -> None:
    """Smooth curved hand-drawn white doodle arrow matching reference UGC collage."""
    pts = []
    for k in range(21):
        t = k / 20.0
        x = (1 - t) ** 2 * start[0] + 2 * (1 - t) * t * ctrl[0] + t ** 2 * end[0]
        y = (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * ctrl[1] + t ** 2 * end[1]
        pts.append((x, y))
    d.line(pts, fill=color, width=5, joint="curve")
    # Arrowhead from tangent
    dx, dy = end[0] - pts[-3][0], end[1] - pts[-3][1]
    ang = math.atan2(dy, dx)
    hlen = 15
    left = (end[0] - hlen * math.cos(ang - 0.55), end[1] - hlen * math.sin(ang - 0.55))
    right = (end[0] - hlen * math.cos(ang + 0.55), end[1] - hlen * math.sin(ang + 0.55))
    d.line([left, end, right], fill=color, width=5, joint="curve")


def _draw_yellow_ticks(d: ImageDraw.ImageDraw, x: int, y: int) -> None:
    """3 tiny playful yellow burst ticks matching reference handwritten UGC style."""
    col = (255, 212, 38, 255)
    d.line([(x, y), (x - 8, y - 16)], fill=col, width=4)
    d.line([(x + 12, y - 2), (x + 18, y - 20)], fill=col, width=4)
    d.line([(x + 22, y + 8), (x + 36, y - 2)], fill=col, width=4)


def _draw_doodle_heart(d: ImageDraw.ImageDraw, cx: int, cy: int, s: int = 16) -> None:
    col = (255, 255, 255, 245)
    d.arc([cx - s, cy - s, cx, cy], 180, 360, fill=col, width=4)
    d.arc([cx, cy - s, cx + s, cy], 180, 360, fill=col, width=4)
    d.line([(cx - s, cy - s // 2), (cx, cy + s), (cx + s, cy - s // 2)], fill=col, width=4, joint="curve")


def _short_product_name(title: str, limit: int = 24) -> str:
    clean = re.sub(r"^\[[^\]]+\]\s*", "", _clean_kanit_text(title)).strip()
    if len(clean) <= limit:
        return clean
    return clean[:limit].rsplit(" ", 1)[0].strip() if " " in clean[:limit] else clean[:limit]


def _build_ugc_collage(
    *,
    prod_img: Image.Image | None,
    gallery_imgs: list[Image.Image] | None = None,
    post: ShopKoomPost,
    fonts_dir: Path,
    side: int = 960,
    compact_text: bool = True,
) -> Image.Image:
    """Build the signature 2x2 square 4-panel UGC product review collage card."""
    gap = 6
    cell = (side - gap) // 2
    collage = Image.new("RGBA", (side, side), (255, 255, 255, 255))

    f_lbl = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 30 if compact_text else 34)
    f_chk = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 21 if compact_text else 24)
    f_sub = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 25 if compact_text else 29)

    bullets = [_clean_kanit_text(b) for b in (post.bullets or []) if b.strip()]
    p_name = _short_product_name(post.title, 22)
    b0_short = _short_product_name(bullets[0], 26) if len(bullets) > 0 else "วัสดุงานดี แข็งแรง"
    b1_short = _short_product_name(bullets[1], 28) if len(bullets) > 1 else "ใช้งานสะดวก คุ้มราคา"
    b2_short = _short_product_name(bullets[2], 24) if len(bullets) > 2 else "พกง่าย ใช้ได้ทุกวัน"

    pool = [im for im in (gallery_imgs or []) if im is not None]
    if not pool and prod_img is not None:
        pool = [prod_img]

    coords = [(0, 0), (cell + gap, 0), (0, cell + gap), (cell + gap, cell + gap)]
    for v_idx, (ox, oy) in enumerate(coords):
        src_img = pool[v_idx % len(pool)] if pool else None
        shot_var = 0 if len(pool) >= 4 else v_idx
        panel = _make_ugc_shot(src_img, (cell, cell), shot_var)
        pd = ImageDraw.Draw(panel)

        if v_idx == 0:
            # Top-Left: Product name + 3 green circular checkmark bullets
            ty = 18
            for ln in _wrap_text(p_name, f_lbl, cell - 36, max_lines=1):
                _draw_outlined_text(pd, (20, ty), ln, f_lbl, fill=(255, 255, 255, 255), stroke_width=5)
                ty += 42
            for b_txt in (bullets[:3] if bullets else ["คุ้มค่า", "ใช้งานง่าย", "ตรงปก"]):
                short_b = _short_product_name(b_txt, 18)
                _draw_green_check(pd, 32, ty + 16, r=12)
                _draw_outlined_text(pd, (52, ty + 2), short_b, f_chk, fill=(255, 255, 255, 255), stroke_width=4)
                ty += 34
        elif v_idx == 1:
            # Top-Right: Macro Detail + curved white arrow + yellow ticks
            _draw_yellow_ticks(pd, cell - 62, 42)
            lines = _wrap_text(b0_short, f_sub, cell - 54, max_lines=2)
            ty = 24
            for ln in lines:
                _draw_outlined_text(pd, (22, ty), ln, f_sub, fill=(255, 255, 255, 255), stroke_width=5)
                ty += 34
            _draw_doodle_arrow(pd, (78, ty + 12), (48, ty + 68), (118, ty + 96))
        elif v_idx == 2:
            # Bottom-Left: Real-use angle + curved arrow pointing up
            lines = _wrap_text(b1_short, f_sub, cell - 50, max_lines=2)
            ty = cell - 24 - len(lines) * 34
            for ln in lines:
                _draw_outlined_text(pd, (22, ty), ln, f_sub, fill=(255, 255, 255, 255), stroke_width=5)
                ty += 34
            _draw_doodle_arrow(pd, (cell - 80, cell - 86), (cell - 40, cell - 135), (cell - 102, cell - 168))
        else:
            # Bottom-Right: Summary verdict + white doodle heart + yellow ticks (leave clean space on right for Koom cat!)
            _draw_doodle_heart(pd, cell - 46, 46, s=14)
            _draw_yellow_ticks(pd, 36, cell - 104)
            verdict = f"{b2_short}"
            lines = _wrap_text(verdict, f_sub, cell - 165, max_lines=2)
            ty = cell - 26 - len(lines) * 34
            for ln in lines:
                _draw_outlined_text(pd, (22, ty), ln, f_sub, fill=(255, 245, 200, 255), stroke_width=5)
                ty += 34

        collage.paste(panel.convert("RGB"), (ox, oy))

    # Crisp rounded outer mask
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, side - 1, side - 1], radius=26, fill=255)
    out = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    out.paste(collage, (0, 0), mask)
    ImageDraw.Draw(out).rounded_rectangle([1, 1, side - 2, side - 2], radius=26, outline=(255, 255, 255, 255), width=6)
    return out


def _draw_kraft_tape_strip(canvas: Image.Image, cx: int, cy: int, text: str, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int, int], text_color: tuple[int, int, int, int] = (36, 26, 18, 255), angle: float = -1.5) -> None:
    """Organic torn kraft/paper tape badge matching reference CTA vibe."""
    clean = _clean_kanit_text(text)
    tw = int(math.ceil(font.getlength(clean)))
    bbox = font.getbbox(clean)
    th = max(24, bbox[3] - bbox[1])
    bw = tw + 68
    bh = th + 28
    pad = 24
    strip = Image.new("RGBA", (bw + pad * 2, bh + pad * 2), (0, 0, 0, 0))
    sd = ImageDraw.Draw(strip)
    x0, y0, x1, y1 = pad, pad, pad + bw, pad + bh
    j = 9
    poly = [
        (x0, y0), (x1, y0),
        (x1 - j, y0 + bh * 0.3), (x1, y0 + bh * 0.55), (x1 - j, y0 + bh * 0.8), (x1, y1),
        (x0, y1),
        (x0 + j, y0 + bh * 0.8), (x0, y0 + bh * 0.55), (x0 + j, y0 + bh * 0.3),
    ]
    sd.polygon([(px + 3, py + 4) for px, py in poly], fill=(28, 22, 18, 65))
    sd.polygon(poly, fill=fill)
    tx = pad + (bw - tw) // 2
    ty = pad + (bh - (bbox[3] - bbox[1])) // 2 - bbox[1]
    sd.text((tx, ty), clean, font=font, fill=text_color)
    rot = strip.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(rot, (cx - rot.width // 2, cy - rot.height // 2))


def render_shopkoom_photo_card(*, post: ShopKoomPost, fonts_dir: Path, output_path: Path, slot_time: str | None = None) -> Path:
    """1080x1350 single-panel organic UGC product review card (1 full-frame review shot, zero clutter!)."""
    w, h = 1080, 1350
    pal = resolve_shopkoom_palette(slot_time)
    canvas = _draw_lifestyle_bg(w, h, pal)
    f_bold = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 38)
    f_tape = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 26)
    f_chk = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 27)
    f_meta = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 24)

    # Top organic torn kraft label
    top_lbl = f"SHOPKOOM • {pal['label']}"
    _draw_kraft_tape_strip(canvas, w // 2, 68, top_lbl, f_tape, fill=pal["tape"], text_color=(36, 26, 18, 255), angle=-1.2)  # type: ignore[arg-type]

    # Clean dark-espresso editorial headline
    d = ImageDraw.Draw(canvas)
    y = 118
    title_clean = re.sub(r"^\[[^\]]+\]\s*", "", _clean_kanit_text(post.title)).strip()
    for line in _wrap_text(title_clean, f_bold, w - 120, max_lines=2):
        d.text(((w - f_bold.getlength(line)) / 2, y), line, font=f_bold, fill=(32, 26, 22, 255))
        y += 50

    # Center star: ONE big full-frame lifestyle-graded UGC review photo (956x956)!
    gallery_imgs = _fetch_product_gallery(post, output_path.parent)
    prod_img = gallery_imgs[0] if gallery_imgs else None
    side = 956
    panel = _make_ugc_shot(prod_img, (side, side), 0)
    panel = _apply_panel_scrim(panel, top_alpha=105, bot_alpha=155)
    pd = ImageDraw.Draw(panel)

    # Organic UGC handwritten accents: yellow ticks + curved doodle arrow + heart + 3 green checkmark bullets
    _draw_yellow_ticks(pd, side - 84, 58)
    _draw_doodle_arrow(pd, (side - 150, 145), (side - 92, 220), (side - 185, 258))
    _draw_doodle_heart(pd, side - 68, side - 196, s=18)

    bullets = [_clean_kanit_text(b) for b in (post.bullets or []) if b.strip()][:3]
    if not bullets:
        bullets = ["วัสดุงานดี แข็งแรง", "ใช้งานสะดวก คุ้มราคา", "เช็กสเปกจริงก่อนซื้อ"]
    by = side - 44 - len(bullets) * 46
    for b_txt in bullets:
        short_b = _short_product_name(b_txt, 34)
        _draw_green_check(pd, 50, by + 18, r=15)
        _draw_outlined_text(pd, (78, by + 1), short_b, f_chk, fill=(255, 255, 255, 255), stroke_width=5)
        by += 46

    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, side - 1, side - 1], radius=28, fill=255)
    card = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    card.paste(panel.convert("RGB"), (0, 0), mask)
    ImageDraw.Draw(card).rounded_rectangle([2, 2, side - 3, side - 3], radius=28, outline=(255, 255, 255, 255), width=7)

    cx0 = (w - side) // 2
    cy0 = max(y + 18, 240)
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([cx0 + 4, cy0 + 12, cx0 + side + 4, cy0 + side + 14], radius=30, fill=(28, 22, 18, 70))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=16))
    canvas = Image.alpha_composite(canvas, sh)
    canvas.alpha_composite(card, (cx0, cy0))

    # Subtle bottom footer bar + small trustworthy price note
    d = ImageDraw.Draw(canvas)
    today = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d/%m/%Y")
    price_text = getattr(post, "price_text", "")
    foot_left = f"รีวิวสั้นก่อนซื้อ • {today}" + (f" • เริ่ม {price_text}" if price_text else "")
    foot_right = "พิกัด & ราคาในคอมเมนต์แรก"
    fy = h - 72
    d.line([(62, fy - 18), (w - 62, fy - 18)], fill=(120, 108, 96, 85), width=2)
    d.text((62, fy), foot_left, font=f_meta, fill=(68, 56, 46, 255))
    d.text((w - 62 - f_meta.getlength(foot_right), fy), foot_right, font=f_meta, fill=pal["accent"])  # type: ignore[arg-type]

    # Tiny cozy mascot peek at bottom-right above footer (never covering bullets)
    mascot_img = _load_mascot_pose(3)
    if mascot_img is not None:
        _paste_contain(canvas, mascot_img, (w - 190, cy0 + side - 138, w - 58, cy0 + side - 4))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, "PNG", optimize=True)
    return output_path


def _synthesize_gemini_tts(text: str, out_raw: Path, api_key: str) -> bool:
    """Warm human-like Thai product-reviewer voice via Gemini 3.8 Flash TTS (Puck)."""
    model = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip()
    voice = os.environ.get("GEMINI_TTS_VOICE", GEMINI_TTS_VOICE).strip() or GEMINI_TTS_VOICE
    style = (
        "A friendly, trustworthy young Thai tech & lifestyle reviewer sharing an honest hands-on product review; "
        "natural conversational intonation, brisk clear pace, sounds like a real friend talking — never overly salesy or robotic."
    )
    body = {
        "model": model,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": _clean_kanit_text(text),
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    for attempt in range(3):
        try:
            resp = requests.post(
                GEMINI_TTS_ENDPOINT,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=body,
                timeout=(15, 90),
            )
            if resp.ok:
                payload = resp.json()
                encoded = (payload.get("output_audio") or {}).get("data")
                if not encoded:
                    for step in reversed(payload.get("steps") or []):
                        if step.get("type") != "model_output":
                            continue
                        for part in step.get("content") or []:
                            if part.get("type") == "audio" and part.get("data"):
                                encoded = part["data"]
                                break
                        if encoded:
                            break
                if encoded:
                    out_raw.write_bytes(base64.b64decode(encoded))
                    return out_raw.exists() and out_raw.stat().st_size > 200
            logger.warning("Gemini TTS HTTP %s (attempt %d/3)", resp.status_code, attempt + 1)
            if resp.status_code in (400, 401, 403, 404):
                return False
        except Exception as exc:
            logger.warning("Gemini TTS error (attempt %d/3): %s", attempt + 1, exc)
        time.sleep(2 * (attempt + 1))
    return False


def synthesize_thai_voice(text: str, out_wav: Path) -> float:
    """Human-like Gemini 3.8 Flash TTS (Puck) first, graceful Edge-TTS fallback."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        raw_audio = out_wav.with_suffix(".gemini_audio")
        if _synthesize_gemini_tts(text, raw_audio, api_key):
            try:
                subprocess.run(["ffmpeg", "-y", "-i", str(raw_audio), "-ar", "44100", "-ac", "2", str(out_wav)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                raw_audio.unlink(missing_ok=True)
                with wave.open(str(out_wav), "rb") as wf:
                    return wf.getnframes() / float(wf.getframerate() or 44100)
            except Exception as exc:
                logger.warning("Gemini TTS ffmpeg convert failed (%s); falling back to Edge-TTS.", exc)
                raw_audio.unlink(missing_ok=True)

    mp3_path = out_wav.with_suffix(".mp3")
    last_exc: Exception | None = None
    for attempt, wait_s in enumerate((0.0, 2.5, 6.0, 12.0), start=1):
        if wait_s:
            time.sleep(wait_s)
        try:
            mp3_path.unlink(missing_ok=True)

            async def _run() -> None:
                await edge_tts.Communicate(text, VOICE_NAME, rate="+5%").save(str(mp3_path))

            asyncio.run(asyncio.wait_for(_run(), timeout=25))
            if mp3_path.exists() and mp3_path.stat().st_size > 200:
                last_exc = None
                break
        except Exception as exc:
            last_exc = exc
            logger.warning("ShopKoom Edge-TTS attempt %d/4 failed: %s", attempt, exc)
    if last_exc is not None and not (mp3_path.exists() and mp3_path.stat().st_size > 200):
        raise last_exc
    subprocess.run(["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "44100", "-ac", "2", str(out_wav)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mp3_path.unlink(missing_ok=True)
    dur = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(out_wav)], text=True).strip()
    return float(dur)


def _synth_ambient_bgm(out_wav: Path, duration_s: float, sr: int = 44100) -> Path:
    """Generate a gentle warm lo-fi chord pad (pure numpy, zero external copyright risk)."""
    n = max(sr, int(round(duration_s * sr)))
    t = np.arange(n, dtype=np.float32) / float(sr)
    # Soft rotating 4-chord warm progression (Fmaj7 -> Em7 -> Dm7 -> Cmaj7, 4s each)
    chords = [
        (174.61, 220.00, 261.63, 329.63),
        (164.81, 196.00, 246.94, 293.66),
        (146.83, 174.61, 220.00, 261.63),
        (130.81, 164.81, 196.00, 246.94),
    ]
    sig = np.zeros(n, dtype=np.float32)
    chord_len = int(4.0 * sr)
    for start in range(0, n, chord_len):
        end = min(n, start + chord_len)
        seg_t = t[start:end] - t[start]
        seg_len = end - start
        env = np.minimum(1.0, seg_t / 0.45) * np.minimum(1.0, (seg_len / sr - seg_t) / 0.65)
        freqs = chords[(start // chord_len) % len(chords)]
        pad = sum(np.sin(2.0 * math.pi * f * seg_t) for f in freqs) / len(freqs)
        sig[start:end] = pad * env.astype(np.float32)
    # Very gentle fade in/out + low volume (-24 dB under voice)
    fade_n = min(n // 4, int(1.2 * sr))
    sig[:fade_n] *= np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
    sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
    pcm = np.clip(sig * 0.075 * 32767.0, -32767, 32767).astype(np.int16)
    stereo = np.column_stack((pcm, pcm)).ravel()
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_wav


def _ken_burns_crop(src: Image.Image, progress: float, out_size: tuple[int, int], direction: int = 0) -> Image.Image:
    """Smooth 30fps Ken Burns camera motion (zoom in/out + subtle horizontal pan)."""
    ow, oh = src.size
    pw, ph = out_size
    if direction % 3 == 0:
        zoom = 1.0 + 0.08 * progress
        pan_x = 0.45 + 0.10 * progress
    elif direction % 3 == 1:
        zoom = 1.08 - 0.07 * progress
        pan_x = 0.58 - 0.16 * progress
    else:
        zoom = 1.0 + 0.065 * progress
        pan_x = 0.50
    cw = max(20, int(round(ow / zoom)))
    ch = max(20, int(round(oh / zoom)))
    left = max(0, min(ow - cw, int(round((ow - cw) * pan_x))))
    top = max(0, min(oh - ch, int(round((oh - ch) * (0.44 + 0.12 * progress)))))
    return src.crop((left, top, left + cw, top + ch)).resize((pw, ph), Image.Resampling.BILINEAR)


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


def _waveform_strip(level: float, frame_idx: int, width: int = 220, height: int = 38, bg_rgb: tuple[int, int, int] = (68, 42, 24)) -> np.ndarray:
    im = Image.new("RGB", (width, height), bg_rgb)
    d = ImageDraw.Draw(im)
    n_bars, gap = 14, 5
    bw = (width - (n_bars - 1) * gap) // n_bars
    cy = height // 2
    for b in range(n_bars):
        hf = min(1.0, max(0.18, level * (0.55 + 0.45 * math.sin(frame_idx * 0.24 + b * 0.65)) * 1.15))
        bh = max(5, int(hf * (height - 8)))
        x0 = b * (bw + gap)
        col = (255, 212, 38) if level > 0.2 else (196, 174, 130)
        d.rounded_rectangle([x0, cy - bh // 2, x0 + bw, cy + bh // 2], radius=bw // 2, fill=col)
    return np.asarray(im, dtype=np.uint8)


def render_shopkoom_reel(*, post: ShopKoomPost, fonts_dir: Path, work_dir: Path, output_path: Path, slot_time: str | None = None) -> tuple[Path, float]:
    """1080x1920 30fps dynamic single-panel UGC product-review video (1 full review shot per beat, Ken Burns motion, real gallery photos, BGM, human-like voice)."""
    w, h, fps, fade_frames = 1080, 1920, 30, 9
    pal = resolve_shopkoom_palette(slot_time)
    pill_col = pal["pill"]  # type: ignore[assignment]
    accent_col = pal["accent"]  # type: ignore[assignment]
    f_tape = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 30)
    f_hook_lg = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 70)
    f_hook_md = ImageFont.truetype(str((fonts_dir / "Kanit-Bold.ttf").resolve()), 44)
    f_chk = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 27)
    f_sub = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 32)
    f_cap = ImageFont.truetype(str((fonts_dir / "Kanit-Medium.ttf").resolve()), 30)

    gallery_imgs = _fetch_product_gallery(post, work_dir)
    price_text = getattr(post, "price_text", "")

    beat_specs: list[dict[str, object]] = []
    aligned_wavs: list[Path] = []
    for idx, beat in enumerate(post.beats):
        wav = work_dir / f"beat_{idx:02d}.wav"
        dur = synthesize_thai_voice(beat.spoken_script, wav)
        n_f = max(fps, int(round((dur + (0.12 if idx < len(post.beats) - 1 else 0.35)) * fps)))
        env = _extract_env(wav, n_f, fps)
        pad_wav = work_dir / f"beat_aligned_{idx:02d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-af", f"apad=whole_dur={n_f / fps:.4f}", "-ar", "44100", "-ac", "2", str(pad_wav)], check=True)
        aligned_wavs.append(pad_wav)

        # Static lifestyle background + top kraft tape + bottom subtitle pill
        base = _draw_lifestyle_bg(w, h, pal)
        _draw_kraft_tape_strip(base, w // 2, 118, f"SHOPKOOM • {pal['label']}", f_tape, fill=pal["tape"], text_color=(36, 26, 18, 255), angle=-1.0)  # type: ignore[arg-type]

        d = ImageDraw.Draw(base)
        panel_side = 940 if idx == 0 else 896
        card_box = ((w - panel_side) // 2, 470 if idx == 0 else 480, panel_side)
        src_photo = gallery_imgs[idx % len(gallery_imgs)] if gallery_imgs else None
        shot_var = 0 if (idx == 0 or len(gallery_imgs) >= 4) else (idx % 4)
        # Oversized source for smooth 30fps Ken Burns camera zoom/pan — 1 clean full review shot per beat!
        src_motion = _make_ugc_shot(src_photo, (int(panel_side * 1.12), int(panel_side * 1.12)), shot_var).convert("RGB")

        ov = Image.new("RGBA", (panel_side, panel_side), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        if idx == 0:
            hook_lines = _wrap_text(beat.headline or post.title, f_hook_md, 940, max_lines=2)
            hy = 205
            for li, hl in enumerate(hook_lines):
                use_f = f_hook_lg if (li == 0 and f_hook_lg.getlength(hl) <= 920) else f_hook_md
                col = (255, 212, 38, 255) if li == 0 else (255, 255, 255, 255)
                _draw_outlined_text(d, ((w - use_f.getlength(hl)) / 2, hy), hl, use_f, fill=col, stroke_fill=(28, 22, 18, 240), stroke_width=8)
                hy += int(use_f.size * 1.24)
            if price_text:
                sub_p = f"รีวิวจริง • ราคาเช็กล่าสุด {price_text}"
                _draw_outlined_text(d, ((w - f_sub.getlength(sub_p)) / 2, 388), sub_p, f_sub, fill=(68, 52, 38, 255), stroke_fill=(255, 255, 255, 220), stroke_width=5)
            # Single-panel Beat 0 organic UGC overlay: yellow ticks + 3 green checkmark bullets
            _draw_yellow_ticks(od, panel_side - 88, 62)
            bullets = [_clean_kanit_text(b) for b in (post.bullets or []) if b.strip()][:3]
            by = panel_side - 42 - len(bullets) * 44
            for b_txt in bullets:
                _draw_green_check(od, 48, by + 16, r=14)
                _draw_outlined_text(od, (74, by), _short_product_name(b_txt, 30), f_chk, fill=(255, 255, 255, 255), stroke_width=5)
                by += 44
        else:
            hy = 215
            for hl in _wrap_text(beat.headline or post.title, f_hook_md, 940, max_lines=2):
                _draw_outlined_text(d, ((w - f_hook_md.getlength(hl)) / 2, hy), hl, f_hook_md, fill=(255, 212, 38, 255), stroke_fill=(28, 22, 18, 240), stroke_width=7)
                hy += 62
            if beat.bullet:
                for bl in _wrap_text(beat.bullet, f_sub, 880, max_lines=2):
                    _draw_outlined_text(d, ((w - f_sub.getlength(bl)) / 2, max(hy + 12, 360)), bl, f_sub, fill=(46, 36, 28, 255), stroke_fill=(255, 255, 255, 230), stroke_width=5)
                    hy += 44
            if idx == 1:
                _draw_yellow_ticks(od, panel_side - 88, 66)
                _draw_doodle_arrow(od, (110, 120), (65, 210), (170, 260))
            elif idx == 2:
                _draw_green_check(od, 56, panel_side - 62, r=24)
                _draw_doodle_arrow(od, (panel_side - 130, panel_side - 110), (panel_side - 60, panel_side - 200), (panel_side - 165, panel_side - 260))
            else:
                _draw_doodle_heart(od, panel_side - 76, 76, s=24)
                _draw_yellow_ticks(od, 56, panel_side - 120)
        mascot_img = _load_mascot_pose(idx)
        if mascot_img is not None:
            _paste_contain(ov, mascot_img, (panel_side - 205, panel_side - 205, panel_side - 18, panel_side - 14))
        overlay_layer: Image.Image | None = ov

        # Pre-render soft card drop shadow onto base
        cx0, cy0, side = card_box
        sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([cx0 + 4, cy0 + 12, cx0 + side + 4, cy0 + side + 14], radius=30, fill=(28, 22, 18, 72))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=16))
        base = Image.alpha_composite(base, sh)

        # Clean subtitle bar at bottom (1495..1670) — fixed progress bar sits cleanly BELOW at 1698..1706!
        d = ImageDraw.Draw(base)
        d.rounded_rectangle([68, 1495, 1012, 1670], radius=24, fill=pill_col, outline=(255, 255, 255, 185), width=3)
        cy = 1522
        for sline in _wrap_text(beat.spoken_script, f_cap, 876, max_lines=3):
            d.text(((w - f_cap.getlength(sline)) / 2, cy), sline, font=f_cap, fill=(255, 255, 255, 255))
            cy += 42

        card_mask = Image.new("L", (side, side), 0)
        ImageDraw.Draw(card_mask).rounded_rectangle([0, 0, side - 1, side - 1], radius=28, fill=255)
        beat_specs.append({
            "idx": idx,
            "env": env,
            "base": np.asarray(base.convert("RGB"), dtype=np.uint8),
            "src": src_motion,
            "box": card_box,
            "mask": card_mask,
            "overlay": overlay_layer,
        })

    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text("".join(f"file '{p.resolve()}'\n" for p in aligned_wavs), encoding="utf-8")
    voice_wav = work_dir / "voice_full.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(voice_wav)], check=True)

    total_frames = sum(len(s["env"]) for s in beat_specs)  # type: ignore[arg-type]
    total_dur = total_frames / fps

    # Mix subtle warm lo-fi ambient BGM cleanly under narration
    bgm_wav = _synth_ambient_bgm(work_dir / "ambient_bgm.wav", total_dur + 1.0)
    mixed_wav = work_dir / "mixed_audio.wav"
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(voice_wav), "-i", str(bgm_wav),
                "-filter_complex", "[0:a]volume=1.0[v];[1:a]volume=0.85[b];[v][b]amix=inputs=2:duration=first:dropout_transition=2",
                "-ar", "44100", "-ac", "2", str(mixed_wav),
            ],
            check=True,
        )
        final_audio = mixed_wav
    except Exception:
        final_audio = voice_wav

    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{w}x{h}", "-framerate", str(fps), "-i", "-",
            "-i", str(final_audio),
            "-c:v", "libx264", "-profile:v", "high", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2", "-shortest", "-movflags", "+faststart", str(output_path),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    wx0, wy0, ww, wh = w // 2 - 110, 1730, 220, 38
    pill_rgb = (pill_col[0], pill_col[1], pill_col[2])  # type: ignore[index]
    accent_rgb = (accent_col[0], accent_col[1], accent_col[2])  # type: ignore[index]
    gf = 0
    prev_tail: np.ndarray | None = None
    for spec in beat_specs:
        b_idx = int(spec["idx"])  # type: ignore[arg-type]
        env: np.ndarray = spec["env"]  # type: ignore[assignment]
        base_rgb: np.ndarray = spec["base"]  # type: ignore[assignment]
        src_im: Image.Image = spec["src"]  # type: ignore[assignment]
        cx0, cy0, side = spec["box"]  # type: ignore[misc]
        card_mask: Image.Image = spec["mask"]  # type: ignore[assignment]
        ov_im: Image.Image | None = spec["overlay"]  # type: ignore[assignment]

        n_f = len(env)
        last_frame: np.ndarray | None = None
        for fi in range(n_f):
            prog = fi / max(1, n_f - 1)
            # Dynamic Ken Burns camera motion on the real product photo (subtle gentle zoom/pan even on Beat 0!)
            card_rgb = _ken_burns_crop(src_im, prog, (side, side), direction=b_idx)
            card_rgba = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            card_rgba.paste(card_rgb, (0, 0), card_mask)
            if ov_im is not None:
                # Smooth pop-in/fade-in reveal for doodle arrows, checkmarks & mascot over first 0.45s
                ov_alpha = min(1.0, (fi + 1) / 14.0)
                if ov_alpha < 0.99:
                    ov_cur = ov_im.copy()
                    a_ch = ov_cur.getchannel("A").point(lambda v: int(v * ov_alpha))
                    ov_cur.putalpha(a_ch)
                else:
                    ov_cur = ov_im
                dy = int(round(16 * (1.0 - (1.0 - (1.0 - ov_alpha) ** 2))))
                card_rgba.alpha_composite(ov_cur, (0, max(0, 16 - dy)))
            ImageDraw.Draw(card_rgba).rounded_rectangle([2, 2, side - 3, side - 3], radius=28, outline=(255, 255, 255, 255), width=7)

            frame_im = Image.fromarray(base_rgb, "RGB").convert("RGBA")
            frame_im.alpha_composite(card_rgba, (cx0, cy0))
            frame = np.asarray(frame_im.convert("RGB"), dtype=np.uint8).copy()

            if prev_tail is not None and fi < fade_frames:
                cf = (fi + 1) / float(fade_frames + 1)
                frame = np.clip((1.0 - cf) * prev_tail + cf * frame, 0, 255).astype(np.uint8)

            frame[wy0 : wy0 + wh, wx0 : wx0 + ww] = _waveform_strip(float(env[fi]), gf, ww, wh, bg_rgb=pill_rgb)
            frame[1698:1706, 68 : w - 68] = (210, 200, 188)
            fx = 68 + int((w - 136) * min(1.0, (gf + 1) / max(1, total_frames)))
            if fx > 68:
                frame[1698:1706, 68:fx] = accent_rgb
            proc.stdin.write(frame.tobytes())
            last_frame = frame
            gf += 1
        prev_tail = last_frame
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg pipe failed")
    return output_path, round(total_dur, 1)
