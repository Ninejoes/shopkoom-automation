"""ShopKoom Thai content writer (Tech Deals, Desk Setup, Compatibility & Smart Buying)."""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

import requests

logger = logging.getLogger(__name__)

GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview")
_THAI_ATTACHED = frozenset("\u0e30\u0e31\u0e32\u0e33\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a\u0e45\u0e46\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e")


def clean_cut(text: str, limit: int) -> str:
    s = " ".join((text or "").split()).strip()
    if len(s) <= limit:
        return s
    sp = s[:limit].rfind(" ")
    if sp >= limit // 2:
        return s[:sp].strip()
    cut = limit
    while cut > limit // 2 and s[cut] in _THAI_ATTACHED:
        cut -= 1
    return s[:cut].strip()


@dataclass
class ShopKoomBeat:
    beat_id: str
    tag: str
    headline: str
    bullet: str
    spoken_script: str


@dataclass
class ShopKoomPost:
    title: str
    category: str
    summary: str
    bullets: list[str]
    caption: str
    hashtags: list[str]
    source_url: str
    beats: list[ShopKoomBeat] = field(default_factory=list)
    product_image_url: str = ""
    price_text: str = ""
    source_title: str = ""
    gallery_image_urls: list[str] = field(default_factory=list)


SHOPKOOM_EPISODES: list[dict[str, Any]] = [
    {
        "title": "MacBook Air M1/M2 ต่อ 2 จอนอกไม่ได้! อย่าเพิ่งซื้อ Hub ถ้ายังไม่เช็กคำว่า DisplayLink",
        "category": "USB-C Hub & Dock",
        "summary": "หลายคนซื้อ USB-C Hub 2 จอมาต่อ MacBook Air M1/M2 แล้วจอขึ้นภาพซ้ำกัน (Mirror) เพราะชิป Apple จำกัดจอนอกปกติแค่ 1 จอ",
        "bullets": [
            "MacBook Air M1/M2 ต่อ 2 จอแยกอิสระต้องใช้ Hub ที่มีชิป DisplayLink เท่านั้น",
            "ดูป้าย PD Pass-through: ตัว Hub กินไฟ ~15W ควรใช้หัวชาร์จ 65W–100W",
            "เช็กสเปกจริงและเทียบราคา Shopee/Lazada ก่อนกดสั่งซื้อ",
        ],
        "question": "ใครเคยซื้อ Hub มาต่อ Mac แล้วจอขึ้นซ้ำกันบ้างครับ คอมเมนต์แชร์รุ่นที่ใช้หน่อย!",
        "source_url": "curated://macbook-displaylink-hub",
        "tags": ["#ShopKoom", "#ช้อปคุ้ม", "#MacBook", "#USBCHub", "#จัดโต๊ะคอม"],
    },
    {
        "title": "หัวชาร์จ GaN 100W เสียบ 3 ช่องพร้อมกัน ทำไมชาร์จโน้ตบุ๊กไม่เข้า? เช็กกฎการแชร์วัตต์!",
        "category": "หัวชาร์จ GaN",
        "summary": "หัวชาร์จ 100W ไม่ได้จ่าย 100W ทุกช่องพร้อมกัน เวลาเสียบมือถือเพิ่ม ไฟช่องหลักอาจดรอปเหลือ 45W–65W",
        "bullets": [
            "ดูตาราง Power Allocation: ช่อง C1 มักเหลือ 65W เมื่อเสียบ C2 เพิ่ม",
            "MacBook Pro / โน้ตบุ๊ก ควรใช้สาย USB-C E-Marker 100W ด้วยไม่งั้นไฟวิ่งแค่ 60W",
            "เลือกหัวชาร์จ GaN ที่จ่าย C1+C2 = 65W+30W จะเสถียรที่สุด",
        ],
        "question": "ปกติคุณพกหัวชาร์จกี่วัตต์ติดกระเป๋าเวลาออกไปทำงานข้างนอกครับ?",
        "source_url": "curated://gan-100w-sharing",
        "tags": ["#ShopKoom", "#ช้อปคุ้ม", "#หัวชาร์จGaN", "#ของมันต้องมี", "#ไอทีน่ารู้"],
    },
    {
        "title": "โคมไฟติดจอ Monitor Light Bar คุ้มจริงไหม หรือตั้งโคมไฟโต๊ะปกติก็พอ?",
        "category": "อุปกรณ์จัดโต๊ะทำงาน",
        "summary": "เทียบข้อดี-ข้อเสียโคมไฟติดจอกับโคมไฟตั้งโต๊ะ: เรื่องแสงสะท้อนหน้าจอ พื้นที่โต๊ะ และความสบายตาตอนทำงานดึก",
        "bullets": [
            "Light Bar ส่องเฉพาะคีย์บอร์ดแบบ Asymmetric ไม่ยิงแสงเข้าจอและไม่กินพื้นที่โต๊ะ",
            "เช็กความหนาขอบจอ: จอโค้งหรือจอเกมมิ่งหลังหนาต้องดูรุ่นที่ขากางกว้างพอ",
            "รุ่นคุ้มค่าราคาหลักร้อย–พันต้นๆ คุณภาพแสง CRI 95+ เพียงพอสำหรับทำงานแล้ว",
        ],
        "question": "โต๊ะทำงานของคุณใช้โคมไฟแบบติดจอหรือโคมไฟตั้งโต๊ะอยู่ครับ?",
        "source_url": "curated://monitor-light-bar-vs-lamp",
        "tags": ["#ShopKoom", "#ช้อปคุ้ม", "#จัดโต๊ะทำงาน", "#WFH", "#แต่งห้องทำงาน"],
    },
    {
        "title": "จัดชุดโต๊ะทำงานงบ 5,000 บาท ได้อะไรบ้างให้คุ้มและใช้งานได้ยาวๆ?",
        "category": "AI จัดชุดโต๊ะ",
        "summary": "สรุปลิสต์ของที่จำเป็นจริงสำหรับคนทำงาน WFH: ขาจับจอ + Hub + หัวชาร์จ GaN + ไฟติดจอ แบบไม่ซื้อซ้ำ",
        "bullets": [
            "ขาแขนจับจอ Gas Spring (~900–1,300 บ.) คืนพื้นที่โต๊ะได้ทันทีและลดปวดคอ",
            "USB-C Hub 8-in-1 + หัวชาร์จ GaN 65W–100W (~1,800–2,200 บ.) จบสายรก",
            "แผ่นรองโต๊ะ + โคมไฟติดจอ (~1,000 บ.) เหลืองบสำรองไว้เช็กราคาโปรโมชัน",
        ],
        "question": "ถ้ามีงบแต่งโต๊ะ 5,000 บาท คุณจะอัปเกรดชิ้นไหนเป็นชิ้นแรกครับ?",
        "source_url": "curated://desk-setup-5000",
        "tags": ["#ShopKoom", "#ช้อปคุ้ม", "#จัดโต๊ะทำงาน", "#DeskSetup", "#รีวิวของใช้"],
    },
]


