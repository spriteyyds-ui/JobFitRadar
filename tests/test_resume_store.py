import json
import logging
from pathlib import Path

from crawler.resume_store import prepare_raw_pages


def _write_page(raw_pages: Path, meta: dict) -> None:
    raw_pages.mkdir(parents=True)
    (raw_pages / "page_0001.json").write_text(
        json.dumps({"_crawler": meta, "response": {"code": 0}}),
        encoding="utf-8",
    )


def test_same_source_resume_pages_are_kept(tmp_path: Path):
    raw_pages = tmp_path / "raw_pages"
    expected = {"host": "same.jobs.feishu.cn", "website_path": "campus"}
    _write_page(raw_pages, expected)

    archived = prepare_raw_pages(
        raw_pages, expected, logger=logging.getLogger("test")
    )

    assert archived is None
    assert (raw_pages / "page_0001.json").exists()


def test_different_source_resume_pages_are_archived(tmp_path: Path):
    raw_pages = tmp_path / "raw_pages"
    _write_page(
        raw_pages,
        {"host": "old.jobs.feishu.cn", "website_path": "302677"},
    )

    archived = prepare_raw_pages(
        raw_pages,
        {"host": "new.jobs.feishu.cn", "website_path": "campus"},
        logger=logging.getLogger("test"),
    )

    assert archived is not None
    assert archived.parent == tmp_path / "raw_pages_archive"
    assert (archived / "page_0001.json").exists()
    assert not raw_pages.exists()
