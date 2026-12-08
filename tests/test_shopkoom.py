"""Unit tests for ShopKoom automation."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from engine.content_writer import select_next_shopkoom_post
from engine.fb_publisher import post_first_comment
from engine.pipeline import run_publish_pipeline


class ShopKoomTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