def _call_gemini_json(system_prompt: str, user_prompt: str, api_key: str) -> dict[str, Any] | None:
    if not api_key:
        return None
    for model in GEMINI_MODELS:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
                json={
                    "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.55},
                },
                timeout=35,
            )
            if not r.ok:
                logger.warning("Gemini (%s) HTTP %s", model, r.status_code)
                continue
            raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            idx = raw.find("{")
            if idx != -1:
                obj, _ = json.JSONDecoder().raw_decode(raw, idx)
                if isinstance(obj, dict):
                    return obj
        except Exception as exc:
            logger.warning("Gemini (%s) error: %s", model, exc)
    return None


def _episode_to_post(ep: dict[str, Any]) -> ShopKoomPost:
    tags = list(ep.get("tags") or ["#ShopKoom", "#ช้อปคุ้ม", "#จัดโต๊ะทำงาน", "#ไอทีน่ารู้", "#รีวิวสินค้า"])[:5]
    bullets = list(ep["bullets"])[:3]
    q = ep.get("question", "คุณคิดว่าตัวไหนคุ้มสุด คอมเมนต์คุยกันได้ครับ!")
    caption = (
        f"🛒【{ep['title']}】\n\n"
        f"{ep['summary']}\n\n"
        + "\n".join(f"• {b}" for b in bullets)
        + f"\n\n🔗 เช็กสเปกและเทียบราคาล่าสุดได้ที่ลิงก์ในคอมเมนต์แรกครับ 👇\n"
        + f"💬 {q}\n\n"
        + " ".join(tags)
    )
    beats = [
        ShopKoomBeat("hook", ep["category"], clean_cut(ep["title"], 72), clean_cut(bullets[0], 95), clean_cut(f"เช็กก่อนซื้อ! {ep['title']}", 165)),
        ShopKoomBeat("b1", "จุดเช็กสเปก 1", "สิ่งที่ต้องดูก่อนกดสั่ง", clean_cut(bullets[0], 95), clean_cut(bullets[0], 175)),
        ShopKoomBeat("b2", "จุดเช็กสเปก 2", "ความคุ้มค่า & ราคา", clean_cut(bullets[1], 95), clean_cut(f"{bullets[1]} และ {bullets[2]}", 190)),
        ShopKoomBeat("cta", "SHOPKOOM", "เทียบราคาก่อนซื้อ", clean_cut(q, 95), clean_cut(f"กดเช็กลิงก์เทียบราคาได้ที่คอมเมนต์แรกนะครับ {q}", 170)),
    ]
    return ShopKoomPost(
        title=ep["title"],
        category=ep["category"],
        summary=ep["summary"],
        bullets=bullets,
        caption=caption,
        hashtags=tags,
        source_url=ep["source_url"],
        beats=beats,
    )


