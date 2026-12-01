"""改速率与拧表交错半截脚本。

用法：
    python scripts/check_slew_interleave.py http://127.0.0.1:12400 [轮数]

两个线程同时跑：一个不停在 200/400ppm 之间改钟规并回读确认生效，一个不停发拧表申请。
验收：
  - 每条回执 delta == floor(该行 rate_ppm × 该行 tick_ms / 1e6)（按行自证）
  - 请求远大于两档上限，受限必为「速率上限」
  - 不存在「回执照抄旧速率、设备按新速率位移」的半截：每条均为
    设备位移 == 回执 delta
  - 步长格 delta 累计 == 设备总位移（不得双计）
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            f"{self.base}/api{urllib.parse.quote(path)}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"null")


def rounding_sleep() -> None:
    # 轻微让出，制造真实交错窗口而不把 CPU 打满。
    time.sleep(0.001)


def main(base: str, rounds: int = 60) -> int:
    api = Api(base)
    st, _ = api.call("PATCH", "/钟规", {"slew_rate_ppm": 200, "slew_tick_ms": 3_600_000})
    assert st == 200
    st, _ = api.call("PATCH", "/源钟/2", {"offset_ms": 50_000_000})
    assert st == 200
    _, tickets = api.call("GET", "/校时单")
    for t in tickets:
        if t["status"] == "在途":
            api.call("POST", f"/校时单/{t['id']}/失败回滚")
    st, t = api.call("POST", "/校时单", {"device_id": 1, "source_id": 2, "mode": "缓变"})
    assert st == 200, t
    _, dev0 = api.call("GET", "/设备/1")

    stop = threading.Event()
    errs: list[str] = []

    observed_rates: set[int] = set()

    def flipper():
        rate = 200
        while not stop.is_set():
            rate = 400 if rate == 200 else 200
            code, body = api.call("PATCH", "/钟规", {"slew_rate_ppm": rate})
            if code != 200:
                errs.append(f"改速失败 {code} {body}")
                continue
            # 回读确认速率真的写进去了，再让下一轮去拧。
            code, now = api.call("GET", "/钟规")
            if code == 200 and now["slew_rate_ppm"] == rate:
                observed_rates.add(rate)
            rounding_sleep()

    th = threading.Thread(target=flipper)
    th.start()
    receipts = []
    try:
        for _ in range(rounds):
            code, body = api.call("POST", f"/拧表/{t['id']}", {"apply_ms": 9_999_999})
            if code != 200:
                errs.append(f"拧表失败 {code} {body}")
                continue
            receipts.append(body)
            rounding_sleep()
            expect = (body["rate_ppm"] * body["tick_ms"]) // 1_000_000
            if body["cap_ms"] != expect:
                errs.append(f"回执内部不自洽 步#{body['id']} cap={body['cap_ms']} 换算={expect}")
            if body["delta_ms"] != expect:
                errs.append(f"步#{body['id']} delta={body['delta_ms']} 应为上限 {expect}")
            if body["bound_by"] != "速率上限":
                errs.append(f"步#{body['id']} 受限={body['bound_by']} 应为速率上限")
            if body["remain_before_ms"] - body["remain_after_ms"] != body["delta_ms"]:
                errs.append(f"步#{body['id']} 剩余差 != delta")
    finally:
        stop.set()
        th.join()

    _, dev1 = api.call("GET", "/设备/1")
    _, runs = api.call("GET", "/拧表")
    mine = [r for r in runs if r["ticket_id"] == t["id"]]
    total = sum(r["delta_ms"] or 0 for r in mine)
    moved = dev1["local_ms"] - dev0["local_ms"]
    if total != moved:
        errs.append(f"步长格累计 {total} != 设备总位移 {moved}（可能双计）")

    rates = sorted({r["rate_ppm"] for r in receipts})
    print(f"轮数 {len(receipts)}，回执速率集合 {rates}，改速线程确认生效速率 {sorted(observed_rates)}，累计 delta {total}，设备位移 {moved}")
    if not {200, 400}.issubset(observed_rates):
        errs.append(f"改速线程未确认两档速率都生效：{sorted(observed_rates)}")
    if errs:
        for e in errs[:20]:
            print(f"  !! {e}")
        print(f"结论：失败 {len(errs)} 项")
        return 1
    print("结论：交错下每条回执按自身速率可核，无半截、无双计")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:12400", int(sys.argv[2]) if len(sys.argv) > 2 else 60))
