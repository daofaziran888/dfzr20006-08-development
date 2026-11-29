"""__NAME__领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class TrainingSafeService(BaseModuleService):
    MODULE = "training_safe"
    ENTITY = "培训记录"
    OPERATION_TERM = "登记培训"
    LIST_FIELDS = ["培训主题", "培训讲师", "参训人次", "考核通过率", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["培训主题", "培训讲师", "参训人次"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记培训": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """培训列表合并补训办结记录：服务重启或内存重置后办结结果仍可查。"""
        from app.services.retrain import retrain_service

        rows = retrain_service.training_rows()
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """手工登记培训时若填写补训接续号，则与补训办结结果去重并持久化。"""
        from app.services.retrain import retrain_service

        continuity_no = str(values.get("补训接续号") or "").strip()
        if continuity_no:
            registration = f"TRAI-{continuity_no}"
            for row in retrain_service.training_rows():
                if str(row.get("登记编号", "")) == registration:
                    return None, [f"补训接续号 {continuity_no} 已办结，不能重复登记"]
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        if continuity_no:
            entry["补训接续号"] = continuity_no
            entry["参训班组"] = values.get("参训班组")
            retrain_service.remember_training_record(entry)
        return entry, missing
