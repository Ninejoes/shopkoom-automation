"""Fetch real products and review images from https://shopkoom.online/."""
from __future__ import annotations

import hashlib
import html
import logging
import random
import re
from dataclasses import dataclass, field
from io import BytesIO

import requests
from PIL import Image

from engine.history_store import extract_product_key

logger = logging.getLogger(__name__)
BASE_URL = "https://shopkoom.online"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 ShopKoomBot/1.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en;q=0.8",
}
_MIN_IMAGE_BYTES = 9000
_PLACEHOLDER_SHA256S = {
    # Generic 6,368-byte ShopKoom placeholder icon (peach square + orange border + dark circle dot)
    "8dd1405b670aad6be8437aa6ecced7bbbc7c98f559cbcb6674618b923b6ba989",
}


@dataclass
class ShopKoomProduct:
    url: str
    title: str
    summary: str
    image_url: str
    price_text: str = ""
    gallery_urls: list[str] = field(default_factory=list)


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


def _is_valid_image_bytes(content: bytes) -> bool:
    """Reject empty, undersized, corrupted, or known placeholder dot graphics."""
    if not content or len(content) < _MIN_IMAGE_BYTES:
        return False
    if hashlib.sha256(content).hexdigest() in _PLACEHOLDER_SHA256S:
        return False
    try:
        with Image.open(BytesIO(content)) as im:
            w, h = im.size
            return w >= 200 and h >= 200
    except Exception:
        return False


def _is_valid_product_image(image_url: str, timeout: int = 10) -> bool:
    """Download and verify that image_url is a real product photo, not a placeholder dot icon."""
    if not (image_url and image_url.startswith("http")) or "-koom-" in image_url:
        return False
    try:
        r = requests.get(image_url, timeout=timeout, headers=_HEADERS)
        r.raise_for_status()
        return _is_valid_image_bytes(r.content)
    except Exception as exc:
        logger.warning("Invalid/unreachable product image %s: %s", image_url, exc)
        return False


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
    img_url, price_text, gallery_urls = _extract_product_media(raw_html, fallback_img="")
    return ShopKoomProduct(
        url=product_url,
        title=title,
        summary=summary or title,
        image_url=img_url,
        price_text=price_text,
        gallery_urls=gallery_urls,
    )


def _extract_media_stem(path_or_url: str) -> str:
    """Return canonical product media stem (e.g. 'LZ-5517491894' from '/media/products/LZ-5517491894-g1.webp')."""
    m = re.search(r"/media/products/([A-Za-z]+-\d+)(?:-g\d+)?\.(?:webp|jpg|jpeg|png)", path_or_url or "")
    if m:
        return m.group(1)
    m2 = re.search(r"/media/products/([^/?#\"'\\]+?)(?:-g\d+)?\.(?:webp|jpg|jpeg|png)", path_or_url or "")
    if m2 and "-koom-" not in m2.group(1):
        return m2.group(1)
    return ""


