"""Synthetic client integration. No network, local credentials or user files."""

import base64
import hashlib
import json
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from mediavpn import availability
from mediavpn.piece_exchange import EXCHANGE_CODE
from mediavpn.seedbox import RPC_CODE, Seedbox

RAW = b'd4:name4:teste'
KEY = hashlib.sha1(RAW, usedforsecurity=False).hexdigest()
SOURCE = 'c' * 40
PAIR = dict(source=SOURCE, sourceAdded=101, target=KEY, targetAdded=102)


def encoded(value):
    return {"body": base64.b64encode(json.dumps(value).encode()).decode(), "status": 200}


def read(value):
    return json.loads(base64.b64decode(value["body"]))


def active(key=KEY, added=102, **changes):
    return {**dict(hash=key, infohash_v1=key, added_on=added, has_metadata=True,
                   save_path="/downloads", private=False, state="stalledDL", total_size=65536), **changes}


@pytest.fixture
def box(tmp_path, monkeypatch):
    docker = Mock()
    vpn = SimpleNamespace(id="d" * 64, reload=Mock(), attrs={"State": {"StartedAt": "a"}})
    runtime = SimpleNamespace(docker=lambda: docker, container=lambda _: vpn)
    docker.containers.get.return_value = SimpleNamespace(id="f" * 64, attrs={"Image": "sha256:" + "1" * 64})
    monkeypatch.setattr(availability.socket, "gethostname", lambda: "f" * 12)
    box = Seedbox(runtime, tmp_path)
    box.status = Mock(return_value={"ready": True, "profileId": "p"})
    box.reconcile = Mock()
    box.execute = Mock(return_value=encoded([]))
    box.child = Mock(return_value=SimpleNamespace(id="client"))
    box.docker = docker
    return box


def test_restricted_identity_and_operation(box):
    compile(RPC_CODE, "<client>", "exec")
    assert len(RPC_CODE.encode()) < 112 * 1024
    for changes in ({"source": "0"*40}, {"source": KEY}, {"source": SOURCE[:39]}, {"sourceAdded": True},
                    {"targetAdded": 0}, {"target": "abc"}, {"address": "127.0.0.1"}, {"path": "/downloads"}):
        with pytest.raises(HTTPException):
            box.rpc("torrents/exchange", "POST", {**PAIR, **changes})
    for path in ("torrents/addPeers", "torrents/reannounce", "torrents/pieceHashes", "torrents/pieceStates"):
        with pytest.raises(HTTPException):
            box.rpc(path, "POST", {"hash": KEY})
    for body in ({"hash": "abc"}, {"hash": KEY, "fields": "secret"}, {"hash": 1}):
        with pytest.raises(HTTPException):
            box.rpc("torrents/pieceStates", "GET", body)
    box.execute.assert_not_called()
    for _ in range(2):
        box.rpc("torrents/pieceStates", "GET", {"hash": KEY})
    assert box.execute.call_count == 2


def test_approved_storage_vpn_and_generation(box):
    for changes in ({"save_path": "/downloads/../config"}, {"save_path": "/downloads/media/other"}, {"added_on": 99}):
        box.execute.return_value = encoded([active(SOURCE, 101), active(**changes)])
        with pytest.raises(HTTPException):
            box.rpc("torrents/exchange", "POST", PAIR)
        assert box.execute.call_args.args[1] == "torrents/info"
    box.status.return_value = {"ready": False}
    box.execute.reset_mock()
    with pytest.raises(HTTPException):
        box.rpc("torrents/exchange", "POST", PAIR)
    box.execute.assert_not_called()
    for ready in (False, True):
        box.status.side_effect = [{"ready": True}, {"ready": ready}]
        box.execute.side_effect = [encoded([active(), active(SOURCE, 101)]), encoded({"confirmed": 12})]
        if ready:
            assert read(box.rpc("torrents/exchange", "POST", PAIR))["confirmed"] == 12
        else:
            with pytest.raises(HTTPException):
                box.rpc("torrents/exchange", "POST", PAIR)


    box.reconcile.assert_not_called()


def test_local_peer_does_not_open_files_if_target_paused_or_no_match():
    namespace = {}
    exec(EXCHANGE_CODE, namespace)
    for state, result in (("stoppedDL", "inactive"), ("downloading", "waiting")):
        def send(path):
            if path.startswith("torrents/info"):
                return encoded([active(state=state)] if KEY in path else [active(SOURCE, 101)])
            if path.startswith("torrents/properties"):
                return encoded({"piece_size": 16384})
            if path.startswith("torrents/pieceHashes"):
                return encoded([KEY, KEY, KEY, KEY if KEY in path else SOURCE])
            assert path.startswith("torrents/pieceStates")
            return encoded([0 if KEY in path else 2] * 4)
        assert read(namespace["verified_exchange"](PAIR, send))["status"] == result
    with pytest.raises(ValueError):
        namespace["verified_exchange"]({**PAIR, "targetAdded": 100}, send)


