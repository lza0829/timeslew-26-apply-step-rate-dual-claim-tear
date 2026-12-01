"""步长分叉断言：同一夹具「请求 apply 大于速率换算上限」下两臂对照。

口径（唯一真源）：delta = 符号 × min(请求, 速率换算上限, |剩余|)
"""
from __future__ import annotations

import threading

import pytest

BIG_OFFSET = 100_000  # 抬高源钟偏移，令剩余远大于请求与速率上限


def _rules(client, rate_ppm=None, tick_ms=None):
    body = {}
    if rate_ppm is not None:
        body["slew_rate_ppm"] = rate_ppm
    if tick_ms is not None:
        body["slew_tick_ms"] = tick_ms
    r = client.patch("/api/钟规", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _open(client, mode="缓变", device_id=1, source_id=2, offset_ms=BIG_OFFSET):
    """开单；目标 = 本地 + 源偏移，因此剩余 ≈ offset_ms。"""
    if offset_ms is not None:
        r = client.patch(f"/api/源钟/{source_id}", json={"offset_ms": offset_ms})
        assert r.status_code == 200, r.text
    r = client.post("/api/校时单", json={"device_id": device_id, "source_id": source_id, "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def _slew(client, tid, apply_ms):
    return client.post(f"/api/拧表/{tid}", json={"apply_ms": apply_ms})


def _device(client, did=1):
    return client.get(f"/api/设备/{did}").json()


def _cap(rate_ppm, tick_ms):
    return (rate_ppm * tick_ms) // 1_000_000


# ---------------------------------------------------------------- 分叉两臂
def test_request_below_cap_uses_request_arm(client):
    # 上限 720ms；请求 500ms 必须按请求走，不得偷换成速率臂。
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    before = _device(client)["local_ms"]
    body = _slew(client, t["id"], 500).json()
    assert body["cap_ms"] == 720
    assert body["request_ms"] == 500
    assert body["delta_ms"] == 500
    assert body["bound_by"] == "请求"
    assert _device(client)["local_ms"] - before == 500


def test_request_above_cap_is_truncated_to_cap(client):
    # 同一夹具反向：请求 5000 > 上限 720，delta 必须等于换算上限。
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    before = _device(client)["local_ms"]
    body = _slew(client, t["id"], 5000).json()
    assert body["cap_ms"] == 720
    assert body["request_ms"] == 5000
    assert body["delta_ms"] == 720
    assert body["bound_by"] == "速率上限"
    assert _device(client)["local_ms"] - before == 720


def test_same_fixture_arms_are_opposite(client):
    # 同一夹具下两臂结论相反，混用即错。
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    low = _slew(client, _open(client)["id"], 500).json()
    high = _slew(client, _open(client, device_id=2)["id"], 5000).json()
    assert low["delta_ms"] == low["request_ms"] == 500
    assert high["delta_ms"] == high["cap_ms"] == 720
    assert low["delta_ms"] != low["cap_ms"]
    assert high["delta_ms"] != high["request_ms"]


def test_request_equals_cap_is_single_count(client):
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    body = _slew(client, t["id"], 720).json()
    assert body["delta_ms"] == 720
    assert body["remain_before_ms"] - body["remain_after_ms"] == 720


# ---------------------------------------------------------------- 剩余约束
def test_remain_smaller_than_both_is_counted_once(client):
    # 剩余 40 小于请求 500 与上限 720：只推进到目标，单计一次。
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client, offset_ms=40)
    before = _device(client)["local_ms"]
    body = _slew(client, t["id"], 500).json()
    assert body["remain_before_ms"] == 40
    assert body["delta_ms"] == 40
    assert body["remain_after_ms"] == 0
    assert body["bound_by"] == "剩余"
    assert _device(client)["local_ms"] - before == 40
    # 再拧：剩余为 0，拒绝，设备纹丝不动，不双计。
    again = _slew(client, t["id"], 500)
    assert again.status_code == 409
    assert _device(client)["local_ms"] - before == 40


def test_remain_readback_matches_after_slew(client):
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    body = _slew(client, t["id"], 5000).json()
    view = client.get("/api/对读").json()
    rem = next(r for r in view["剩余旁读"] if r["ticket_id"] == t["id"])
    assert rem["remain_ms"] == body["remain_after_ms"]
    assert rem["remain_ms"] == body["target_ms"] - _device(client)["local_ms"]


def test_negative_remain_moves_sign_correctly(client):
    # 源偏移取负：目标低于本地，剩余为负，需反向推进。
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client, device_id=2, source_id=1, offset_ms=-BIG_OFFSET)
    before = _device(client, 2)["local_ms"]
    body = _slew(client, t["id"], 5000).json()
    assert body["remain_before_ms"] < 0
    assert body["delta_ms"] == -720
    assert _device(client, 2)["local_ms"] - before == -720


# ---------------------------------------------------------------- 路径拒绝
def test_step_ticket_rejects_apply_path_and_remainment_unchanged(client):
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client, mode="步进")
    before = _device(client)["local_ms"]
    rem_before = client.get("/api/对读").json()["剩余旁读"]
    r = _slew(client, t["id"], 500)
    assert r.status_code == 409
    assert _device(client)["local_ms"] == before
    assert client.get("/api/对读").json()["剩余旁读"] == rem_before
    # 步进路径本身仍可用，且只跳一次。
    step = client.post(f"/api/拨表/{t['id']}")
    assert step.status_code == 200
    assert _device(client)["local_ms"] == t["target_ms"]