def select_next_shopkoom_post(
    *,
    topic_prompt: str | None = None,
    posted_titles: list[str] | set[str] | None = None,
    posted_urls: list[str] | None = None,
    api_key: str = "",
) -> ShopKoomPost:
    key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    posted = {re.sub(r"\s+", "", t.lower())[:28] for t in (posted_titles or []) if t}

    if topic_prompt and topic_prompt.strip() and key:
        sys_p = (
            "คุณคือผู้เชี่ยวชาญรีวิวและเปรียบเทียบความคุ้มค่าของเพจ 'ShopKoom - เลือกให้ดี ช้อปให้คุ้ม' "
            "เขียนบทโพสต์/คลิปสั้น 4 Beats แนะนำวิธีเลือกซื้อสินค้าไอทีและอุปกรณ์จัดโต๊ะทำงานแบบไม่อวยเวอร์ "
            "ห้ามใส่ลิงก์ URL ในแคปชัน (ให้บอกดูในคอมเมนต์แรก) และใส่ hashtags ไม่เกิน 5 อัน ตอบเป็น JSON เท่านั้น: "
            '{"title":"...","category":"...","summary":"...","bullets":["1","2","3"],"hashtags":["#ShopKoom","#ช้อปคุ้ม",...],"caption":"...","beats":[{"beat_id":"hook","tag":"...","headline":"...","bullet":"...","spoken_script":"..."}]}'
        )
        obj = _call_gemini_json(sys_p, f"หัวข้อ: {topic_prompt.strip()}", key)
        if obj and obj.get("title") and len(obj.get("beats") or []) >= 4:
            tags = [str(t) for t in (obj.get("hashtags") or []) if str(t).startswith("#")][:5] or ["#ShopKoom", "#ช้อปคุ้ม", "#รีวิวสินค้า", "#จัดโต๊ะทำงาน", "#ไอที"]
            cap = re.sub(r"https?://\S+", "", str(obj.get("caption", ""))).strip()
            beats = [
                ShopKoomBeat(
                    beat_id=str(b.get("beat_id", f"b{i}")),
                    tag=clean_cut(str(b.get("tag", "ShopKoom")), 20),
                    headline=clean_cut(str(b.get("headline", "")), 70),
                    bullet=clean_cut(str(b.get("bullet", "")), 95),
                    spoken_script=clean_cut(str(b.get("spoken_script", "")), 190),
                )
                for i, b in enumerate(obj["beats"][:4])
            ]
            if all(b.spoken_script for b in beats):
                return ShopKoomPost(
                    title=str(obj["title"]).strip(),
                    category=str(obj.get("category", "ShopKoom")),
                    summary=str(obj.get("summary", "")).strip(),
                    bullets=[str(x) for x in (obj.get("bullets") or [])][:3],
                    caption=cap,
                    hashtags=tags,
                    source_url=f"gemini://{topic_prompt.strip()[:30]}",
                    beats=beats,
                )

    if not (topic_prompt and topic_prompt.strip()):
        from engine.product_fetcher import pick_product

        prod = pick_product(recent_urls=posted_urls, recent_titles=posted_titles)
        if prod is not None:
            if key:
                sys_p = (
                    "คุณคือครีเอเตอร์รีวิวสินค้าตัวจริงของเพจ 'ShopKoom - เลือกให้ดี ช้อปให้คุ้ม' "
                    "เขียนบทวิดีโอรีวิวสินค้า 4 Beats (hook, spec, pros_cons, cta) แบบพูดคุยเป็นธรรมชาติ เหมือนเพื่อนซื้อมาลองใช้จริง ไม่อวยเวอร์ ไม่เป็นโฆษณา "
                    "Beat 1 (hook): เปิดด้วยปัญหาหรือคำถามชวนหยุดดูทันที (ห้ามทักทายยาว); "
                    "Beat 2 (spec): เจาะรายละเอียดเด่นที่จับต้องได้จริง 1-2 จุด; "
                    "Beat 3 (pros_cons): บอกตรงๆ ทั้งจุดที่ชอบ และข้อควรระวังก่อนซื้อ 1 ข้อเพื่อความน่าเชื่อถือ; "
                    "Beat 4 (cta): สรุปเหมาะกับใคร + ชวนเช็กสเปก/เทียบราคาในคอมเมนต์แรก "
                    "ห้ามใส่ลิงก์ URL ในแคปชัน และใส่ hashtags ไม่เกิน 5 อัน ตอบเป็น JSON เท่านั้น: "
                    '{"title":"...","category":"รีวิวสินค้า ShopKoom","summary":"...","bullets":["1","2","3"],"hashtags":["#ShopKoom","#รีวิวสินค้า",...],"caption":"...","beats":[{"beat_id":"hook","tag":"...","headline":"...","bullet":"...","spoken_script":"..."}]}'
                )
                obj = _call_gemini_json(sys_p, f"สินค้า: {prod.title}\nรายละเอียด: {prod.summary[:600]}", key)
                if obj and obj.get("title") and len(obj.get("beats") or []) >= 4:
                    tags = [str(t) for t in (obj.get("hashtags") or []) if str(t).startswith("#")][:5] or ["#ShopKoom", "#รีวิวสินค้า", "#ช้อปคุ้ม"]
                    cap = re.sub(r"https?://\S+", "", str(obj.get("caption", ""))).strip()
                    beats = [
                        ShopKoomBeat(
                            beat_id=str(b.get("beat_id", f"b{i}")),
                            tag=clean_cut(str(b.get("tag", "ShopKoom")), 20),
                            headline=clean_cut(str(b.get("headline", "")), 70),
                            bullet=clean_cut(str(b.get("bullet", "")), 95),
                            spoken_script=clean_cut(str(b.get("spoken_script", "")), 190),
                        )
                        for i, b in enumerate(obj["beats"][:4])
                    ]
                    if all(b.spoken_script for b in beats):
                        return ShopKoomPost(
                            title=clean_cut(str(obj["title"]).strip(), 90),
                            category=str(obj.get("category", "รีวิวสินค้า ShopKoom")),
                            summary=clean_cut(str(obj.get("summary", "")).strip(), 200),
                            bullets=[str(x) for x in (obj.get("bullets") or [])][:3],
                            caption=cap,
                            hashtags=tags,
                            source_url=prod.url,
                            beats=beats,
                            product_image_url=prod.image_url,
                            price_text=prod.price_text,
                            source_title=prod.title,
                            gallery_image_urls=list(prod.gallery_urls or ([prod.image_url] if prod.image_url else [])),
                        )
            price_msg = f" ราคาวันนี้เริ่มต้น {prod.price_text}" if prod.price_text else ""
            return ShopKoomPost(
                title=clean_cut(prod.title, 90),
                category="รีวิวสินค้า ShopKoom",
                summary=clean_cut(prod.summary, 200),
                bullets=[clean_cut(prod.summary, 95), "เช็กสเปกและข้อจำกัดก่อนตัดสินใจซื้อ", "ดูลิงก์สินค้าและเทียบราคาในคอมเมนต์แรก"],
                caption=f"🐾 เจ้าคุ้มพาเช็ก: {clean_cut(prod.title, 80)}{price_msg}\n\n{clean_cut(prod.summary, 160)}\n\n👇 กดดูรีวิวเต็มและเช็กราคาล่าสุดได้ที่ลิงก์ในคอมเมนต์แรกเลยครับ!\n\n#ShopKoom #รีวิวสินค้า #ช้อปคุ้ม",
                hashtags=["#ShopKoom", "#รีวิวสินค้า", "#ช้อปคุ้ม"],
                source_url=prod.url,
                beats=[
                    ShopKoomBeat("hook", "เจ้าคุ้มรีวิว", clean_cut(prod.title, 65), f"คุ้มค่า น่ามีติดบ้าน!{price_msg}", f"ของดีต้องบอกต่อ! เจ้าคุ้มพามาดู {clean_cut(prod.title, 55)}{price_msg} ครับ"),
                    ShopKoomBeat("spec", "จุดเด่นน่าใช้", "สเปกครบ ใช้งานคุ้ม", clean_cut(prod.summary, 90), clean_cut(prod.summary, 160)),
                    ShopKoomBeat("pros_cons", "เช็กก่อนซื้อ", "เทียบราคาให้คุ้มที่สุด", "ดูรีวิวและเช็กส่วนลดล่าสุดบน ShopKoom", "เช็กเทียบราคาหลายร้านให้ชัวร์ก่อนกดสั่ง จะได้ไม่จ่ายแพงเกินจริงครับ"),
                    ShopKoomBeat("cta", "พิกัดสินค้า", f"กดลิงก์ในคอมเมนต์เลย!{price_msg}", "เช็กราคาวันนี้และโปรลดราคาได้ทันที", f"สนใจเช็กราคาล่าสุด{price_msg} กดลิงก์ในคอมเมนต์แรกได้เลยครับ!"),
                ],
                product_image_url=prod.image_url,
                price_text=prod.price_text,
                source_title=prod.title,
                gallery_image_urls=list(prod.gallery_urls or ([prod.image_url] if prod.image_url else [])),
            )

    for ep in SHOPKOOM_EPISODES:
        norm = re.sub(r"\s+", "", ep["title"].lower())[:28]
        if norm not in posted:
            return _episode_to_post(ep)

    # Rotate by least-recently-used instead of repeating SHOPKOOM_EPISODES[0] forever
    recent_norms = [re.sub(r"\s+", "", t.lower())[:28] for t in (posted_titles or []) if t]
    best_ep = SHOPKOOM_EPISODES[0]
    best_pos = float("inf")
    for ep in SHOPKOOM_EPISODES:
        norm = re.sub(r"\s+", "", ep["title"].lower())[:28]
        # Higher index in recent_norms means more recently posted; pick oldest (or absent)
        last_idx = max((i for i, rn in enumerate(recent_norms) if rn == norm), default=-1)
        if last_idx < best_pos:
            best_pos = last_idx
            best_ep = ep
    return _episode_to_post(best_ep)
