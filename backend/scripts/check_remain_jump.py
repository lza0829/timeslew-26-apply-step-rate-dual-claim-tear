"""剩余旁读同跳脚本（走查顺序：先改钟规速率，再发拧表申请）。

用法：
    python scripts/check_remain_jump.py http://127.0.0.1:12400

步骤：
  1) 改钟规速率（两次，制造不同的换算上限）
  2) 让剩余小于「请求」与「速率上限」两者
  3) 发拧表申请，核对：
       - 回执 delta == 剩余（单计一次，不双加）
       - 回执剩余后 == 0 == 对读剩余旁读
       - 设备位移 == 回执 delta == 对读剩余旁读的前后差（同跳）
  4) 再拧一次：拒绝且设备/剩余旁读纹丝不动（不得双计）。
  5) 步进单误走拧表 apply 路径：拒绝，且剩余旁读不变。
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


def remain_of(api: Api, ticket_id: int):
    _, view = api.call("GET", "/对读")
    return next((r["remain_ms"] for r in view["剩余旁读"] if r["ticket_id"] == ticket_id), None)


def close_open(api: Api):
    _, tickets = api.call("GET", "/校时单")
    for t in tickets:
        if t["status"] == "在途":
            api.call("POST", f"/校时单/{t['id']}/失败回滚")


def main(base: str) -> int:
    api = Api(base)
    errs: list[str] = []

    def check(ok, msg):
        if not ok:
            errs.append(msg)

    # 1) 先改钟规速率：200ppm→720ms 上限，再 500ppm→1800ms 上限。
    for rate in (200, 500):
        st, rules = api.call("PATCH", "/钟规", {"slew_rate_ppm": rate, "slew_tick_ms": 3_600_000})
        check(st == 200, f"改速 {rate} 失败 {st} {rules}")
        print(f"改钟规速率={rate}ppm → 本步上限={rules['slew_cap_ms']}ms")

    close_open(api)
    # 2) 剩余=30ms：小于请求 500 与两档上限（720/1800）。
    st, _ = api.call("PATCH", "/源钟/2", {"offset_ms": 30})
    check(st == 200, "设源钟偏移失败")
    st, t = api.call("POST", "/校时单", {"device_id": 1, "source_id": 2, "mode": "缓变"})
    check(st == 200, f"开单失败 {st} {t}")
    rem0 = remain_of(api, t["id"])
    _, before = api.call("GET", "/设备/1")
    print(f"开单#{t['id']} 剩余旁读={rem0}ms")

    # 3) 拧表：剩余小于两者，delta 必须等于剩余。
    st, receipt = api.call("POST", f"/拧表/{t['id']}", {"apply_ms": 500})
    check(st == 200, f"拧表失败 {st} {receipt}")
    rem1 = remain_of(api, t["id"])
    _, after = api.call("GET", "/设备/1")
    moved = after["local_ms"] - before["local_ms"]
    print(
        f"拧表 请求=500 上限={receipt['cap_ms']} delta={receipt['delta_ms']} "
        f"受限={receipt['bound_by']} 剩余前={receipt['remain_before_ms']} 剩余后={receipt['remain_after_ms']} 剩余旁读={rem1}"
    )
    check(rem0 == 30, f"剩余前应=30 实={rem0}")
    check(receipt["bound_by"] == "剩余", f"受限应=剩余 实={receipt['bound_by']}")
    check(receipt["delta_ms"] == 30, f"delta 应=剩余30 实={receipt['delta_ms']}")
    check(receipt["remain_after_ms"] == 0, "回执剩余后应=0")
    check(rem1 == 0, f"剩余旁读应同跳到0 实={rem1}")
    check(moved == receipt["delta_ms"], f"设备位移 {moved} != 回执 delta {receipt['delta_ms']}")
    check(receipt["remain_before_ms"] - receipt["remain_after_ms"] == receipt["delta_ms"], "剩余差 != delta")

    # 4) 再拧：拒绝，读数与剩余不动（不双计）。
    _, before2 = api.call("GET", "/设备/1")
    st, _ = api.call("POST", f"/拧表/{t['id']}", {"apply_ms": 500})
    _, after2 = api.call("GET", "/设备/1")
    rem2 = remain_of(api, t["id"])
    print(f"再拧一次：状态={st} 设备位移={after2['local_ms'] - before2['local_ms']} 剩余旁读={rem2}")
    check(st == 409, f"剩余为0再拧应拒 实={st}")
    check(after2["local_ms"] == before2["local_ms"], "拒绝后设备不得动")
    check(rem2 == rem1, "拒绝后剩余旁读不得变")

    # 5) 步进单误走 apply 路径：拒绝且剩余旁读不变。
    close_open(api)
    st, step_t = api.call("POST", "/校时单", {"device_id": 2, "source_id": 2, "mode": "步进"})
    check(st == 200, f"步进单开单失败 {st} {step_t}")
    step_rem0 = remain_of(api, step_t["id"])
    _, b3 = api.call("GET", "/设备/2")
    st, body = api.call("POST", f"/拧表/{step_t['id']}", {"apply_ms": 500})
    step_rem1 = remain_of(api, step_t["id"])
    _, a3 = api.call("GET", "/设备/2")
    print(f"步进单误走拧表：状态={st} 设备位移={a3['local_ms'] - b3['local_ms']} 剩余旁读 {step_rem0}→{step_rem1}")
    check(st == 409, f"步进单走 apply 路径应拒 实={st}")
    check(a3["local_ms"] == b3["local_ms"], "拒绝后设备不得动")
    check(step_rem0 == step_rem1, "拒绝后剩余旁读不得变")

    if errs:
        for e in errs:
            print(f"  !! {e}")
        print(f"结论：失败 {len(errs)} 项")
        return 1
    print("结论：剩余小于两者时单计不双加，剩余旁读与回执/设备位移同跳，步进单误走 apply 被拒")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:12400"))
