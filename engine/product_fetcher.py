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


def _fetch_real_product_image(product_url: str, fallback_img: str, timeout: int = 15) -> str:
    """Fetch the real product photo (e.g. SP-xxx.webp or -g1.webp) from the product detail page."""
    try:
        r = requests.get(product_url, timeout=timeout, headers={"User-Agent": "ShopKoomBot/1.0"})
        r.raise_for_status()
        imgs = re.findall(r"(?:https://shopkoom\.online)?(/media/products/[^\"'\\ ]+\.(?:webp|jpg|jpeg|png))", r.text)
        for path in imgs:
            if "-koom-" not in path:
                return f"{BASE_URL}{path}"
    except Exception as exc:
        logger.warning("Failed to fetch detail image for %s: %s", product_url, exc)
    return fallback_img


def pick_product(recent_urls: list[str] | None = None) -> ShopKoomProduct | None:
    """Pick a product from shopkoom.online, preferring items with real /media/products/ images."""
    products = fetch_shopkoom_products()
    if not products:
        return None
    recent = set(recent_urls or [])
    ordered = sorted(products, key=lambda p: ("/media/products/" not in p.image_url, p.url in recent))
    chosen = ordered[0]
    chosen.image_url = _fetch_real_product_image(chosen.url, chosen.image_url)
    return chosen
