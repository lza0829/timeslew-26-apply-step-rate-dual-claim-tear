from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso
from app.services.slew import SlewError, apply_slew, slew_row
from app.services import apply_mask

router = APIRouter(tags=["拧表轨"])


class SlewTick(BaseModel):
    apply_ms: int = Field(default=500, gt=0, description="本步申请的推进量（ms），须大于 0")


def _unwrap(exc: SlewError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


def _panel_slews_list_impl():
    with db() as conn:
        return [slew_row(r) for r in conn.execute("SELECT * FROM slew_runs ORDER BY id DESC").fetchall()]


@router.get("/拧表/口径")
def slew_basis():
    """读侧复核口径：本步 delta 的唯一真源说明，供对读屏与脚本对齐。"""
    return {
        "delta_source": "min(请求apply_ms, 速率换算上限, 剩余)",
        "rate_cap": "floor(slew_rate_ppm × slew_tick_ms / 1_000_000)",
        "sign": "按剩余符号决定推进方向",
        "bound_by": ["请求", "速率上限", "剩余"],
    }


def _panel_slew_impl(ticket_id: int, body: SlewTick):
    # apply_slew 在 BEGIN IMMEDIATE 内读钟规、算步长、改钟、写审计；
    # 回执字段全部取自同一条审计行，读侧（对读/步长格）与之同源。
    try:
        with db(immediate=True) as conn:
            row, _plan = apply_slew(conn, ticket_id, body.apply_ms, now_iso())
            return row
    except SlewError as exc:
        raise _unwrap(exc)

@router.post("/拧表/{ticket_id}")
def run_slew(ticket_id: int, body: SlewTick):
    out = _panel_slew_impl(ticket_id, body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return apply_mask.after_action(_sc, out)

@router.get("/拧表")
def list_slews():
    out = _panel_slews_list_impl()
    with db() as _sc:
        return apply_mask.overlay_overview(out, _sc)

