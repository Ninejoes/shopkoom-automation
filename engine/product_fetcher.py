"""Fetch real products and review images from https://shopkoom.online/."""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass

import requests

logger = logging.getLogger(__name__)
BASE_URL = "https://shopkoom.online"


@dataclass
class ShopKoomProduct:
    url: str
    title: str
    summary: str
    image_url: str
    price_text: str = ""


def fetch_shopkoom_products(timeout: int = 20) -> list[ShopKoomProduct]:
    """Scrape product cards from https://shopkoom.online/."""
    try:
        resp = requests.get(BASE_URL, timeout=timeout, headers={"User-Agent": "ShopKoomBot/1.0"})
        resp.raise_for_status()
        body = resp.text
    except Exception as exc:
        logger.warning("Failed to fetch %s: %s", BASE_URL, exc)
        return []

    articles = re.findall(r"<article[^>]*>(.*?)</article>", body, flags=re.DOTALL)
    products: list[ShopKoomProduct] = []
    seen_urls: set[str] = set()
    for art in articles:
        href_m = re.search(r'href="(/product/[^"]+)"', art)
        title_m = re.search(r"<h3[^>]*>.*?<a[^>]*>(.*?)</a>.*?</h3>", art, flags=re.DOTALL)
        if not (href_m and title_m):
            continue
        url = f"{BASE_URL}{href_m.group(1)}"
        if url in seen_urls:
            continue
        seen_urls.add(url)
        title = html.unescape(re.sub(r"<[^>]+>", "", title_m.group(1))).strip()
        p_m = re.search(r"<p[^>]*>(.*?)</p>", art, flags=re.DOTALL)
        summary = html.unescape(re.sub(r"<[^>]+>", "", p_m.group(1))).strip() if p_m else title
        img_m = re.search(r'<img[^>]+src="([^"]+)"', art)
        img_src = img_m.group(1) if img_m else ""
        if img_src.startswith("/"):
            img_src = f"{BASE_URL}{img_src}"
        products.append(ShopKoomProduct(url=url, title=title, summary=summary, image_url=img_src))
    return products


def _fetch_product_details(product_url: str, fallback_img: str, timeout: int = 15) -> tuple[str, str]:
    """Fetch the real main product photo and lowest offer price from this product's own JSON."""
    img_url = fallback_img
    price_text = ""
    try:
        r = requests.get(product_url, timeout=timeout, headers={"User-Agent": "ShopKoomBot/1.0"})
        r.raise_for_status()
        raw = r.text.replace('\\"', '"')
        # Match this product's own local_image & offers block (before any related-products list)
        m = re.search(r'"local_image":"(/media/products/[^"]+)".*?"offers":\[(.*?)\]', raw, flags=re.DOTALL)
        if m:
            if "-koom-" not in m.group(1):
                img_url = f"{BASE_URL}{m.group(1)}"
            prices = [int(float(x)) for x in re.findall(r'"price_thb":\s*([0-9]+(?:\.[0-9]+)?)', m.group(2)) if float(x) >= 20]
            if prices:
                price_text = f"฿{min(prices):,}"
        if img_url == fallback_img:
            imgs = re.findall(r"(/media/products/[^\"'\\ ]+\.(?:webp|jpg|jpeg|png))", raw)
            for path in imgs:
                if "-koom-" not in path and "-g" not in path:
                    img_url = f"{BASE_URL}{path}"
                    break
    except Exception as exc:
        logger.warning("Failed to fetch detail for %s: %s", product_url, exc)
    return img_url, price_text


def pick_product(recent_urls: list[str] | None = None, recent_titles: list[str] | None = None) -> ShopKoomProduct | None:
    """Pick a product from shopkoom.online, skipping any posted in the last 30 days."""
    products = fetch_shopkoom_products()
    if not products:
        return None
    recent_u = set(recent_urls or [])
    recent_t = {re.sub(r"\s+", "", t.lower())[:28] for t in (recent_titles or []) if t}
    fresh = [p for p in products if p.url not in recent_u and re.sub(r"\s+", "", p.title.lower())[:28] not in recent_t]
    pool = fresh or products
    ordered = sorted(pool, key=lambda p: "/media/products/" not in p.image_url)
    chosen = ordered[0]
    chosen.image_url, chosen.price_text = _fetch_product_details(chosen.url, chosen.image_url)
    return chosen