def _extract_product_media(raw_html: str, fallback_img: str) -> tuple[str, str, list[str]]:
    raw = raw_html.replace('\\"', '"')
    img_url = fallback_img
    price_text = ""
    gallery: list[str] = []
    owner_stem = ""

    def _add_unique(path_or_url: str) -> None:
        if not path_or_url or "-koom-" in path_or_url:
            return
        full = f"{BASE_URL}{path_or_url}" if path_or_url.startswith("/") else path_or_url
        if full not in gallery:
            gallery.append(full)

    # First local_image + offers block belongs strictly to THIS product (later ones are "related products")
    m = re.search(r'"local_image":"(/media/products/[^"]+)".*?"offers":\[(.*?)\]', raw, flags=re.DOTALL)
    if m:
        main_path = m.group(1)
        if "-koom-" not in main_path:
            owner_stem = _extract_media_stem(main_path)
            _add_unique(main_path)
            img_url = f"{BASE_URL}{main_path}"
        prices = [int(float(x)) for x in re.findall(r'"price_thb":\s*([0-9]+(?:\.[0-9]+)?)', m.group(2)) if float(x) >= 20]
        if prices:
            price_text = f"฿{min(prices):,}"

    if not owner_stem and fallback_img and "-koom-" not in fallback_img:
        owner_stem = _extract_media_stem(fallback_img)

    # Strictly keep ONLY this exact product's own image & -gN gallery photos (NEVER related/recommended products!)
    if owner_stem:
        own_pat = re.compile(rf"^/media/products/{re.escape(owner_stem)}(?:-g\d+)?\.(?:webp|jpg|jpeg|png)$")
        for path in re.findall(r"(/media/products/[^\"'\\ ]+\.(?:webp|jpg|jpeg|png))", raw):
            if "-koom-" in path or not own_pat.match(path):
                continue
            _add_unique(path)
            if (not img_url or img_url == fallback_img) and "-g" not in path:
                img_url = f"{BASE_URL}{path}"
            if len(gallery) >= 4:
                break
    elif not img_url and fallback_img and "-koom-" not in fallback_img:
        _add_unique(fallback_img)
        img_url = fallback_img

    if not img_url and gallery:
        img_url = gallery[0]
    return img_url, price_text, gallery[:4]


def _extract_image_and_price(raw_html: str, fallback_img: str) -> tuple[str, str]:
    img_url, price_text, _ = _extract_product_media(raw_html, fallback_img)
    return img_url, price_text


def _fetch_product_details(product_url: str, fallback_img: str, timeout: int = 15) -> tuple[str, str, list[str]]:
    """Fetch the real main product photo, gallery shots, and lowest offer price from this product's own JSON."""
    try:
        r = requests.get(product_url, timeout=timeout, headers=_HEADERS)
        r.raise_for_status()
        return _extract_product_media(r.text, fallback_img=fallback_img)
    except Exception as exc:
        logger.warning("Failed to fetch detail for %s: %s", product_url, exc)
        return fallback_img, "", ([fallback_img] if fallback_img else [])


def _fetch_sitemap_fresh_products(blocked_keys: set[str], blocked_urls: set[str], blocked_titles: set[str], limit: int = 16, timeout: int = 20) -> list[ShopKoomProduct]:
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
        if prod and _norm_title(prod.title) not in blocked_titles and _is_valid_product_image(prod.image_url):
            out.append(prod)
    return out


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", "", (title or "").lower())[:28]


def pick_product(recent_urls: list[str] | None = None, recent_titles: list[str] | None = None) -> ShopKoomProduct | None:
    """Pick a fresh product from shopkoom.online with a verified real product photo, skipping any posted in 30 days."""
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

    def _select_verified(pool: list[ShopKoomProduct]) -> ShopKoomProduct | None:
        with_real_img = [p for p in pool if "/media/products/" in p.image_url and "-koom-" not in p.image_url]
        candidates = list(with_real_img or pool)
        random.shuffle(candidates)
        best_fallback: ShopKoomProduct | None = None
        for cand in candidates[:24]:
            if not cand.price_text or not cand.image_url or not cand.gallery_urls or "-koom-" in cand.image_url:
                cand.image_url, cand.price_text, cand.gallery_urls = _fetch_product_details(cand.url, cand.image_url)
            if not _is_valid_product_image(cand.image_url):
                continue
            if cand.price_text:
                return cand
            if best_fallback is None:
                best_fallback = cand
        return best_fallback

    products = fetch_shopkoom_products()
    fresh = [p for p in products if is_fresh(p)]
    chosen = _select_verified(fresh) if fresh else None
    if chosen is not None:
        return chosen

    sitemap_fresh = _fetch_sitemap_fresh_products(blocked_keys, blocked_urls, recent_t)
    chosen = _select_verified(sitemap_fresh) if sitemap_fresh else None
    if chosen is not None:
        return chosen

    return _select_verified(products)
