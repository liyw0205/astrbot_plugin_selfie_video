import re
import runpy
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
