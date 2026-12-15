"""Fetch real products and review images from https://shopkoom.online/."""
from __future__ import annotations

import html
import logging
import random
import re
from dataclasses import dataclass

import requests

from engine.history_store import extract_product_key

logger = logging.getLogger(__name__)
BASE_URL = "https://shopkoom.online"
_HEADERS = {"User-Agent": "ShopKoomBot/1.0"}


@dataclass
class ShopKoomProduct:
    url: str
    title: str
    summary: str
    image_url: str
    price_text: str = ""


def _parse_article_cards(body: str) -> list[ShopKoomProduct]:
    """Extract product cards from homepage, /products, /deals, or /reviews HTML."""
    articles = re.findall(r"<article[^>]*>(.*?)</article>", body, flags=re.DOTALL)
    products: list[ShopKoomProduct] = []
    seen_keys: set[str] = set()
    for art in articles:
        href_m = re.search(r'href="(/product/[^"]+)"', art)
        title_m = re.search(r"<h3[^>]*>(.*?)</h3>", art, flags=re.DOTALL)
        if not (href_m and title_m):
            continue
        url = f"{BASE_URL}{href_m.group(1)}"
        key = extract_product_key(url) or url
        if key in seen_keys:
            continue
        seen_keys.add(key)
        title = html.unescape(re.sub(r"<[^>]+>", "", title_m.group(1))).strip()
        if not title:
            continue
        p_m = re.search(r"<p[^>]*>(.*?)</p>", art, flags=re.DOTALL)
        summary = html.unescape(re.sub(r"<[^>]+>", "", p_m.group(1))).strip() if p_m else title
        img_m = re.search(r'<img[^>]+src="([^"]+)"', art)
        img_src = img_m.group(1) if img_m else ""
        if img_src.startswith("/"):
            img_src = f"{BASE_URL}{img_src}"
        products.append(ShopKoomProduct(url=url, title=title, summary=summary, image_url=img_src))
    return products


def _listing_paths(max_random_pages: int = 3) -> list[str]:
    """Build diverse listing paths across deals, reviews, paginated catalog, and homepage."""
    rand_pages = random.sample(range(2, 81), k=min(max_random_pages, 10))
    return ["/deals", "/reviews", "/products?page=1", *(f"/products?page={p}" for p in rand_pages), "/"]


def fetch_shopkoom_products(timeout: int = 20, max_pages: int = 3) -> list[ShopKoomProduct]:
    """Scrape product cards across ShopKoom listings (deals, reviews, paginated catalog, homepage)."""
    products: list[ShopKoomProduct] = []
    seen_keys: set[str] = set()
    for path in _listing_paths(max_random_pages=max_pages):
        target = f"{BASE_URL}{path}"
        try:
            resp = requests.get(target, timeout=timeout, headers=_HEADERS)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("Failed to fetch %s: %s", target, exc)
            continue
        for item in _parse_article_cards(resp.text):
            key = extract_product_key(item.url) or item.url
            if key in seen_keys:
                continue
            seen_keys.add(key)
            products.append(item)
    return products


def _fetch_product_page(product_url: str, timeout: int = 15) -> ShopKoomProduct | None:
    """Fetch full product metadata (title, summary, real image, lowest THB offer) from a product page."""
    try:
        r = requests.get(product_url, timeout=timeout, headers=_HEADERS)
        r.raise_for_status()
        raw_html = r.text
    except Exception as exc:
        logger.warning("Failed to fetch product page %s: %s", product_url, exc)
        return None

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", raw_html, flags=re.DOTALL)
    title_m = re.search(r"<title>(.*?)</title>", raw_html, flags=re.DOTALL)
    raw_title = h1_m.group(1) if h1_m else (title_m.group(1) if title_m else "")
    title = html.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
    title = re.sub(r"^รีวิว\s+", "", title)
    title = re.sub(r"\s*\|\s*ShopKoom\s*$", "", title).strip()
    if not title:
        return None

    desc_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', raw_html)
    summary = html.unescape(desc_m.group(1)).strip() if desc_m else title
    img_url, price_text = _extract_image_and_price(raw_html, fallback_img="")
    return ShopKoomProduct(url=product_url, title=title, summary=summary or title, image_url=img_url, price_text=price_text)


