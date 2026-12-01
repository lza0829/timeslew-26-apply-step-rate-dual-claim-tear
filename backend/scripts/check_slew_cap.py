"""超上限步长对拍脚本。

用法：
    python scripts/check_slew_cap.py http://127.0.0.1:12400

对同一夹具（请求 apply 大于速率换算上限、请求小于上限）两个方向，
把回执 delta、设备位移、审计行、对读剩余旁读四处对齐：
  1) 请求 > 上限：delta == floor(速率 × 窗口 / 1e6)
  2) 请求 < 上限：delta == 请求（不得偷换速率臂）
  3) 回执 delta == 审计行 delta == 设备位移
  4) 剩余旁读 == 回执剩余后 == 设备位移后的实际剩余
"""
from __future__ import annotations

import json
import sys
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


def ensure(cond, msg):
    if not cond:
        raise AssertionError(msg)


def cap(rate_ppm: int, tick_ms: int) -> int:
    return (rate_ppm * tick_ms) // 1_000_000


def main(base: str) -> int:
    api = Api(base)
    print(f"对拍目标 {base}")

    # 固定钟规：200ppm × 1h = 720ms 上限。
    st, rules = api.call("PATCH", "/钟规", {"slew_rate_ppm": 200, "slew_tick_ms": 3_600_000})
    ensure(st == 200, f"改钟规失败 {st} {rules}")
    cap_ms = cap(rules["slew_rate_ppm"], rules["slew_tick_ms"])
    print(f"钟规速率={rules['slew_rate_ppm']}ppm 窗口={rules['slew_tick_ms']}ms → 上限={cap_ms}ms")

    # 让源钟偏移足够大，剩余不会先于速率上限截断。
    st, _ = api.call("PATCH", "/源钟/2", {"offset_ms": 100_000})
    ensure(st == 200, "抬高源钟偏移失败")

    # 收掉可能残留的在途单。
    _, tickets = api.call("GET", "/校时单")
    for t in tickets:
        if t["status"] == "在途":
            api.call("POST", f"/校时单/{t['id']}/失败回滚")

    failures = 0
    for label, request_ms, dev in (("请求>上限", 5000, 1), ("请求<上限", 500, 2)):
        st, t = api.call("POST", "/校时单", {"device_id": dev, "source_id": 2, "mode": "缓变"})
        ensure(st == 200, f"[{label}] 开单失败 {st} {t}")
        _, before = api.call("GET", f"/设备/{dev}")
        st, receipt = api.call("POST", f"/拧表/{t['id']}", {"apply_ms": request_ms})
        ensure(st == 200, f"[{label}] 拧表失败 {st} {receipt}")
        _, after = api.call("GET", f"/设备/{dev}")
        _, runs = api.call("GET", "/拧表")
        audit = next(r for r in runs if r["id"] == receipt["id"])
        _, view = api.call("GET", "/对读")
        rem = next((r for r in view["剩余旁读"] if r["ticket_id"] == t["id"]), None)
        moved = after["local_ms"] - before["local_ms"]

        expected = min(request_ms, receipt["cap_ms"])
        print(
            f"[{label}] 请求={request_ms} 上限={receipt['cap_ms']} "
            f"delta={receipt['delta_ms']} 设备位移={moved} 受限={receipt['bound_by']} "
            f"剩余旁读={rem['remain_ms'] if rem else '—'}"
        )
        checks = [
            (receipt["cap_ms"] == cap_ms, "回执上限与钟规换算不一致"),
            (receipt["delta_ms"] == expected, f"回执 delta 应={expected} 实={receipt['delta_ms']}"),
            (audit["delta_ms"] == receipt["delta_ms"], "审计行 delta 与回执不一致"),
            (moved == receipt["delta_ms"], "设备位移与回执 delta 不一致"),
            (audit["remain_ms"] == receipt["remain_after_ms"], "审计剩余后与回执不一致"),
            (receipt["remain_before_ms"] - receipt["delta_ms"] == receipt["remain_after_ms"], "剩余前后差额不等于 delta"),
        ]
        if rem is not None:
            checks.append((rem["remain_ms"] == receipt["remain_after_ms"], "剩余旁读与回执剩余后不一致"))
        for ok, msg in checks:
            if not ok:
                failures += 1
                print(f"  !! {msg}")

    if failures:
        print(f"结论：失败 {failures} 项")
        return 1
    print("结论：两臂 delta 均按单一口径可核，通过")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:12400"))
