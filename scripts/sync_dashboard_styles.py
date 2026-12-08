"""Vendor the sibling dashboard's CSS without modifying its worktree."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "pages" / "dashboard" / "source"
FILES = {"selfie-common.css": "styles.css", "bento-theme.css": "bento-theme.css"}


def sync_styles(image_root: Path, *, check: bool = False) -> bool:
    source = image_root / "pages" / "dashboard" / "source"
    manifest = {"source": "astrbot_plugin_selfie_image/pages/dashboard/source", "files": {}}
    for target_name, source_name in FILES.items():
        path = source / source_name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest["files"][target_name] = {"source": source_name, "sha256": digest}
    rendered = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    manifest_path = TARGET / "shared-dashboard.json"
    if check:
        return all((TARGET / name).is_file() and (TARGET / name).read_bytes() == (source / original).read_bytes()
                   for name, original in FILES.items()) and manifest_path.is_file() and manifest_path.read_text(encoding="utf-8") == rendered
    for name, original in FILES.items():
        shutil.copyfile(source / original, TARGET / name)
    manifest_path.write_text(rendered, encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-root", type=Path, default=ROOT.parent / "astrbot_plugin_selfie_image")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if not sync_styles(args.image_root.resolve(), check=args.check):
            print("Shared dashboard styles differ; run scripts/sync_dashboard_styles.py and rebuild", file=sys.stderr)
            return 1
    except OSError as exc:
        print(f"Dashboard style sync failed: {exc}", file=sys.stderr)
        return 1
    print("Shared dashboard styles match" if args.check else "Shared dashboard styles synchronized")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
