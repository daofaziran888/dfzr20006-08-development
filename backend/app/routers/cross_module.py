"""跨模块业务流程API端点。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query

from app import business_rules as br
from app.schemas import ActionResult
from app.store import store

router = APIRouter(prefix="/api/cross", tags=["跨模块流程"])


# ---- Flow 1: 矿山登记 → 证照管理 → 井巷设计 ----

@router.get("/mine-to-license/{mine_id}")
def mine_to_license(mine_id: int) -> dict:
    """检查矿山登记状态以供证照审批。"""
    return br.flow_mine_to_license(mine_id)


@router.get("/license-to-shaft/{mine_id}")
def license_to_shaft(mine_id: int) -> dict:
    """检查井巷设计前置条件（矿山确认+有效证照）。"""
    return br.flow_license_to_shaft(mine_id)


# ---- Flow 2: 井巷设计 → 通风系统 → 瓦斯监测 ----

@router.get("/shaft-to-ventilation/{shaft_id}")
def shaft_to_ventilation(shaft_id: int) -> dict:
    return br.flow_shaft_to_ventilation(shaft_id)


@router.get("/ventilation-to-gas/{vent_id}")
def ventilation_to_gas(vent_id: int) -> dict:
    return br.flow_ventilation_to_gas(vent_id)


# ---- Flow 3: 瓦斯监测 → 巡检计划 → 巡检记录 ----

@router.get("/gas-thresholds")
def gas_thresholds() -> dict:
    """获取所有超阈值的瓦斯监测记录。"""
    alerts = br.check_gas_thresholds()
    return {"count": len(alerts), "alerts": alerts}


@router.post("/gas-trigger-inspect/{gas_id}")
def gas_trigger_inspect(gas_id: int) -> dict:
    """瓦斯超阈值时自动生成巡检计划。"""
    return br.gas_trigger_inspect_plan(gas_id)


# ---- Flow 4: 巡检记录 → 隐患整改 ----

@router.post("/inspect-to-hazard/{log_id}")
def inspect_to_hazard(log_id: int) -> dict:
    """巡检不合格时自动生成隐患整改记录。"""
    return br.inspect_log_to_hazard(log_id)


# ---- Flow 5: 隐患整改 → 整改验收 ----

@router.get("/hazard-verify/{hazard_id}")
def hazard_verify(hazard_id: int) -> dict:
    """检查整改验收条件。"""
    return br.verify_hazard_rectify(hazard_id)


# ---- Flow 6: 应急预案 → 演练记录 → 安全培训 ----

@router.get("/plan-to-drill/{plan_id}")
def plan_to_drill(plan_id: int) -> dict:
    return br.flow_plan_to_drill(plan_id)


@router.get("/drill-to-training/{drill_id}")
def drill_to_training(drill_id: int) -> dict:
    return br.drill_to_training(drill_id)


# ---- 演练补训接续：报名回执 → 课次 → 培训确认 → 办结 ----

@router.get("/drill-retraining/{drill_id}")
def drill_retraining(drill_id: int) -> dict:
    """回查某场演练的补训建议、报名回执、课次与待办。"""
    from app.services import retrain as retrain_module
    return retrain_module.retrain_service.by_drill(drill_id)


@router.post("/drill-retraining/{drill_id}/enroll")
def drill_retraining_enroll(drill_id: int, payload: dict = Body(default_factory=dict)) -> dict:
    """按待补训演练登记报名，同一演练同一班组只算一次有效补训。"""
    from app.services import retrain as retrain_module
    body = payload or {}
    return retrain_module.retrain_service.enroll(
        drill_id=drill_id,
        team=body.get("班组") or body.get("team") or "",
        participants=body.get("参训人数", body.get("participants")),
        owner=body.get("负责人") or body.get("owner"),
        accepted_count=body.get("实际受理人数", body.get("accepted_count")),
        idempotency_key=body.get("idempotency_key") or body.get("幂等键"),
        arrange=bool(body.get("arrange", True)),
    )


@router.post("/retraining/{continuity_no}/confirm")
def retraining_confirm(continuity_no: str, payload: dict = Body(default_factory=dict)) -> dict:
    """安全培训按接续号确认参训班组。"""
    from app.services import retrain as retrain_module
    body = payload or {}
    return retrain_module.retrain_service.confirm_session(
        continuity_no,
        team=body.get("班组") or body.get("team"),
        owner=body.get("负责人") or body.get("owner"),
    )


@router.post("/retraining/{continuity_no}/complete")
def retraining_complete(continuity_no: str, payload: dict = Body(default_factory=dict)) -> dict:
    """安全培训登记办结，完训结论同步演练待办。"""
    from app.services import retrain as retrain_module
    body = payload or {}
    return retrain_module.retrain_service.complete(
        continuity_no,
        team=body.get("班组") or body.get("team"),
        conclusion=body.get("完训结论") or body.get("conclusion"),
        owner=body.get("负责人") or body.get("owner"),
    )


@router.get("/retraining-obligations")
def retraining_obligations() -> dict:
    """报名成功但尚未完训的补训义务。"""
    from app.services import retrain as retrain_module
    return retrain_module.retrain_service.obligations()


# ---- Flow 7: 设备检测 → 物资供应 ----

@router.post("/equip-to-supply/{inspect_id}")
def equip_to_supply(inspect_id: int) -> dict:
    """设备检测不合格时自动生成物资供应申请。"""
    return br.equip_inspect_to_supply(inspect_id)


# ---- Flow 8: 事故上报 → 隐患整改 → 闭坑审查 ----

@router.post("/accident-to-hazard/{accident_id}")
def accident_to_hazard(accident_id: int) -> dict:
    """事故上报后自动创建隐患整改。"""
    return br.accident_to_hazard(accident_id)


@router.get("/closure-prerequisites")
def closure_prerequisites() -> dict:
    """闭坑审查前置条件检查。"""
    return br.check_closure_prerequisites()


# ---- Flow 9: 环境影响 → 闭坑审查 ----

@router.get("/env-for-closure/{mine_id}")
def env_for_closure(mine_id: int) -> dict:
    """获取指定矿山环评数据供闭坑审查。"""
    return br.env_for_closure(mine_id)


# ---- Flow 10: 班前会管理 → 巡检计划 ----

@router.post("/foreman-to-inspect/{foreman_id}")
def foreman_to_inspect(foreman_id: int) -> dict:
    """根据班前会出勤自动分配巡检任务。"""
    return br.foreman_to_inspect(foreman_id)


# ---- Business rules ----

@router.get("/license-expiry")
def license_expiry() -> dict:
    """检查即将过期的证照。"""
    expiring = br.check_license_expiry()
    return {"count": len(expiring), "expiring": expiring}


@router.get("/rectify-overdue")
def rectify_overdue() -> dict:
    """检查逾期的隐患整改项。"""
    return {"overdue": br.check_rectify_overdue()}


@router.get("/rectify-overview")
def rectify_overview() -> dict:
    """隐患整改概览。"""
    return br.get_rectify_overview()


# ---- Dashboard ----

@router.get("/dashboard")
def cross_dashboard() -> dict:
    """跨模块综合看板。"""
    return br.cross_module_dashboard()


# ---- Persona ----

@router.get("/persona-modules")
def persona_modules(persona: str = Query(..., description="安监员|矿长|技术专家组")):
    modules = br.persona_modules(persona)
    return {
        "persona": persona,
        "desc": br.PERSONA_DESC.get(persona, ""),
        "modules": modules,
        "count": len(modules),
    }


@router.get("/persona-check")
def persona_check(persona: str = Query(...), module: str = Query(...)):
    has_access = br.check_persona_access(persona, module)
    return {"persona": persona, "module": module, "access": has_access}


# ---- Snapshot ----

@router.get("/all-snapshots")
def all_snapshots() -> dict:
    """获取所有模块的领域快照。"""
    from app.services import SERVICES
    return {name: svc.domain_snapshot() for name, svc in SERVICES.items()}