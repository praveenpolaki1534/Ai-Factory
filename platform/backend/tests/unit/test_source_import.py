"""Unpacking an imported source archive (13 §2.8, 09 SC-25): what is written, what is left
out, and the limits that hold whatever the archive declares."""

from __future__ import annotations

import zipfile
from collections import Counter
from pathlib import Path

import pytest

from aifp.documents.sniff import ArchiveLimits
from aifp.sources.service import ImportRejectedError, extract


def bundle(path: Path, entries: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, content in entries.items():
            out.writestr(name, content)
    return path


def written(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_a_single_top_folder_is_unwrapped_and_platform_directories_are_left_out(
    tmp_path: Path,
) -> None:
    archive = bundle(
        tmp_path / "a.zip",
        {
            "shop/app/main.py": "x = 1\n",
            "shop/README.md": "# Shop\n",
            "shop/.git/HEAD": "ref: refs/heads/main\n",
            "shop/.GIT/config": "",
            "shop/.ai-factory/RULES.md": "planted\n",
            "shop/docs/": "",
        },
    )
    target = tmp_path / "repo"
    target.mkdir()
    assert extract(archive, target, ArchiveLimits()) == (2, 3)
    assert written(target) == {"app/main.py", "README.md"}


def test_regenerated_directories_and_system_files_are_left_out_at_any_depth(
    tmp_path: Path,
) -> None:
    """A ZIP of a working copy, without a .gitignore (17 §4): installed packages and caches are
    never source; dist/ and vendor/ may be meant, so they stay for the repository's .gitignore."""
    archive = bundle(
        tmp_path / "a.zip",
        {
            "hrms/frontend/src/App.tsx": "export {}\n",
            "hrms/frontend/node_modules/react/index.js": "module.exports = 1\n",
            "hrms/frontend/node_modules/react/package.json": "{}\n",
            "hrms/frontend/.next/cache/x": "",
            "hrms/backend/app/__pycache__/main.cpython-312.pyc": "",
            "hrms/backend/app/main.py": "x = 1\n",
            "hrms/backend/.pytest_cache/v/cache/lastfailed": "{}",
            "hrms/frontend/dist/index.html": "<html></html>\n",
            "hrms/vendor/lib.php": "<?php\n",
            "hrms/.DS_Store": "",
            "hrms/frontend/src/Thumbs.db": "",
        },
    )
    target = tmp_path / "repo"
    target.mkdir()
    left_out: Counter[str] = Counter()
    assert extract(archive, target, ArchiveLimits(), left_out) == (4, 7)
    assert written(target) == {
        "frontend/src/App.tsx",
        "backend/app/main.py",
        "frontend/dist/index.html",
        "vendor/lib.php",
    }
    assert left_out == {
        "node_modules/": 2,
        ".next/": 1,
        "__pycache__/": 1,
        ".pytest_cache/": 1,
        ".DS_Store": 1,
        "Thumbs.db": 1,
    }


def test_several_top_level_entries_are_kept_as_they_are(tmp_path: Path) -> None:
    archive = bundle(tmp_path / "a.zip", {"app/main.py": "x = 1\n", "README.md": "# Shop\n"})
    target = tmp_path / "repo"
    target.mkdir()
    assert extract(archive, target, ArchiveLimits()) == (2, 0)
    assert written(target) == {"app/main.py", "README.md"}
    # One file at the top is not a folder to unwrap.
    lone = bundle(tmp_path / "b.zip", {"main.py": "x = 1\n"})
    other = tmp_path / "other"
    other.mkdir()
    assert extract(lone, other, ArchiveLimits()) == (1, 0)
    assert written(other) == {"main.py"}


@pytest.mark.parametrize("name", ["../escape.py", "a/../../escape.py", "/etc/passwd", "C:/x.py"])
def test_unsafe_entry_paths_are_refused_again_at_import(tmp_path: Path, name: str) -> None:
    archive = bundle(tmp_path / "a.zip", {name: "x = 1\n", "ok.py": "y = 2\n"})
    target = tmp_path / "repo"
    target.mkdir()
    with pytest.raises(ImportRejectedError, match="unsafe entry path"):
        extract(archive, target, ArchiveLimits())
    assert not (tmp_path / "escape.py").exists()


def test_the_unpacked_size_is_counted_not_trusted(tmp_path: Path) -> None:
    archive = bundle(tmp_path / "a.zip", {"big.txt": "x" * 5000, "small.txt": "y"})
    target = tmp_path / "repo"
    target.mkdir()
    with pytest.raises(ImportRejectedError, match="larger than allowed"):
        extract(archive, target, ArchiveLimits(max_uncompressed=1000))
    with pytest.raises(ImportRejectedError, match="too many entries"):
        extract(archive, target, ArchiveLimits(max_entries=1))
