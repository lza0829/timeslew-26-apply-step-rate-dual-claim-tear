from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import row_to_dict
from app.services.slew import rate_cap_ms
from app.services import apply_mask

router = APIRouter(tags=["钟规"])


class RulesPatch(BaseModel):
    default_mode: str | None = None
    step_threshold_ms: int | None = None
    slew_rate_ppm: int | None = None
    slew_tick_ms: int | None = None
    stamp_follow: str | None = None


def _panel_rules_get_impl():
    with db() as conn:
        row = row_to_dict(conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone())
        if row:
            row["slew_cap_ms"] = rate_cap_ms(row["slew_rate_ppm"], row["slew_tick_ms"])
        return row


def _panel_rules_impl(body: RulesPatch):
    # 改速与拧表共用同一把写锁：拧表要么读到改前速率，要么读到改后速率，
    # 不会出现「回执写 A、实际按 B 截断」的半截。
    with db(immediate=True) as conn:
        row = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
        if not row:
            raise HTTPException(404, "钟规不存在")
        default_mode = body.default_mode or row["default_mode"]
        step_threshold_ms = body.step_threshold_ms if body.step_threshold_ms is not None else row["step_threshold_ms"]
        slew_rate_ppm = body.slew_rate_ppm if body.slew_rate_ppm is not None else row["slew_rate_ppm"]
        slew_tick_ms = body.slew_tick_ms if body.slew_tick_ms is not None else row["slew_tick_ms"]
        stamp_follow = body.stamp_follow or row["stamp_follow"]
        if default_mode not in ("步进", "缓变"):
            raise HTTPException(400, "default_mode 只能是 步进 或 缓变")
        if stamp_follow not in ("跟新钟", "跟旧钟"):
            raise HTTPException(400, "stamp_follow 只能是 跟新钟 或 跟旧钟")
        if slew_rate_ppm <= 0:
            raise HTTPException(400, "slew_rate_ppm 必须为正整数")
        if slew_tick_ms <= 0:
            raise HTTPException(400, "slew_tick_ms 必须为正整数")
        conn.execute(
            "UPDATE clock_rules SET default_mode=?, step_threshold_ms=?, slew_rate_ppm=?, slew_tick_ms=?, stamp_follow=? WHERE id=1",
            (default_mode, step_threshold_ms, slew_rate_ppm, slew_tick_ms, stamp_follow),
        )
        updated = row_to_dict(conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone())
        updated["slew_cap_ms"] = rate_cap_ms(updated["slew_rate_ppm"], updated["slew_tick_ms"])
        return updated

@router.patch("/钟规")
def patch_rules(body: RulesPatch):
    out = _panel_rules_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return apply_mask.after_policy(_sc, out)

@router.get("/钟规")
def get_rules():
    out = _panel_rules_get_impl()
    with db() as _sc:
        return apply_mask.overlay_overview(out, _sc)

