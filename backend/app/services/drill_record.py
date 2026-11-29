"""__NAME__领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

import json
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def _remark_payload(remark: str | None) -> dict[str, Any]:
    """动作备注既接受纯文本班组名，也接受 JSON 办理参数。"""
    text = (remark or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            return payload if isinstance(payload, dict) else {}
        except ValueError:
            return {}
    return {"班组": text}


class DrillRecordService(BaseModuleService):
    MODULE = "drill_record"
    ENTITY = "演练活动"
    OPERATION_TERM = "记录演练"
    LIST_FIELDS = ["演练日期", "参演人数", "演练科目", "评估得分", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["演练日期", "参演人数", "演练科目"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录演练": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    # 补训办理动作：报名、确认班组、办结都通过补训接续服务落盘。
    RETRAIN_ACTIONS = {
        "登记补训", "报名补训", "确认补训", "确认参训班组", "补训办结", "办结补训", "安排补训",
    }

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action not in self.RETRAIN_ACTIONS:
            return super().run_action(entry_id, action, remark)

        from app.services.retrain import retrain_service

        drill = store.find(self.MODULE, entry_id)
        if drill is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        payload = _remark_payload(remark)
        team = payload.get("班组") or payload.get("team")
        continuity_no = payload.get("补训接续号") or payload.get("continuity_no")
        owner = payload.get("负责人") or payload.get("owner")

        if action in ("登记补训", "报名补训"):
            result = retrain_service.enroll(
                drill_id=entry_id,
                team=team or "",
                participants=payload.get("参训人数", payload.get("participants")),
                owner=owner,
                accepted_count=payload.get("实际受理人数", payload.get("accepted_count")),
                idempotency_key=payload.get("idempotency_key"),
            )
        elif action in ("确认补训", "确认参训班组"):
            if not continuity_no:
                continuity_no = self._continuity_for_drill_team(entry_id, team)
            if not continuity_no:
                return drill, "未找到可确认的补训接续号"
            result = retrain_service.confirm_session(continuity_no, team=team, owner=owner)
        elif action in ("补训办结", "办结补训"):
            if not continuity_no:
                continuity_no = self._continuity_for_drill_team(entry_id, team)
            if not continuity_no:
                return drill, "未找到可办结的补训接续号"
            result = retrain_service.complete(
                continuity_no,
                team=team,
                conclusion=payload.get("完训结论") or payload.get("conclusion"),
                owner=owner,
            )
        else:  # 安排补训
            if not continuity_no:
                continuity_no = self._continuity_for_drill_team(entry_id, team)
            if not continuity_no:
                return drill, "未找到可安排的补训接续号"
            result = retrain_service.arrange_session(
                continuity_no, owner=owner, team=team)
        return drill, result.get("message", "")

    @staticmethod
    def _continuity_for_drill_team(drill_id: int, team: str | None) -> str:
        from app.services.retrain import retrain_service

        return retrain_service.find_continuity(drill_id, team)
