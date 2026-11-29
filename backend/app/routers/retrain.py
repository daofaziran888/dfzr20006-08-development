"""补训接续 API：报名回执、课次安排、安全培训确认与办结、演练依据回查。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.services import retrain as retrain_module

router = APIRouter(prefix="/api/retrain", tags=["补训接续"])


def _service():
    # 运行时取模块属性，便于服务重建（重启/测试）后路由仍指向当前实例。
    return retrain_module.retrain_service


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    return payload or {}


@router.get("/obligations")
def list_obligations() -> dict:
    """报名成功但尚未完训的补训义务。"""
    return _service().obligations()


@router.get("/todos")
def list_todos(drill_id: int | None = None, pending_only: bool = False) -> dict:
    """演练侧待办：完训结论从这里同步回来。"""
    return _service().todos(drill_id=drill_id, pending_only=pending_only)


@router.get("/drill/{drill_id}")
def drill_retraining(drill_id: int) -> dict:
    """回查某场演练的补训建议、报名、课次与待办（含旧演练依据快照）。"""
    return _service().by_drill(drill_id)


@router.get("/{continuity_no}")
def get_retraining(continuity_no: str) -> dict:
    """按补训接续号回查报名、回执、课次与办理状态。"""
    return _service().get(continuity_no)


@router.post("/enroll")
def enroll(payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
    """按待补训演练登记报名；同一演练同一班组只算一次有效补训。

    请求字段：drill_id、班组、参训人数（可选，缺省取演练参演人数）、
    实际受理人数（可选）、负责人、幂等键 idempotency_key、
    arrange（默认 true，报名时直接排课）、计划日期、培训讲师、培训地点、备注。
    """
    body = _body(payload)
    return _service().enroll(
        drill_id=int(body.get("drill_id") or body.get("演练id") or 0),
        team=body.get("班组") or body.get("team") or "",
        participants=body.get("参训人数", body.get("participants")),
        owner=body.get("负责人") or body.get("owner"),
        accepted_count=body.get("实际受理人数", body.get("accepted_count")),
        idempotency_key=body.get("idempotency_key") or body.get("幂等键"),
        arrange=bool(body.get("arrange", True)),
        plan_date=body.get("计划日期") or body.get("plan_date"),
        instructor=body.get("培训讲师") or body.get("instructor"),
        location=body.get("培训地点") or body.get("location"),
        note=body.get("备注") or body.get("note"),
    )


@router.post("/{continuity_no}/arrange")
def arrange_session(continuity_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
    """按接续号安排补训课次；重复安排返回已有课次。"""
    body = _body(payload)
    return _service().arrange_session(
        continuity_no,
        owner=body.get("负责人") or body.get("owner"),
        team=body.get("班组") or body.get("team"),
        plan_date=body.get("计划日期") or body.get("plan_date"),
        instructor=body.get("培训讲师") or body.get("instructor"),
        location=body.get("培训地点") or body.get("location"),
        note=body.get("备注") or body.get("note"),
    )


@router.post("/{continuity_no}/confirm")
def confirm_session(continuity_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
    """安全培训按接续号确认参训班组与课次。"""
    body = _body(payload)
    return _service().confirm_session(
        continuity_no,
        team=body.get("班组") or body.get("team"),
        owner=body.get("负责人") or body.get("owner"),
        note=body.get("备注") or body.get("note"),
    )


@router.post("/{continuity_no}/complete")
def complete_session(continuity_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict:
    """安全培训登记办结，并把完训结论同步到演练待办。"""
    body = _body(payload)
    return _service().complete(
        continuity_no,
        team=body.get("班组") or body.get("team"),
        conclusion=body.get("完训结论") or body.get("conclusion"),
        owner=body.get("负责人") or body.get("owner"),
        instructor=body.get("培训讲师") or body.get("instructor"),
        subject=body.get("培训主题") or body.get("subject"),
        pass_rate=body.get("考核通过率", body.get("pass_rate")),
        note=body.get("备注") or body.get("note"),
        auto_arrange=bool(body.get("auto_arrange", True)),
    )
