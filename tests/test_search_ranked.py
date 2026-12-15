from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException

from mediavpn.search import validate
from test_native_search import execute

PARAMS = {"id": 13, "offset": 0, "limit": 50, "sort": "seeders", "direction": "desc", "minSeeders": 1}


def listing(count=543):
    return [{"engineName": "eztv", "siteUrl": "source-" + str(i % 3), "fileName": f"Synthetic {i:03d}",
             "fileUrl": "magnet:?xt=urn:btih:" + f"{i+1:040x}" + "&tr=hidden",
             "fileSize": 100000-i, "nbSeeders": str(i), "nbLeechers": -1 if i < 10 else i % 4}
            for i in range(count)]


def source(rows):
    def handle(path, body):
        assert path.startswith("search/results?") and not body
        params = parse_qs(urlsplit(path).query)
        start, limit = int(params["offset"][0]), int(params["limit"][0])
        return {"results": rows[start:start+limit], "total": len(rows), "status": "Stopped"}
    return handle


def test_order_before_pagination_keep_original_native_index_and_validate_on_add():
    rows = listing()
    validate("search/ranked", "GET", PARAMS)
    result, calls = execute("search/ranked", PARAMS, source(rows))
    assert len(calls) == 2 and result["total"] == 542 and result["unfiltered"] == 543
    assert [r["index"] for r in result["results"]] == list(range(542, 492, -1))
    first = result["results"][0]
    assert first["publicPlugin"] and "hidden" not in repr(first) and "fileUrl" not in first
    selected = {"id": 13, "offset": first["index"], "key": first["key"]}
    validate("search/resolveChecked", "POST", selected)
    rows[-1]["nbSeeders"] = 2
    exact, _ = execute("search/resolveChecked", selected, source(rows))
    assert exact["key"] == first["key"] and exact["magnet"] == rows[-1]["fileUrl"]
    rows[-1]["fileUrl"] = rows[1]["fileUrl"]
    changed, _ = execute("search/resolveChecked", selected, source(rows))
    assert changed == {"changed": True}


@pytest.mark.parametrize("sort,direction,first", [
    ("size", "desc", 0), ("size", "asc", 59), ("name", "desc", 59), ("name", "asc", 0),
    ("source", "desc", 2), ("seeders", "asc", 0), ("leechers", "asc", 12), ("leechers", "desc", 11)])
def test_numeric_sort_unknown_last_in_both_directions(sort, direction, first):
    rows = listing(60)
    rows[30]["nbSeeders"] = -1
    rows[33]["engineName"] = "private"
    params = dict(PARAMS, minSeeders=0, sort=sort, direction=direction)
    response, _ = execute("search/ranked", params, source(rows))
    last, _ = execute("search/ranked", dict(params, offset=50), source(rows))
    all_rows = response["results"] + last["results"]
    assert all_rows[0]["index"] == first
    assert len({r["index"] for r in all_rows}) == response["total"] == 60
    assert all("topicMagnet" not in r and not r["publicPlugin"] for r in all_rows if r["index"] == 33)
    if sort in ("seeders", "leechers"):
        assert all_rows[-1]["index"] in (30, 9)
    filtered, _ = execute("search/ranked", dict(params, minSeeders=30), source(rows))
    assert filtered["total"] == 29


def test_filter_input_and_topic_group_bounds():
    for invalid in [{"sort": "fileUrl"}, {"minSeeders": -1}, {"minSeeders": True},
                    {"direction": "random"}, {"limit": 0}, {"offset": 10001}, {"url": "tracker"}]:
        with pytest.raises(HTTPException):
            validate("search/ranked", "GET", {**PARAMS, **invalid})
    for invalid in [[], ["a" * 40] * 2, ["0" * 40], ["a" * 32], True, [False], [[]],
                    [c * 40 for c in "1234567"]]:
        with pytest.raises(HTTPException):
            validate("search/probes", "POST", {"hashes": invalid})
    validate("search/probes", "POST", {"hashes": ["b" * 40, "a" * 64]})