def test_helper_only_observes_owned_public_topic(box):
    for body in ({"hash": KEY, "peers": "127.0.0.1"}, {"hash": "0"*40}, {"hash": 1}):
        with pytest.raises(HTTPException):
            box.rpc("search/assist", "POST", body)
    for changes in ({"state": "stoppedDL"}, {"private": True}, {"private": None},
                    {"added_on": 123}, {"has_metadata": False}, {"infohash_v1": ""}):
        box.execute.return_value = encoded([active(**changes)])
        with pytest.raises(HTTPException):
            box.rpc("search/refreshPeers", "POST", {"hash": KEY, "added": 102})
        with pytest.raises(HTTPException):
            box.rpc("search/assist", "POST", {"hash": KEY})
    box.docker.containers.run.assert_not_called()


def frame(box, **changes):
    helper = box.docker.containers.run.return_value
    item = {"info": base64.b64encode(RAW).decode(), "status": "seeder", "percent": 100, "seeds": 3,
            "endpoints": [["127.0.0.1", 8080], ["10.0.0.1", 4000], ["8.8.8.8", 80], ["8.8.8.8", 1025],
                          ["224.0.0.1", 9999], ["8.8.8.8", 1025], ["::1", 8888]], **changes}
    blob = json.dumps([item]).encode() + b"\n"
    helper.attach_socket.return_value._sock.recv.side_effect = [struct.pack(">BxxxI", 1, len(blob)) + blob]


def test_disposable_info_only_and_peer_redaction(box):
    frame(box)
    value = read(box.rpc("search/assist", "POST", {"hash": KEY}))
    assert base64.b64decode(value["base64"]) == b"d4:info" + RAW + b"e"
    assert "8.8.8.8" not in str(value)
    opts = box.docker.containers.run.call_args.kwargs
    assert opts["command"] == ["--assist"] and opts["log_config"] == {"type": "none"} and "volumes" not in opts
    frame(box)
    box.execute.return_value = encoded([active()])
    value = read(box.rpc("search/refreshPeers", "POST", {"hash": KEY, "added": 102}))
    assert value["offered"] == 1 and "8.8.8.8" not in str(value) and "base64" not in value
    assert box.execute.call_args.args[1:] == ("torrents/addPeers", "POST", {"hashes": KEY, "peers": "8.8.8.8:1025"})
    for changes in ({"status": "unknown", "reason": "private"}, {"info": "ZGVl"}):
        frame(box, **changes)
        value = read(box.rpc("search/refreshPeers", "POST", {"hash": KEY, "added": 102}))
        assert "offered" not in value and box.execute.call_args.args[1] == "torrents/info"
    frame(box)
    box.execute.side_effect = [encoded([active()]), encoded([active(private=True)])]
    with pytest.raises(HTTPException):
        box.rpc("search/refreshPeers", "POST", {"hash": KEY, "added": 102})
    assert box.execute.call_args.args[1] == "torrents/info"


def test_interrupted_piece_uses_complete_source_only():
    namespace = {}
    exec(EXCHANGE_CODE, namespace)

    def send(path):
        if path.startswith("torrents/info"):
            return encoded([active()] if KEY in path else [active(SOURCE, 101)])
        if path.startswith("torrents/properties"):
            return encoded({"piece_size": 16384})
        if path.startswith("torrents/pieceHashes"):
            return encoded([format(i, "040x") for i in range(1, 5)])
        if path.startswith("torrents/pieceStates"):
            return encoded([2, 2, 2, target] if KEY in path else [0, 0, 0, donor])
        assert path == "torrents/files?hash=" + SOURCE
        return encoded([])

    for target, donor in [(1, 0), (1, 1), (2, 2)]:
        assert read(namespace["verified_exchange"](PAIR, send))["status"] == "waiting"
    target, donor = 1, 2
    with pytest.raises(ValueError, match="Invalid manifest"):
        namespace["verified_exchange"](PAIR, send)


def test_credit_only_delivered_ranges_of_confirmed_pieces():
    namespace = {}
    exec(EXCHANGE_CODE, namespace)
    handed = {0: [(16384, 32768), (40960, 49152), (24576, 32768), (16384, 32768)],
              1: [(0, 16384), (8192, 24576)]}
    assert namespace["verified_bytes"](handed, [1, 1]) == 0
    assert namespace["verified_bytes"](handed, [2, 1]) == 24576
    assert namespace["verified_bytes"](handed, [2, 2]) == 49152
