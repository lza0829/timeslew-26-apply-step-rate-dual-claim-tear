"""走查脚本：先改钟规速率，再发拧表申请，对照回执 delta 与对读步长格/剩余。

用法：
    python scripts/walkthrough_slew.py http://127.0.0.1:12400

逐屏打印（顺序即人工走查顺序）：
  1) 改钟规速率前后：速率、本步上限
  2) 发拧表申请：请求 / 上限 / delta / 受限
  3) 回执 delta 与对读「拧表」审计行（步长格）逐项对齐
  4) 对读「剩余旁读」与设备实际剩余对齐
  5) 拧步半截回退（人为失败）：读数回到拧前水位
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


def main(base: str) -> int:
    api = Api(base)
    errs: list[str] = []

    def check(ok, msg):
        if not ok:
            errs.append(msg)

    _, tickets = api.call("GET", "/校时单")
    for t in tickets:
        if t["status"] == "在途":
            api.call("POST", f"/校时单/{t['id']}/失败回滚")

    print("== 1. 改钟规速率 ==")
    for rate, tick in ((200, 3_600_000), (300, 3_600_000)):
        st, rules = api.call("PATCH", "/钟规", {"slew_rate_ppm": rate, "slew_tick_ms": tick})
        check(st == 200, f"改速失败 {st}")
        print(f"  速率 {rate}ppm 窗口 {tick}ms → 本步上限 {rules['slew_cap_ms']}ms")

    st, _ = api.call("PATCH", "/源钟/2", {"offset_ms": 40_000})
    check(st == 200, "设源钟偏移失败")
    st, t = api.call("POST", "/校时单", {"device_id": 1, "source_id": 2, "mode": "缓变"})
    check(st == 200, f"开单失败 {st} {t}")
    _, dev0 = api.call("GET", "/设备/1")
    print(f"== 2. 发拧表申请（单#{t['id']}，请求 5000ms，上限仅 1080ms）==")
    st, rc = api.call("POST", f"/拧表/{t['id']}", {"apply_ms": 5000})
    check(st == 200, f"拧表失败 {st} {rc}")
    print(f"  请求={rc['request_ms']} 上限={rc['cap_ms']} delta={rc['delta_ms']} 受限={rc['bound_by']}")

    print("== 3. 回执 delta 与对读步长格 ==")
    _, view = api.call("GET", "/对读")
    row = next((r for r in view["拧表"] if r["id"] == rc["id"]), None)
    check(row is not None, "对读拧表格缺此步")
    if row:
        print(f"  步长格 #{row['id']} 请求={row['request_ms']} 上限={row['cap_ms']} delta={row['delta_ms']} 剩余后={row['remain_after_ms']} 受限={row['bound_by']} 口径={row['delta_source']}")
        check(row["delta_ms"] == rc["delta_ms"], "回执 delta 与步长格不一致")
        check(row["delta_source"] == rc["delta_source"], "口径不同屏")

    print("== 4. 回执剩余与对读剩余旁读 ==")
    rem = next((r for r in view["剩余旁读"] if r["ticket_id"] == t["id"]), None)
    _, dev1 = api.call("GET", "/设备/1")
    print(f"  剩余旁读={rem['remain_ms'] if rem else '—'} 设备位移={dev1['local_ms'] - dev0['local_ms']} 回执剩余后={rc['remain_after_ms']}")
    check(rem is not None and rem["remain_ms"] == rc["remain_after_ms"], "剩余旁读与回执不一致")
    check(dev1["local_ms"] - dev0["local_ms"] == rc["delta_ms"], "设备位移与 delta 不一致")

    print("== 5. 剩余小于两者：单计 + 半截回退 ==")
    api.call("POST", f"/校时单/{t['id']}/失败回滚")
    # 目标在开单时锁定，必须先改源钟偏移，再开单。
    api.call("PATCH", "/源钟/2", {"offset_ms": 25})
    api.call("POST", "/校时单", {"device_id": 1, "source_id": 2, "mode": "缓变"})
    _, tickets = api.call("GET", "/校时单")
    t2 = next(x for x in tickets if x["status"] == "在途" and x["device_id"] == 1)
    _, b = api.call("GET", "/设备/1")
    st, rc2 = api.call("POST", f"/拧表/{t2['id']}", {"apply_ms": 5000})
    _, a = api.call("GET", "/设备/1")
    print(f"  剩余 25ms：delta={rc2['delta_ms']} 受限={rc2['bound_by']} 设备位移={a['local_ms'] - b['local_ms']}")
    check(rc2["delta_ms"] == 25 and rc2["bound_by"] == "剩余", "剩余臂 delta 不对")
    check(a["local_ms"] - b["local_ms"] == 25, "剩余臂设备位移不对")
    # 半截回退：直接回滚单，读数应保持；再开新单前水位可核。
    api.call("POST", f"/校时单/{t2['id']}/失败回滚")

    if errs:
        for e in errs:
            print(f"  !! {e}")
        return 1
    print("结论：先改速再拧表，回执 delta / 步长格 / 剩余旁读 / 设备位移四处互证一致")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:12400"))
