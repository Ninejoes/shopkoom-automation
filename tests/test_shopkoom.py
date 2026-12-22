"""Unit tests for ShopKoom automation."""
from __future__ import annotations

import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from engine.content_writer import select_next_shopkoom_post
from engine.fb_publisher import post_first_comment
from engine.history_store import extract_product_key
from engine.media_renderer import _clean_kanit_text, render_shopkoom_photo_card
from engine.pipeline import run_publish_pipeline
from engine.product_fetcher import ShopKoomProduct, _is_valid_image_bytes, _parse_article_cards, pick_product


class ShopKoomTests(unittest.TestCase):
    def test_extract_product_key_handles_slug_renames(self) -> None:
        a = extract_product_key("https://shopkoom.online/product/shopee-item-sp-9326843")
        b = extract_product_key("https://shopkoom.online/product/alpine-damping-sheet-ktx-dn1-820-460-sp-9326843")
        c = extract_product_key("https://shopkoom.online/product/sp-22845018236")
        self.assertEqual(a, "sp-9326843")
        self.assertEqual(a, b)
        self.assertEqual(c, "sp-22845018236")

    def test_parse_article_cards_supports_catalog_and_homepage_markup(self) -> None:
        html_doc = """
        <article><a href="/product/foo-sp-111"><img src="/media/products/SP-111.webp"><h3>สินค้า A</h3><p>คำอธิบาย A</p></a></article>
        <article><a href="/product/bar-sk-222"><img src="/media/products/SK-222.webp"></a><h3><a href="/product/bar-sk-222">สินค้า B</a></h3><p>คำอธิบาย B</p></article>
        """
        cards = _parse_article_cards(html_doc)
        self.assertEqual([c.title for c in cards], ["สินค้า A", "สินค้า B"])
        self.assertEqual([c.url for c in cards], ["https://shopkoom.online/product/foo-sp-111", "https://shopkoom.online/product/bar-sk-222"])

    def test_pick_product_skips_canonical_id_even_if_slug_changes(self) -> None:
        fake_list = [
            ShopKoomProduct("https://shopkoom.online/product/new-slug-sp-9326843", "แผ่นแดมป์ใหม่", "desc", "https://shopkoom.online/media/products/SP-9326843.webp", "฿299"),
            ShopKoomProduct("https://shopkoom.online/product/fresh-item-sp-555555", "ของดีชิ้นใหม่", "desc", "https://shopkoom.online/media/products/SP-555555.webp", "฿199"),
        ]
        with patch("engine.product_fetcher.fetch_shopkoom_products", return_value=fake_list), patch("engine.product_fetcher._is_valid_product_image", return_value=True):
            picked = pick_product(recent_urls=["https://shopkoom.online/product/shopee-item-sp-9326843"])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.url, "https://shopkoom.online/product/fresh-item-sp-555555")

    def test_pick_product_rejects_placeholder_dot_images(self) -> None:
        fake_list = [
            ShopKoomProduct("https://shopkoom.online/product/dot-item-sp-111", "สินค้ารูปจุด", "desc", "https://shopkoom.online/media/products/DOT.webp", "฿95"),
            ShopKoomProduct("https://shopkoom.online/product/real-item-sp-222", "สินค้าจริง", "desc", "https://shopkoom.online/media/products/REAL.webp", "฿199"),
        ]
        with (
            patch("engine.product_fetcher.fetch_shopkoom_products", return_value=fake_list),
            patch("engine.product_fetcher._is_valid_product_image", side_effect=lambda u: "REAL" in u),
        ):
            picked = pick_product()
        self.assertIsNotNone(picked)
        self.assertEqual(picked.url, "https://shopkoom.online/product/real-item-sp-222")

    def test_is_valid_image_bytes_rejects_tiny_and_corrupt(self) -> None:
        self.assertFalse(_is_valid_image_bytes(b"tiny"))
        buf = BytesIO()
        Image.effect_noise((600, 600), 50).convert("RGB").save(buf, format="PNG")
        self.assertTrue(_is_valid_image_bytes(buf.getvalue()))

    def test_photo_card_creates_missing_output_dir_and_fetches_product_image(self) -> None:
        buf = BytesIO()
        Image.new("RGBA", (300, 300), (20, 120, 220, 255)).save(buf, format="PNG")
        fake_resp = MagicMock(status_code=200, content=buf.getvalue())
        fake_resp.raise_for_status.return_value = None
        with tempfile.TemporaryDirectory() as tmp:
            nested_out = Path(tmp) / "new_outputs_dir" / "card.png"
            from engine.content_writer import ShopKoomBeat, ShopKoomPost
            post = ShopKoomPost("【New】หูฟังรุ่นใหม่", "รีวิว", "สรุป", ["ข้อดี"], "แคปชัน", ["#ShopKoom"], "https://shopkoom.online/x", [ShopKoomBeat("hook", "t", "h", "b", "s")], product_image_url="https://shopkoom.online/media/products/X.webp", price_text="฿299")
            with patch("engine.media_renderer.requests.get", return_value=fake_resp):
                render_shopkoom_photo_card(post=post, fonts_dir=Path("assets/fonts"), output_path=nested_out)
            self.assertTrue(nested_out.is_file())
            self.assertEqual(_clean_kanit_text("【New】ทดสอบ"), "[New]ทดสอบ")
    def test_caption_has_no_url_and_max_5_hashtags(self) -> None:
        post = select_next_shopkoom_post()
        self.assertLessEqual(len(post.hashtags), 5)
        self.assertNotIn("http", post.caption.lower())
        self.assertIn("คอมเมนต์แรก", post.caption)

    def test_photo_card_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sk.png"
            with patch.dict(os.environ, {}, clear=True):
                res = run_publish_pipeline(mode="photo-post", output_path=out, publish=False, history_path=Path(tmp) / "h.json")
            self.assertTrue(out.is_file() and out.stat().st_size > 20_000)
            with Image.open(out) as im:
                self.assertEqual(im.size, (1080, 1350))
            self.assertEqual(res["facebook"], "render_only")

    def test_first_comment_posts_link(self) -> None:
        ok = MagicMock(ok=True, status_code=200)
        ok.json.return_value = {"id": "c1"}
        with patch("engine.fb_publisher.requests.post", return_value=ok) as mp:
            cid = post_first_comment("https://www.facebook.com/999", "tok", "https://shopkoom.online")
        self.assertEqual(cid, "c1")
        self.assertIn("https://shopkoom.online", mp.call_args.kwargs["data"]["message"])

    def test_extract_product_media_never_mixes_related_products(self) -> None:
        from engine.product_fetcher import _extract_product_media

        # Real ShopKoom Next.js HTML mixes main product + related products' /media/products/ images
        fake_html = (
            '{"local_image":"/media/products/LZ-5517491894.webp",'
            '"images":["/media/products/LZ-5517491894-g1.webp","/media/products/LZ-5517491894-g2.webp"],'
            '"offers":[{"price_thb":4049}]}'
            '{"local_image":"/media/products/SP-28523527594.webp","offers":[{"price_thb":199}]}'
            '{"local_image":"/media/products/SP-29435515436.webp","offers":[{"price_thb":299}]}'
            '/media/products/LZ-5517491894-koom-review.webp'
        )
        img, price, gallery = _extract_product_media(fake_html, fallback_img="")
        self.assertEqual(img, "https://shopkoom.online/media/products/LZ-5517491894.webp")
        self.assertEqual(price, "฿4,049")
        self.assertEqual(
            gallery,
            [
                "https://shopkoom.online/media/products/LZ-5517491894.webp",
                "https://shopkoom.online/media/products/LZ-5517491894-g1.webp",
                "https://shopkoom.online/media/products/LZ-5517491894-g2.webp",
            ],
        )

        # Single-photo product must NOT pull in any unrelated related-product photos
        single_html = (
            '{"local_image":"/media/products/SP-411929.webp","offers":[{"price_thb":189}]}'
            '{"local_image":"/media/products/SP-26876165547.webp","offers":[{"price_thb":99}]}'
            '{"local_image":"/media/products/SP-27583603531.webp","offers":[{"price_thb":299}]}'
        )
        img2, price2, gallery2 = _extract_product_media(single_html, fallback_img="")
        self.assertEqual(img2, "https://shopkoom.online/media/products/SP-411929.webp")
        self.assertEqual(price2, "฿189")
        self.assertEqual(gallery2, ["https://shopkoom.online/media/products/SP-411929.webp"])


if __name__ == "__main__":
    unittest.main()
