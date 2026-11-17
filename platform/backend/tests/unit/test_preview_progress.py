"""The build-progress overlay written into a preview of a run that is still building."""

import json
from pathlib import Path

from aifp.preview.progress import OVERLAY_DIR, OVERLAY_FILE, TAG, inject

PROGRESS = {
    "run_no": 3,
    "done": 24,
    "total": 45,
    "items": [{"title": "Courses </script> page", "area": "Frontend", "active": True}],
    "more": 0,
}


def test_the_overlay_is_loaded_once_and_carries_the_progress(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<html><body><div id=root></div></body></html>")
    assert inject(tmp_path, PROGRESS)
    assert inject(tmp_path, PROGRESS)  # a second start does not add a second tag
    html = (tmp_path / "index.html").read_text()
    assert html.count(TAG) == 1
    assert html.index(TAG) < html.index("</body>")
    script = (tmp_path / "public" / OVERLAY_DIR / OVERLAY_FILE).read_text()
    assert "__DATA__" not in script
    assert "</script>" not in script  # a title cannot end the page's script element
    start = script.index("const P = ") + len("const P = ")
    data = json.loads(script[start : script.index(";\n", start)].replace(r"<\/", "</"))
    assert data == PROGRESS


def test_a_frontend_without_index_html_gets_no_overlay(tmp_path: Path) -> None:
    assert not inject(tmp_path, PROGRESS)
    assert not (tmp_path / "public").exists()
