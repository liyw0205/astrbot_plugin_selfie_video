import base64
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
                assert attrs.get("width") == attrs.get("height") == "36"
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
