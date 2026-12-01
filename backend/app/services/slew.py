"""缓变拧表的步长口径（唯一真源）与落账。

本步实际 delta 只有一条公式：

    delta = 符号 × min(请求 apply_ms, 速率换算上限, |剩余|)

其中：
  速率换算上限 = floor(slew_rate_ppm × slew_tick_ms / 1_000_000)

- 请求小于上限：按请求推进（不得偷换成速率臂）。
- 请求大于上限：截到上限（“按速率换算出本步上限再截”）。
- 剩余小于两者：只推进到目标，单计一次，不双加。
- 任一环节失败：整个事务回滚，设备读数回到申请前水位。
"""
from __future__ import annotations

from dataclasses import dataclass

RATE_PPM_SCALE = 1_000_000
DELTA_SOURCE = "min(请求apply_ms, 速率换算上限, 剩余)"


class SlewError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def rate_cap_ms(rate_ppm: int, tick_ms: int) -> int:
    """把钟规速率换算成本步允许推进的上限（ms）。"""
    if rate_ppm <= 0 or tick_ms <= 0:
        return 0
    return (rate_ppm * tick_ms) // RATE_PPM_SCALE


@dataclass(frozen=True)
class SlewPlan:
    request_ms: int
    cap_ms: int
    rate_ppm: int
    tick_ms: int
    target_ms: int
    remain_before_ms: int
    delta_ms: int
    remain_after_ms: int
    bound_by: str
    delta_source: str = DELTA_SOURCE

    def as_dict(self) -> dict:
        return {
            "request_ms": self.request_ms,
            "cap_ms": self.cap_ms,
            "rate_ppm": self.rate_ppm,
            "tick_ms": self.tick_ms,
            "target_ms": self.target_ms,
            "remain_before_ms": self.remain_before_ms,
            "delta_ms": self.delta_ms,
            "remain_after_ms": self.remain_after_ms,
            "bound_by": self.bound_by,
            "delta_source": self.delta_source,
        }


def plan_slew(
    request_ms: int,
    rate_ppm: int,
    tick_ms: int,
    remain_before_ms: int,
    target_ms: int,
) -> SlewPlan:
    """纯函数：同样的输入永远得到同样的步长与受限来源。"""
    if request_ms < 0:
        raise SlewError(400, "apply_ms 不能为负")
    if request_ms == 0:
        raise SlewError(400, "apply_ms 必须大于 0，拒绝空拧")
    cap = rate_cap_ms(rate_ppm, tick_ms)
    if cap <= 0:
        raise SlewError(409, "钟规速率换算的本步上限为 0，拒绝空拧")
    remain_abs = abs(remain_before_ms)
    if remain_abs == 0:
        raise SlewError(409, "剩余为 0，无可推进")
    magnitude = min(request_ms, cap, remain_abs)
    sign = 1 if remain_before_ms > 0 else -1
    delta = sign * magnitude
    if remain_abs <= request_ms and remain_abs <= cap:
        bound_by = "剩余"
    elif cap <= request_ms:
        bound_by = "速率上限"
    else:
        bound_by = "请求"
    return SlewPlan(
        request_ms=request_ms,
        cap_ms=cap,
        rate_ppm=rate_ppm,
        tick_ms=tick_ms,
        target_ms=target_ms,
        remain_before_ms=remain_before_ms,
        delta_ms=delta,
        remain_after_ms=remain_before_ms - delta,
        bound_by=bound_by,
    )


def slew_row(row) -> dict:
    """审计行对外口径：remain_after_ms 是 remain_ms 的别名，同源不重复存。"""
    d = dict(row)
    d["remain_after_ms"] = d["remain_ms"]
    return d


def insert_audit(conn, ticket_id: int, device_id: int, plan: SlewPlan, at: str) -> int:
    """落拧步审计行；这是回执 delta 的唯一来源。"""
    cur = conn.execute(
        """
        INSERT INTO slew_runs(
          ticket_id, rate_ppm, remain_ms, at, result, device_id,
          request_ms, cap_ms, tick_ms, delta_ms, remain_before_ms, target_ms,
          bound_by, delta_source
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            ticket_id,
            plan.rate_ppm,
            plan.remain_after_ms,
            at,
            "拧表推进",
            device_id,
            plan.request_ms,
            plan.cap_ms,
            plan.tick_ms,
            plan.delta_ms,
            plan.remain_before_ms,
            plan.target_ms,
            plan.bound_by,
            plan.delta_source,
        ),
    )
    return cur.lastrowid


def apply_slew(conn, ticket_id: int, request_ms: int, at: str) -> tuple[dict, SlewPlan]:
    """在调用方的写事务内执行一步拧表。

    调用方必须先 `BEGIN IMMEDIATE`，保证读钟规、算步长、改设备、写回执
    看到的是同一份快照；任一步抛错由 db() 统一回滚。
    """
    t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
    if not t:
        raise SlewError(404, "校时单不存在")
    if t["status"] != "在途":
        raise SlewError(409, "校时单不在途")
    if t["mode"] != "缓变":
        raise SlewError(409, "本单不是缓变模式，拒绝走拧表 apply 路径")
    rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
    if not rules:
        raise SlewError(409, "钟规不存在")
    d = conn.execute("SELECT * FROM devices WHERE id=?", (t["device_id"],)).fetchone()
    if not d:
        raise SlewError(409, "设备不存在")
    remain_before = t["target_ms"] - d["local_ms"]
    plan = plan_slew(request_ms, rules["slew_rate_ppm"], rules["slew_tick_ms"], remain_before, t["target_ms"])
    conn.execute("UPDATE devices SET local_ms=? WHERE id=?", (d["local_ms"] + plan.delta_ms, d["id"]))
    run_id = insert_audit(conn, ticket_id, d["id"], plan, at)
    row = conn.execute("SELECT * FROM slew_runs WHERE id=?", (run_id,)).fetchone()
    return slew_row(row), plan
