import urllib.error

from parsers import beisen


def test_beisen_fetches_social_campus_and_intern_channels(monkeypatch):
    calls = []

    def fake_call(slug, keyword, page, size, category):
        calls.append((slug, page, category))
        labels = {"1": "社会招聘", "2": "校园招聘", "3": "实习招聘"}
        return {
            "Count": 1,
            "Data": [
                {
                    "JobAdId": f"job-{category}",
                    "JobAdName": f"{labels[category]}岗位",
                    "Category": labels[category],
                    "Duty": "岗位职责",
                    "Require": "任职要求",
                    "LocNames": ["北京"],
                }
            ],
        }

    monkeypatch.setattr(beisen, "_call", fake_call)
    jobs = beisen.fetch("demo", "示例公司", pages=3, limit=10)

    assert [call[2] for call in calls] == ["1", "2", "3"]
    assert [job["id"] for job in jobs] == ["job-1", "job-2", "job-3"]
    assert jobs[1]["requirement"] == "任职要求"
    assert jobs[1]["_source_scope"] == "campus"


def test_beisen_retries_transient_page_and_requires_channel_count(monkeypatch):
    attempts = {1: 0}

    def fake_call(slug, keyword, page, size, category):
        if page == 1:
            attempts[1] += 1
            if attempts[1] == 1:
                raise TimeoutError("temporary")
        if page > 1:
            return {"Count": 2, "Data": []}
        return {
            "Count": 2,
            "Data": [
                {
                    "JobAdId": f"campus-{page}",
                    "JobAdName": f"校招岗位 {page}",
                    "Category": "校园招聘",
                }
            ],
        }

    monkeypatch.setattr(beisen, "_call", fake_call)
    monkeypatch.setattr(beisen.time, "sleep", lambda _: None)
    jobs = beisen.fetch(
        "demo",
        "示例公司",
        pages=3,
        limit=1,
        categories=("2",),
    )
    assert [job["id"] for job in jobs] == ["campus-0", "campus-1"]
    assert attempts[1] == 2


def test_beisen_failure_keeps_network_root_cause(monkeypatch):
    def denied(*_args):
        raise urllib.error.URLError(
            PermissionError(13, "socket access denied", None, 10013, None)
        )

    monkeypatch.setattr(beisen, "_call", denied)
    monkeypatch.setattr(beisen.time, "sleep", lambda _: None)

    try:
        beisen.fetch("demo", "示例公司", pages=1, categories=("2",))
    except RuntimeError as exc:
        message = str(exc)
    else:
        raise AssertionError("网络失败应当中止采集")

    assert "URLError" in message
    assert "10013" in message
