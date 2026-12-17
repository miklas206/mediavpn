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


def test_zero_is_distinct_from_unknown_before_paging():
    rows = listing(110)
    rows[2]["nbSeeders"] = None
    rows[90]["nbSeeders"] = 0
    params = {**PARAMS, "minSeeders": 0, "zeroOnly": True}
    validate("search/ranked", "GET", params)
    result, _ = execute("search/ranked", params, source(rows))
    assert [r["index"] for r in result["results"]] == [0, 90]
    with pytest.raises(HTTPException):
        validate("search/ranked", "GET", {**params, "zeroOnly": 1})


def test_batch_measurement_passes_only_on_its_authenticated_api(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from mediavpn.app import create_app
    from mediavpn.seedbox import Seedbox
    from mediavpn import availability

    captured = []
    monkeypatch.setattr(Seedbox, "reconcile", lambda self: None)
    monkeypatch.setattr(availability, "probe", lambda _, topics: captured.append(topics) or {"status": 200, "body": ""})
    body = {"path": "search/probes", "method": "POST", "payload": {"hashes": ["a" * 40, "b" * 64]}}
    with TestClient(create_app(tmp_path, "http://testserver", runtime=SimpleNamespace(enabled=True))) as client:
        key = (tmp_path / "integrations" / "mediaseed.token").read_text().strip()
        assert client.post("/api/integration/rpc", json=body).status_code == 401
        client.headers.update({"X-MediaSeed-Key": key})
        assert client.post("/api/integration/rpc", json=body).status_code == 200
        for extra in ({"path": "torrents/add"}, {"method": "GET"}, {"payload": {"hashes": ["c" * 40] * 2}},
                      {"payload": {"hashes": ["bad"]}}, {"payload": {"hashes": [], "url": "bad"}}):
            assert client.post("/api/integration/rpc", json={**body, **extra}).status_code == 422
        assert captured == [body["payload"]["hashes"]]


def test_recovery_search_only_sends_known_enabled_public_plugin_names():
    plugins = [{"name":"piratebay", "enabled":True}, {"name":"personal", "enabled":True},
               {"name":"eztv", "enabled":False}, {"name":"torlock", "enabled":True}]
    data = {"plugins":"MediaSeedPublic", "pattern":"Synthetic public title", "category":"all"}
    validate("search/start", "POST", data)
    result, calls = execute("search/start", data, lambda path, body: plugins if not body else {"id":75})
    assert result == {"id":75}
    assert parse_qs(calls[1][1].decode()) == {
        "plugins":["piratebay|torlock"], "pattern":["Synthetic public title"], "category":["all"]}
    with pytest.raises(ValueError):
        execute("search/start", data, lambda *_: plugins[1:3])
