"""AR-26 三组独立断言：步长只认一个来源，完成条与证据必须是同一套账。

口径（唯一真源，不重定规格）：
    delta = 符号 × min(请求 apply_ms, 速率换算上限, |剩余|)
    速率换算上限 = floor(slew_rate_ppm × slew_tick_ms / 1_000_000)

三组可分别运行：
    pytest tests/test_ar26_three_assertions.py::TestGroup1StepCapConsistency
    pytest tests/test_ar26_three_assertions.py::TestGroup2ReslewAfterCompletion
    pytest tests/test_ar26_three_assertions.py::TestGroup3SlewRuleInterleave

每组都会把六个面各自打开核对：
  拧表推进钮(POST /拧表) · apply 请求体 · 钟规速率上限(GET/PATCH /钟规)
  · 拧表轨本步步长(GET /拧表) · 对读步长(GET /对读) · 拧步审计行(slew_runs)
"""
from __future__ import annotations

import pytest

BIG_OFFSET = 100_000  # 剩余远大于请求与上限，保证先被速率上限截断


def _rules(client, rate_ppm=None, tick_ms=None):
    body = {}
    if rate_ppm is not None:
        body["slew_rate_ppm"] = rate_ppm
    if tick_ms is not None:
        body["slew_tick_ms"] = tick_ms
    r = client.patch("/api/钟规", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _open(client, device_id=1, source_id=2, offset_ms=BIG_OFFSET, mode="缓变"):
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


def _audit_row(client, run_id):
    return next(r for r in client.get("/api/拧表").json() if r["id"] == run_id)


def _readback_row(client, run_id):
    view = client.get("/api/对读").json()
    return next(r for r in view["拧表"] if r["id"] == run_id), view


def _assert_no_fake_completion(payload):
    """假完成条（surface_ok/panel_ar26）不得再出现在任何读侧。"""
    assert "surface_ok" not in payload
    assert "panel_ar26" not in payload


# ============================================================ 组一：步长与上限一致
class TestGroup1StepCapConsistency:
    def test_receipt_order_step_row_then_apply_cap_then_readback(self, client):
        # 推进回执出现后：先对步长行，再对照 apply 和上限，最后刷新对读步长格。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)  # 上限 720
        t = _open(client)
        before = _device(client)["local_ms"]

        rc = _slew(client, t["id"], 5000)  # apply 大于上限：两套数一起进
        assert rc.status_code == 200, rc.text
        receipt = rc.json()

        # 1) 先对步长行：delta 只能落在速率上限这一个来源上。
        assert receipt["delta_ms"] == 720
        assert receipt["bound_by"] == "速率上限"
        assert receipt["result"] == "拧表推进"  # 不得被改写成「双吃推进」
        assert receipt["rate_ppm"] == 200       # 不得被事后翻倍

        # 2) 再对照 apply 与上限：两个数都原样保留，但只按 min 截一次。
        assert receipt["request_ms"] == 5000
        assert receipt["cap_ms"] == 720
        rules = client.get("/api/钟规").json()
        assert rules["slew_cap_ms"] == receipt["cap_ms"] == _cap(200, 3_600_000)
        _assert_no_fake_completion(rules)

        # 3) 最后刷新对读步长格：审计行、对读格、设备位移三处同一套数。
        grid, view = _readback_row(client, receipt["id"])
        for face in (receipt, grid, _audit_row(client, receipt["id"])):
            assert face["request_ms"] == 5000
            assert face["cap_ms"] == 720
            assert face["delta_ms"] == 720
            assert face["delta_source"] == receipt["delta_source"]
        rem = next(r for r in view["剩余旁读"] if r["ticket_id"] == t["id"])
        assert rem["remain_ms"] == receipt["remain_after_ms"]
        assert _device(client)["local_ms"] - before == receipt["delta_ms"] == 720
        _assert_no_fake_completion(view)
        _assert_no_fake_completion(grid)

    def test_apply_above_cap_both_numbers_effective_but_single_source(self, client):
        # 「两套数一起生效」可单独再跑：apply 与上限都在账上，但步长只由一个来源截断。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client)
        receipt = _slew(client, t["id"], 5000).json()

        # apply 走一截、上限再走一截是错账：delta 恰好等于上限，不等于请求。
        assert receipt["request_ms"] != receipt["cap_ms"]
        assert receipt["delta_ms"] == receipt["cap_ms"] == 720
        assert receipt["delta_ms"] != receipt["request_ms"]
        # 上限那一列不跳：步长行的数字不能脱离 cap 单独交差。
        assert receipt["cap_ms"] == client.get("/api/钟规").json()["slew_cap_ms"]
        # 步长格重画多次，apply 与上限仍一起生效、数字不漂移（重画不算修好）。
        for _ in range(3):
            rows = client.get("/api/拧表").json()
            assert isinstance(rows, list)  # 旧遮罩在 list 上直接 500
            row = next(r for r in rows if r["id"] == receipt["id"])
            assert (row["request_ms"], row["cap_ms"], row["delta_ms"]) == (5000, 720, 720)

    def test_ar26_apply_cap_mismatch_visible_on_every_surface(self, client):
        # AR-26：apply、上限、步长行、对读格上都翻得出「请求与上限不是一个数」的这一笔，
        # 且差异由 min 公式收敛，而不是被遮罩抹平。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client)
        receipt = _slew(client, t["id"], 5000).json()

        # 钟规上限与拧步审计能各自单独看出同一上限，少一件旁证都不算通过。
        cap_face = client.get("/api/钟规").json()["slew_cap_ms"]
        audit = _audit_row(client, receipt["id"])
        grid, _ = _readback_row(client, receipt["id"])
        assert cap_face == 720  # 钟规面单独可核
        for face in (receipt, audit, grid):
            assert face["cap_ms"] == cap_face
            assert face["request_ms"] == 5000 and face["request_ms"] != face["cap_ms"]
            assert face["delta_ms"] == face["cap_ms"]  # 差异收敛到上限
            assert face["rate_ppm"] == 200             # 审计面单独可核，未被翻倍


# ============================================================ 组二：假完成后再拧
class TestGroup2ReslewAfterCompletion:
    def test_reslew_after_first_step_still_governed_by_apply_and_cap(self, client):
        # 完成条亮过，下一步仍听 apply 与速率上限，不得被「已成」拦住或改步长。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client)
        dev0 = _device(client)["local_ms"]

        first = _slew(client, t["id"], 5000).json()
        second = _slew(client, t["id"], 5000).json()  # 完成后再拧一步

        for rc in (first, second):
            assert rc["delta_ms"] == 720 and rc["bound_by"] == "速率上限"
            assert rc["rate_ppm"] == 200 and rc["result"] == "拧表推进"
            _assert_no_fake_completion(rc)
        # 同一笔推进只落一个来源：两步各 720，剩余逐级递减，不双计。
        assert first["remain_after_ms"] - second["remain_after_ms"] == 720
        rows = [r for r in client.get("/api/拧表").json() if r["ticket_id"] == t["id"]]
        assert sum(r["delta_ms"] for r in rows) == _device(client)["local_ms"] - dev0
        # 审计里再抽一行（最早一笔，不是被遮罩只改 MAX(id) 的那行）：口径仍自洽。
        oldest = min(rows, key=lambda r: r["id"])
        assert oldest["rate_ppm"] == 200 and oldest["cap_ms"] == 720 and oldest["delta_ms"] == 720

    def test_cap_change_then_reslew_rehooks_to_new_cap(self, client):
        # 有人改了上限之后，再拧一步必须重新挂到新上限，而不是挂在旧完成条上。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client)
        old = _slew(client, t["id"], 5000).json()
        assert old["cap_ms"] == 720

        _rules(client, rate_ppm=400)  # 新上限 1440
        new = _slew(client, t["id"], 5000).json()
        assert new["cap_ms"] == _cap(400, 3_600_000) == 1440
        assert new["delta_ms"] == 1440 and new["rate_ppm"] == 400
        assert new["bound_by"] == "速率上限"
        _assert_no_fake_completion(new)
        # 历史行不可变：旧行仍是旧速率/旧上限，新行才挂新速率。
        old_again = _audit_row(client, old["id"])
        assert (old_again["rate_ppm"], old_again["cap_ms"], old_again["delta_ms"]) == (200, 720, 720)

    def test_open_remain_readback_never_claims_aligned(self, client):
        # 未对齐还挂着时，对读只能报真实剩余，不能拿完成条充当「这一步已齐」。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client, offset_ms=1000)
        rc = _slew(client, t["id"], 5000).json()  # 推进 720，仍剩 280，未齐
        assert rc["remain_after_ms"] == 280

        view = client.get("/api/对读").json()
        _assert_no_fake_completion(view)
        # 对读步长不能只显示一个完成布尔：步长格与剩余旁读两块都要有真数。
        assert any(r["id"] == rc["id"] for r in view["拧表"])
        rem = next(r for r in view["剩余旁读"] if r["ticket_id"] == t["id"])
        assert rem["remain_ms"] == 280  # 未齐就如实挂着
        ticket = next(x for x in view["校时单"] if x["id"] == t["id"])
        assert ticket["status"] == "在途"


# ============================================================ 组三：拧步与改规交错
class TestGroup3SlewRuleInterleave:
    def test_serial_interleave_each_row_self_verifying(self, client):
        # 拧步与改规串行交错：每条回执按该行自己记录的速率可核，单源、不双计。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client, offset_ms=50_000_000)
        dev0 = _device(client)["local_ms"]

        for rate in (400, 200, 400):  # 改速、拧步交替
            _rules(client, rate_ppm=rate)
            rc = _slew(client, t["id"], 9_999_999).json()
            expect_cap = _cap(rate, 3_600_000)
            assert rc["rate_ppm"] == rate
            assert rc["cap_ms"] == expect_cap
            assert rc["delta_ms"] == expect_cap and rc["bound_by"] == "速率上限"
            assert rc["remain_before_ms"] - rc["remain_after_ms"] == rc["delta_ms"]
            _assert_no_fake_completion(rc)

        # 步长水位半截再对一次：累计 delta 必须等于设备总位移。
        rows = [r for r in client.get("/api/拧表").json() if r["ticket_id"] == t["id"]]
        assert sum(r["delta_ms"] for r in rows) == _device(client)["local_ms"] - dev0
        # 步长行只能落到一个来源：所有行都是速率上限截断，没有一行抄请求。
        assert all(r["bound_by"] == "速率上限" and r["delta_ms"] == r["cap_ms"] for r in rows)

    def test_interleave_clash_failure_rolls_back_to_before_step(self, client, monkeypatch):
        # 改上限与拧步撞在一起、事务中途失败：步长回到本步之前，不留半截审计行。
        import app.services.slew as slewmod

        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client)
        before = _device(client)["local_ms"]
        runs_before = len(client.get("/api/拧表").json())
        view_before = client.get("/api/对读").json()
        rem_before = next(r for r in view_before["剩余旁读"] if r["ticket_id"] == t["id"])["remain_ms"]

        def boom(*a, **k):
            raise RuntimeError("回执落库失败")

        monkeypatch.setattr(slewmod, "insert_audit", boom)
        with pytest.raises(RuntimeError):
            _slew(client, t["id"], 5000)

        # 设备读数与对读剩余都回到本步之前，且没有半条审计行。
        assert _device(client)["local_ms"] == before
        assert len(client.get("/api/拧表").json()) == runs_before
        view_after = client.get("/api/对读").json()
        rem_after = next(r for r in view_after["剩余旁读"] if r["ticket_id"] == t["id"])["remain_ms"]
        assert rem_after == rem_before
        ticket = next(x for x in view_after["校时单"] if x["id"] == t["id"])
        assert ticket["status"] == "在途"  # 未对齐项未结，不得自称已齐

    def test_unaligned_ticket_never_self_reports_aligned(self, client):
        # 未对齐项未结：对读步长始终如实挂剩余，直到剩余真的归零才齐。
        _rules(client, rate_ppm=200, tick_ms=3_600_000)
        t = _open(client, offset_ms=30)  # 剩余 30 < 上限 720：一步到目标
        rc = _slew(client, t["id"], 5000).json()
        assert rc["delta_ms"] == 30 and rc["bound_by"] == "剩余"
        assert rc["remain_after_ms"] == 0

        view = client.get("/api/对读").json()
        _assert_no_fake_completion(view)
        # 剩余真归零，旁读如实报 0；此时再拧必须被拒，设备纹丝不动（不靠完成条拦截）。
        rem = next((r for r in view["剩余旁读"] if r["ticket_id"] == t["id"]), None)
        assert rem is None or rem["remain_ms"] == 0  # 已收口/无在途剩余
        again = _slew(client, t["id"], 5000)
        assert again.status_code == 409