def test_slew_ticket_rejects_step_path(client):
    t = _open(client, mode="缓变")
    r = client.post(f"/api/拨表/{t['id']}")
    assert r.status_code == 409


def test_zero_cap_rejected(client):
    # 速率换算上限为 0（1ppm × 1000ms / 1e6 = 0）：拒绝空拧。
    _rules(client, rate_ppm=1, tick_ms=1000)
    t = _open(client)
    before = _device(client)["local_ms"]
    r = _slew(client, t["id"], 500)
    assert r.status_code == 409
    assert "上限" in r.json()["detail"]
    assert _device(client)["local_ms"] == before


def test_zero_request_rejected(client):
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    before = _device(client)["local_ms"]
    r = _slew(client, t["id"], 0)
    assert r.status_code in (400, 422)
    assert _device(client)["local_ms"] == before


# ---------------------------------------------------------------- 半截回滚
def test_midway_failure_rolls_back_delta(client, monkeypatch):
    import app.services.slew as slewmod

    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    before = _device(client)["local_ms"]
    runs_before = len(client.get("/api/拧表").json())

    def boom(*a, **k):
        raise RuntimeError("回执落库失败")

    monkeypatch.setattr(slewmod, "insert_audit", boom)
    with pytest.raises(RuntimeError):
        _slew(client, t["id"], 500)
    # 设备读数回到申请前水位，且没有半条审计行。
    assert _device(client)["local_ms"] == before
    assert len(client.get("/api/拧表").json()) == runs_before
    view = client.get("/api/对读").json()
    rem = next(r for r in view["剩余旁读"] if r["ticket_id"] == t["id"])
    assert rem["remain_ms"] == t["target_ms"] - before


def test_audit_row_is_single_source_for_delta(client):
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    body = _slew(client, t["id"], 5000).json()
    row = next(r for r in client.get("/api/拧表").json() if r["id"] == body["id"])
    assert row["delta_ms"] == body["delta_ms"] == 720
    assert row["cap_ms"] == body["cap_ms"]
    assert row["delta_source"] == body["delta_source"]
    assert row["remain_ms"] == body["remain_after_ms"] == row["remain_before_ms"] - row["delta_ms"]


# ---------------------------------------------------------------- 交错并发
def test_rate_change_and_slew_interleave_stay_consistent(client):
    """改速与拧表并发：每条回执的 delta 都必须按该行自己记录的速率可核。

    允许两种交错结果（先改后拧 / 先拧后改），但不允许「回执照抄旧速率、
    实际按新速率截断」的半截。
    """
    _rules(client, rate_ppm=200, tick_ms=3_600_000)
    t = _open(client)
    device_before = _device(client)["local_ms"]

    stop = threading.Event()
    errors = []

    def flipper():
        rate = 200
        while not stop.is_set():
            rate = 400 if rate == 200 else 200
            try:
                r = client.patch("/api/钟规", json={"slew_rate_ppm": rate})
                if r.status_code != 200:
                    errors.append(r.text)
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

    th = threading.Thread(target=flipper)
    th.start()
    try:
        for _ in range(40):
            body = _slew(client, t["id"], 999_999).json()
            assert body["cap_ms"] == _cap(body["rate_ppm"], body["tick_ms"])
            # 请求远大于任一档速率上限，因此必被速率上限截断。
            assert body["delta_ms"] == body["cap_ms"] == _cap(body["rate_ppm"], body["tick_ms"])
            assert body["bound_by"] == "速率上限"
            assert body["remain_before_ms"] - body["remain_after_ms"] == body["delta_ms"]
    finally:
        stop.set()
        th.join()
    assert not errors, errors
    # 步长格累计必须等于设备总位移，不得双计。
    rows = [r for r in client.get("/api/拧表").json() if r["ticket_id"] == t["id"]]
    assert sum(r["delta_ms"] for r in rows) == _device(client)["local_ms"] - device_before
