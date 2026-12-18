import base64
import hashlib
import json
import re
import runpy
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_generated_page_matches_editable_sources():
    builder = runpy.run_path(str(ROOT / "scripts" / "build_dashboard.py"))
    assert builder["build_dashboard_page"](check=True)


def test_dashboard_is_self_contained_and_has_unique_control_ids():
    html = (ROOT / "pages" / "dashboard" / "index.html").read_text(encoding="utf-8")
    markup = re.sub(r"<script>[\s\S]*?</script>", "", html)
    ids = re.findall(r'\bid="([^"\n]+)"', markup)
    assert len(ids) == len(set(ids))
    assert not re.search(r'<(?:script|link)[^>]+(?:src|href)="https?://', html)
    for control in ("generation-form", "channel-model-rows", "keyframe-fields", "reference-fields", "selectPickerModal", "bentoMobileMenu"):
        assert control in ids


def test_dashboard_embeds_bundled_logo_for_every_brand_and_favicon():
    logo = (ROOT / "logo.png").read_bytes()
    assert logo.startswith(b"\x89PNG\r\n\x1a\n")
    assets = []

    class AssetsParser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "img" and "header-logo" in attrs.get("class", "").split():
                assert attrs.get("width") == attrs.get("height")
                assert attrs.get("width") in {"34", "36"}
                assets.append(attrs["src"])
            elif tag == "link" and attrs.get("rel") == "icon":
                assets.append(attrs["href"])

    parser = AssetsParser()
    parser.feed((ROOT / "pages" / "dashboard" / "index.html").read_text(encoding="utf-8"))
    assert len(assets) == 4
    for asset in assets:
        prefix, data = asset.split(",", 1)
        assert prefix == "data:image/png;base64"
        assert base64.b64decode(data, validate=True) == logo


def test_readme_links_current_changelog_and_logo():
    version = runpy.run_path(str(ROOT / "core" / "constants.py"))["PLUGIN_VERSION"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"## {version} -" in changelog
    assert "](CHANGELOG.md)" in readme
    assert 'src="logo.png"' in readme


def test_shared_dashboard_styles_match_the_synced_manifest():
    source = ROOT / "pages" / "dashboard" / "source"
    manifest = json.loads((source / "shared-dashboard.json").read_text(encoding="utf-8"))
    assert set(manifest["files"]) == {"selfie-common.css", "bento-theme.css"}
    for name, entry in manifest["files"].items():
        assert hashlib.sha256((source / name).read_bytes()).hexdigest() == entry["sha256"]
    template = (ROOT / "pages" / "dashboard" / "index.source.html").read_text(encoding="utf-8")
    assert template.index("dashboard-source: selfie-common.css") < template.index("dashboard-source: bento-theme.css") < template.index("dashboard-source: styles.css")


def test_shared_style_sync_is_read_only_and_detects_changed_copies(tmp_path, monkeypatch):
    sync = runpy.run_path(str(ROOT / "scripts" / "sync_dashboard_styles.py"))["sync_styles"]
    image = tmp_path / "image"
    source = image / "pages" / "dashboard" / "source"
    source.mkdir(parents=True)
    originals = {"styles.css": b"body { color: black; }\n", "bento-theme.css": b":root { --primary: blue; }\n"}
    for name, content in originals.items():
        (source / name).write_bytes(content)
    target = tmp_path / "video"
    target.mkdir()
    monkeypatch.setitem(sync.__globals__, "TARGET", target)
    assert not sync(image, check=True)
    assert sync(image)
    assert sync(image, check=True)
    manifest = (target / "shared-dashboard.json").read_bytes()
    (target / "selfie-common.css").write_bytes(b"changed")
    assert not sync(image, check=True)
    assert (target / "selfie-common.css").read_bytes() == b"changed"
    assert (target / "shared-dashboard.json").read_bytes() == manifest
    assert sync(image)
    (target / "shared-dashboard.json").write_text("{}", encoding="utf-8")
    assert not sync(image, check=True)
    assert all((source / name).read_bytes() == content for name, content in originals.items())


def test_video_uses_shared_shell_filters_and_modal_layout():
    template = (ROOT / "pages" / "dashboard" / "index.source.html").read_text(encoding="utf-8")
    assert 'id="dashboardSidebar"' in template
    assert 'id="pageNav"' in template
    assert 'class="generation-layout"' not in template
    assert 'class="dashboard-filter-grid"' in template
    assert 'class="video-generation-layout"' in template
    assert 'class="health-header"' in template
    assert template.count('class="bento-tile"') == 6
    assert 'class="modal-body' in template
    assert 'class="modal-footer' in template
    assert 'class="settings-grid"' not in template