def _extract_image_and_price(raw_html: str, fallback_img: str) -> tuple[str, str]:
    raw = raw_html.replace('\\"', '"')
    img_url = fallback_img
    price_text = ""
    m = re.search(r'"local_image":"(/media/products/[^"]+)".*?"offers":\[(.*?)\]', raw, flags=re.DOTALL)
    if m:
        if "-koom-" not in m.group(1):
            img_url = f"{BASE_URL}{m.group(1)}"
        prices = [int(float(x)) for x in re.findall(r'"price_thb":\s*([0-9]+(?:\.[0-9]+)?)', m.group(2)) if float(x) >= 20]
        if prices:
            price_text = f"฿{min(prices):,}"
    if not img_url or img_url == fallback_img:
        imgs = re.findall(r"(/media/products/[^\"'\\ ]+\.(?:webp|jpg|jpeg|png))", raw)
        for path in imgs:
            if "-koom-" not in path and "-g" not in path:
                img_url = f"{BASE_URL}{path}"
                break
    return img_url, price_text


def _fetch_product_details(product_url: str, fallback_img: str, timeout: int = 15) -> tuple[str, str]:
    """Fetch the real main product photo and lowest offer price from this product's own JSON."""
    try:
        r = requests.get(product_url, timeout=timeout, headers=_HEADERS)
        r.raise_for_status()
        return _extract_image_and_price(r.text, fallback_img=fallback_img)
    except Exception as exc:
        logger.warning("Failed to fetch detail for %s: %s", product_url, exc)
        return fallback_img, ""


def _fetch_sitemap_fresh_products(blocked_keys: set[str], blocked_urls: set[str], blocked_titles: set[str], limit: int = 12, timeout: int = 20) -> list[ShopKoomProduct]:
    """Fallback to /sitemap.xml (5,000+ catalog URLs) when sampled listing pages are already exhausted."""
    try:
        resp = requests.get(f"{BASE_URL}/sitemap.xml", timeout=timeout, headers=_HEADERS)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("Failed to fetch sitemap.xml: %s", exc)
        return []
    urls = re.findall(r"<loc>(https://shopkoom\.online/product/[^<]+)</loc>", resp.text)
    fresh_urls = [
        u for u in urls
        if u not in blocked_urls and (extract_product_key(u) or u) not in blocked_keys
    ]
    if not fresh_urls:
        return []
    sample = random.sample(fresh_urls, k=min(limit, len(fresh_urls)))
    out: list[ShopKoomProduct] = []
    for url in sample:
        prod = _fetch_product_page(url, timeout=12)
        if prod and _norm_title(prod.title) not in blocked_titles and prod.image_url and "-koom-" not in prod.image_url:
            out.append(prod)
    return out


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", "", (title or "").lower())[:28]


def pick_product(recent_urls: list[str] | None = None, recent_titles: list[str] | None = None) -> ShopKoomProduct | None:
    """Pick a fresh product from shopkoom.online, strictly skipping any posted in the last 30 days."""
    blocked_urls = {u.strip() for u in (recent_urls or []) if u and u.strip()}
    blocked_keys = {k for k in (extract_product_key(u) for u in blocked_urls) if k}
    recent_t = {_norm_title(t) for t in (recent_titles or []) if t}

    def is_fresh(p: ShopKoomProduct) -> bool:
        key = extract_product_key(p.url)
        return (
            p.url not in blocked_urls
            and (not key or key not in blocked_keys)
            and _norm_title(p.title) not in recent_t
        )

    products = fetch_shopkoom_products()
    fresh = [p for p in products if is_fresh(p)]
    if not fresh:
        fresh = _fetch_sitemap_fresh_products(blocked_keys, blocked_urls, recent_t)

    pool = fresh or products
    if not pool:
        return None

    with_real_img = [p for p in pool if "/media/products/" in p.image_url and "-koom-" not in p.image_url]
    candidates = list(with_real_img or pool)
    random.shuffle(candidates)

    best_fallback: ShopKoomProduct | None = None
    for cand in candidates[:8]:
        if not cand.price_text:
            cand.image_url, cand.price_text = _fetch_product_details(cand.url, cand.image_url)
        has_img = bool(cand.image_url and "-koom-" not in cand.image_url)
        if has_img and cand.price_text:
            return cand
        if has_img and best_fallback is None:
            best_fallback = cand
    return best_fallback or candidates[0]
