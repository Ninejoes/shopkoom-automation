#!/usr/bin/env python3
"""CLI entrypoint for ShopKoom Facebook Automation."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.pipeline import run_comment_responder_pipeline, run_publish_pipeline


def main() -> None:
    p = argparse.ArgumentParser(description="ShopKoom Facebook Page Automation")
    p.add_argument("--mode", choices=["photo-post", "photo", "reel", "reply-comments"], default="photo-post")
    p.add_argument("--topic", type=str, default=None)
    p.add_argument("--output", "-o", type=Path, default=None)
    p.add_argument("--publish", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    if args.mode == "reply-comments":
        res = run_comment_responder_pipeline(dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    res = run_publish_pipeline(mode=args.mode, topic_prompt=args.topic, output_path=args.output, publish=args.publish)
    print(f"[SHOPKOOM COMPLETE: {res['mode']}] {res['title']} | FB: {res['facebook']} | YT: {res['youtube']}")


if __name__ == "__main__":
    main()
