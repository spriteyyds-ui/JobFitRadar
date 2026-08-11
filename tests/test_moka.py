from parsers import moka


def test_moka_preserves_campus_project_fields(monkeypatch):
    monkeypatch.setattr(
        moka,
        "_call",
        lambda *_args: {
            "data": {
                "jobs": [
                    {
                        "id": "moka-1",
                        "title": "感知算法工程师",
                        "hireMode": 2,
                        "showIsCampus": True,
                        "projectFolder": {
                            "id": 100120267,
                            "name": "2027年秋招",
                        },
                    }
                ]
            }
        },
    )

    jobs = moka.fetch("deeproute", "6488", "元戎启行", pages=1)
    assert jobs[0]["projectName"] == "2027年秋招"
    assert jobs[0]["projectFolder"]["id"] == 100120267
    assert jobs[0]["hireMode"] == 2
