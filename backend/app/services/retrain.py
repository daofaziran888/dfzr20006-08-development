"""补训接续领域服务。

演练评估不达标时会给出补训建议，但建议本身只是一次计算，不能承载后续办理。
本服务把“按演练报名补训 → 生成补训接续号 → 安排课次 → 安全培训确认班组 →
登记完训 → 回写演练待办”做成一条可恢复的流程：

* 报名回执和课次写入本地 JSON 状态文件，服务重启后仍可接续；
* 补训接续号按“演练 + 班组”唯一，同一演练同一班组重复报名只产生一次有效补训；
* 受理人数、演练依据快照在首次报名时固化，后续补录评分不会改动旧培训依据；
* 课次、报名、培训记录都关联同一班组，重复安排课次时返回已有课次而不是新建；
* 未完成培训的报名始终保留补训义务，完训结论会同步到演练待办。

状态文件路径可通过环境变量 ``RETRAIN_STATE_FILE`` 指定；未指定时放在
``backend/.state/retrain_state.json``。写入使用临时文件 + 原子替换，避免进程
中断留下半个 JSON。所有公开方法都在同一把可重入锁内完成读写，保证同一进程内
并发请求不会重复生成接续号或课次。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.store import store

DEFAULT_STATE_FILE = Path(__file__).resolve().parents[2] / ".state" / "retrain_state.json"

STATE_VERSION = 1

# 与 business_rules.drill_to_training 保持一致的两个阈值。
TRAINING_SCORE_THRESHOLD = 60
TRAINING_PARTICIPANT_THRESHOLD = 10


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _numeric(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


class RetrainService:
    """补训接续的记录、编排与状态流转。"""

    def __init__(self, state_path: str | Path | None = None) -> None:
        self._lock = threading.RLock()
        env_path = os.environ.get("RETRAIN_STATE_FILE")
        self.state_path = Path(state_path or env_path or DEFAULT_STATE_FILE)
        self._state = self._empty_state()
        self._load()
        self._rehydrate_training_records()
        self._rehydrate_todos_to_drills()

    def _rehydrate_todos_to_drills(self) -> None:
        """重启后把未完结的补训待办重新挂到演练记录上。

        演练表是进程内存，重启会丢掉补训待办字段；报名与课次以状态文件为准，
        这里按接续号补回，避免演练页看不到仍在等待确认/完训的事项。
        """
        for todo in self._state["todos"]:
            if str(todo.get("状态")) == "已完训":
                continue
            drill = store.find("drill_record", int(todo.get("演练id", 0)))
            if drill is None:
                continue
            pending = drill.setdefault("补训待办", [])
            if not any(
                str(item.get("补训接续号", "")) == str(todo.get("补训接续号", ""))
                for item in pending
            ):
                pending.append(dict(todo))

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "version": STATE_VERSION,
            "next_request_id": 1,
            "next_session_id": 1,
            "requests": [],
            "sessions": [],
            "todos": [],
            "training_records": [],
        }

    def _load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # 状态文件损坏时保留现场，不阻断服务启动；后续写入会覆盖新状态。
            try:
                self.state_path.replace(self.state_path.with_suffix(".corrupt"))
            except OSError:
                pass
            return
        if not isinstance(payload, dict):
            return
        for key in ("requests", "sessions", "todos", "training_records"):
            value = payload.get(key)
            if isinstance(value, list):
                self._state[key] = value
        self._state["next_request_id"] = int(payload.get("next_request_id") or 1)
        self._state["next_session_id"] = int(payload.get("next_session_id") or 1)
        self._ensure_next_ids()

    def _save(self) -> None:
        self._ensure_next_ids()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(self._state, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.state_path)

    def _ensure_next_ids(self) -> None:
        max_request = max(
            (int(item.get("id", 0)) for item in self._state["requests"]),
            default=0,
        )
        max_session = max(
            (int(item.get("id", 0)) for item in self._state["sessions"]),
            default=0,
        )
        self._state["next_request_id"] = max(int(self._state["next_request_id"]), max_request + 1)
        self._state["next_session_id"] = max(int(self._state["next_session_id"]), max_session + 1)

    def _rehydrate_training_records(self) -> None:
        """服务重启后把已办结的培训记录补回安全培训表。

        报名与课次的权威数据在状态文件里；培训表是进程内存，重启后从状态文件
        恢复一条等价记录，保证培训页仍能查到办结结果。
        """
        records = self._state["training_records"]
        if not records:
            return
        rows = store.rows("training_safe")
        existing = {str(row.get("登记编号", "")) for row in rows}
        for record in records:
            registration = str(record.get("登记编号", ""))
            if registration and registration in existing:
                continue
            restored = dict(record)
            used_ids = {int(row.get("id", 0)) for row in rows}
            if int(restored.get("id", 0)) in used_ids:
                restored["id"] = max(used_ids, default=0) + 1
            rows.append(restored)
            existing.add(registration)

    def training_rows(self) -> list[dict[str, Any]]:
        """安全培训列表：在进程内存培训表之上补齐状态文件里的办结记录。

        新进程启动时如果培训表已被别处重置（例如测试重载种子数据），这里按
        登记编号补回，保证补训办结结果始终可查且不重复。
        """
        with self._lock:
            merged = [dict(row) for row in store.rows("training_safe")]
            seen = {str(row.get("登记编号", "")) for row in merged}
            for record in self._state["training_records"]:
                registration = str(record.get("登记编号", ""))
                if registration in seen:
                    continue
                merged.append(dict(record))
                seen.add(registration)
        return merged

    def remember_training_record(self, record: dict[str, Any]) -> None:
        """把通过安全培训模块手工登记的补训记录也写入持久化状态。"""
        registration = str(record.get("登记编号", ""))
        if not registration:
            return
        with self._lock:
            for existing in self._state["training_records"]:
                if str(existing.get("登记编号", "")) == registration:
                    return
            self._state["training_records"].append(dict(record))
            self._save()

    def reset(self, *, remove_file: bool = True) -> None:
        """测试与本地演示用：清空内存状态，可按需删除持久化文件。"""
        with self._lock:
            self._state = self._empty_state()
            if remove_file:
                try:
                    self.state_path.unlink()
                except FileNotFoundError:
                    pass

    # ------------------------------------------------------------------
    # 查询辅助
    # ------------------------------------------------------------------

    def _find_request(self, continuity_no: str) -> dict[str, Any] | None:
        for request in self._state["requests"]:
            if str(request.get("补训接续号", "")) == continuity_no:
                return request
        return None

    def _find_request_by_team(self, drill_id: int, team: str) -> dict[str, Any] | None:
        for request in self._state["requests"]:
            if int(request.get("drill_id", 0)) == drill_id and _clean(request.get("班组")) == team:
                return request
        return None

    def _find_request_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        if not idempotency_key:
            return None
        for request in self._state["requests"]:
            if str(request.get("idempotency_key", "")) == idempotency_key:
                return request
        return None

    def _session_for_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        session_id = request.get("课次id")
        for session in self._state["sessions"]:
            if session_id is not None and int(session.get("id", 0)) == int(session_id):
                return session
        for session in self._state["sessions"]:
            if str(session.get("补训接续号", "")) == str(request.get("补训接续号", "")):
                return session
        return None

    def _todo_for_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        for todo in self._state["todos"]:
            if str(todo.get("补训接续号", "")) == str(request.get("补训接续号", "")):
                return todo
        return None

    def _next_continuity_no(self, drill_id: int) -> str:
        prefix = f"BTX-D{drill_id:04d}-"
        used = {
            str(request.get("补训接续号", ""))
            for request in self._state["requests"]
            if int(request.get("drill_id", 0)) == drill_id
        }
        sequence = 1
        while f"{prefix}{sequence:03d}" in used:
            sequence += 1
        return f"{prefix}{sequence:03d}"

    # ------------------------------------------------------------------
    # 演练依据
    # ------------------------------------------------------------------

    @staticmethod
    def _drill_suggestion(drill: dict[str, Any]) -> dict[str, Any]:
        score = _numeric(drill.get("评估得分", 0)) or 0.0
        participants = _positive_int(drill.get("参演人数")) or 0
        reasons: list[str] = []
        if score < TRAINING_SCORE_THRESHOLD:
            reasons.append(f"演练得分 {drill.get('评估得分')} 低于60分")
        if participants < TRAINING_PARTICIPANT_THRESHOLD:
            reasons.append(f"参演人数 {participants} 不足10人")
        return {
            "needs_training": bool(reasons),
            "reason": "；".join(reasons),
            "score": score,
            "participants": participants,
        }

    def _drill_basis(self, drill: dict[str, Any], suggestion: dict[str, Any]) -> dict[str, Any]:
        """报名时固化的演练依据，后续补录评分不会回写这份快照。"""
        return {
            "drill_id": int(drill.get("id", 0)),
            "登记编号": drill.get("登记编号", ""),
            "演练科目": drill.get("演练科目", ""),
            "演练日期": drill.get("演练日期", ""),
            "评估得分": drill.get("评估得分", ""),
            "参演人数": drill.get("参演人数", ""),
            "演练状态": drill.get("status", ""),
            "触发建议": suggestion.get("reason", ""),
            "培训建议": suggestion.get("needs_training", False),
            "快照时间": _now(),
        }

    # ------------------------------------------------------------------
    # 视图
    # ------------------------------------------------------------------

    def _view(self, request: dict[str, Any]) -> dict[str, Any]:
        session = self._session_for_request(request)
        todo = self._todo_for_request(request)
        snapshot = request.get("依据快照", {})
        current_drill = store.find("drill_record", int(request.get("drill_id", 0)))
        completed = str(request.get("状态", "")) == "已完训"
        archived = current_drill is None
        if completed:
            stage = "已完训"
        elif session is None:
            stage = "尚未安排"
        elif str(session.get("状态", "")) == "已确认":
            stage = "已确认待完训"
        else:
            stage = "待确认"
        view = dict(request)
        view.update({
            "补训接续号": request.get("补训接续号", ""),
            "continuity_no": request.get("补训接续号", ""),
            "status": request.get("状态", ""),
            "归属": "已有课次" if session else "尚未安排",
            "has_session": session is not None,
            "已有课次": session is not None,
            "session": dict(session) if session else None,
            "课次": dict(session) if session else None,
            "todo": dict(todo) if todo else None,
            "演练待办": dict(todo) if todo else None,
            "回执": dict(request.get("报名回执") or {}),
            "receipt": dict(request.get("报名回执") or {}),
            "drill_basis": dict(snapshot),
            "依据快照": dict(snapshot),
            "旧演练依据": dict(snapshot),
            # 当前演练可能被补录过评分，仅作对照；依据快照始终是报名时的原值。
            "当前演练": dict(current_drill) if current_drill else None,
            "演练已归档": archived,
            "办结培训记录": self._training_record_for(request),
            "办理状态": stage,
            "已完训": completed,
            "仍有补训义务": not completed,
        })
        return view

    def _event(self, request: dict[str, Any], action: str, actor: str, detail: str = "") -> None:
        request.setdefault("操作记录", []).append({
            "时间": _now(),
            "操作": action,
            "操作人": actor,
            "说明": detail,
        })

    def _ok(self, request: dict[str, Any], *, message: str, duplicate: bool = False,
            extra: dict[str, Any] | None = None) -> dict[str, Any]:
        view = self._view(request)
        payload: dict[str, Any] = {
            "ok": True,
            "duplicate": duplicate,
            "message": message,
            "补训接续号": view["补训接续号"],
            "continuity_no": view["补训接续号"],
            "班组": view.get("班组", ""),
            "实际受理人数": view.get("实际受理人数", 0),
            "accepted_count": view.get("实际受理人数", 0),
            "状态": view.get("状态", ""),
            "status": view.get("状态", ""),
            "办理状态": view.get("办理状态", ""),
            "归属": view["归属"],
            "has_session": view["has_session"],
            "报名": view,
            "request": view,
            "回执": view["回执"],
            "receipt": view["回执"],
            "课次": view["课次"],
            "session": view["课次"],
            "演练待办": view["演练待办"],
            "依据快照": view["依据快照"],
            "drill_basis": view["依据快照"],
            "旧演练依据": view["旧演练依据"],
            "当前演练": view["当前演练"],
            "办结培训记录": view["办结培训记录"],
            "仍有补训义务": view["仍有补训义务"],
        }
        if extra:
            payload.update(extra)
        return payload

    @staticmethod
    def _error(message: str, code: str = "invalid", **extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": False, "message": message, "code": code}
        payload.update(extra)
        return payload

    # ------------------------------------------------------------------
    # 报名
    # ------------------------------------------------------------------

    def enroll(
        self,
        drill_id: int,
        team: str,
        participants: Any = None,
        owner: str | None = None,
        *,
        accepted_count: Any = None,
        idempotency_key: str | None = None,
        arrange: bool = True,
        plan_date: str | None = None,
        instructor: str | None = None,
        location: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """按待补训演练登记报名，签发并持久化报名回执。

        ``arrange`` 为真时在同一事务内创建课次（默认），因此“报名 + 排课”要么
        都成功落盘，要么都不发生；服务在返回回执前中断时，重复提交会按
        ``(drill_id, 班组)`` 命中同一条报名与同一个课次，不会生成第二次有效补训。
        """
        team = _clean(team)
        owner = _clean(owner) or "未署名负责人"
        key = _clean(idempotency_key)

        with self._lock:
            drill = store.find("drill_record", int(drill_id))
            if drill is None:
                return self._error(f"演练记录 {drill_id} 不存在", "drill_not_found")

            # 先按幂等键 / 演练+班组找已有报名：即使演练评分后来被补录，
            # 原报名的受理结果与接续号也必须保持不变。
            existing = self._find_request_by_key(key) or self._find_request_by_team(
                int(drill_id), team)
            if existing is not None:
                if int(existing.get("drill_id", 0)) != int(drill_id):
                    return self._error(
                        f"幂等键已被演练 {existing.get('drill_id')} 使用", "idempotency_conflict")
                # 中断后的重试可能没有重复携带班组；按幂等键命中时沿用原班组。
                if team and _clean(existing.get("班组")) != team:
                    return self._error(
                        f"幂等键已被班组 {existing.get('班组')} 使用", "idempotency_conflict")
                if not team:
                    team = _clean(existing.get("班组"))
                if arrange and self._session_for_request(existing) is None and \
                        str(existing.get("状态")) != "已完训":
                    self._create_session(existing, owner, plan_date=plan_date,
                                         instructor=instructor, location=location, note=note)
                    self._event(existing, "补排课次", owner, "重复报名时补齐尚缺的课次")
                self._event(existing, "重复报名", owner, "沿用原报名受理结果")
                self._save()
                return self._ok(
                    existing,
                    duplicate=True,
                    message=(
                        f"该演练该班组已有有效补训 {existing.get('补训接续号')}，"
                        f"沿用原受理结果（{existing.get('实际受理人数')} 人），不重复生成课次"
                    ),
                )

            if not team:
                return self._error("必须登记参训班组", "missing_team")

            suggestion = self._drill_suggestion(drill)
            if str(drill.get("status")) != "已确认":
                return self._error("演练记录未确认，不能登记补训", "drill_unconfirmed")
            if not suggestion["needs_training"]:
                return self._error("该演练未产生补训建议，无需登记补训", "no_training_needed")

            requested = _positive_int(participants)
            if requested is None:
                requested = _positive_int(drill.get("参演人数"))
            if requested is None:
                return self._error("参训人数必须是正整数", "invalid_participants")
            accepted = _positive_int(accepted_count) or requested

            continuity_no = self._next_continuity_no(int(drill_id))
            snapshot = self._drill_basis(drill, suggestion)
            issued_at = _now()
            fingerprint = hashlib.sha256(
                f"{continuity_no}|{drill_id}|{team}|{accepted}|{issued_at}".encode("utf-8")
            ).hexdigest()[:16]
            receipt = {
                "回执号": f"HZ-{continuity_no}",
                "回执编号": f"HZ-{continuity_no}",
                "补训接续号": continuity_no,
                "drill_id": int(drill_id),
                "班组": team,
                "报名人": owner,
                "申请人数": requested,
                "实际受理人数": accepted,
                "受理结论": "已受理",
                "受理时间": issued_at,
                "凭据指纹": fingerprint,
                "依据快照": dict(snapshot),
            }
            request = {
                "id": int(self._state["next_request_id"]),
                "补训接续号": continuity_no,
                "drill_id": int(drill_id),
                "班组": team,
                "报名人": owner,
                "报名时间": issued_at,
                "状态": "已受理",
                "申请人数": requested,
                "实际受理人数": accepted,
                "报名回执": receipt,
                "依据快照": dict(snapshot),
                "idempotency_key": key,
                "备注": _clean(note),
                "课次id": None,
                "课次号": "",
                "完训时间": None,
                "完训结论": None,
                "办结人": None,
                "确认班组": False,
                "操作记录": [],
            }
            self._state["next_request_id"] += 1
            self._state["requests"].append(request)
            self._event(request, "报名受理", owner,
                        f"受理 {accepted} 人，签发回执 {receipt['回执号']}")

            if arrange:
                self._create_session(request, owner, plan_date=plan_date,
                                     instructor=instructor, location=location, note=note)

            self._save()
            return self._ok(
                request,
                message=(
                    f"补训报名已受理，接续号 {continuity_no}，实际受理 {accepted} 人；"
                    + ("课次已生成" if arrange else "尚未安排课次")
                ),
            )

    # ------------------------------------------------------------------
    # 课次
    # ------------------------------------------------------------------

    def _create_session(
        self,
        request: dict[str, Any],
        owner: str,
        *,
        plan_date: str | None = None,
        instructor: str | None = None,
        location: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self._session_for_request(request)
        if existing is not None:
            return existing
        continuity_no = str(request.get("补训接续号", ""))
        session = {
            "id": int(self._state["next_session_id"]),
            "课次号": f"KC-{continuity_no}",
            "补训接续号": continuity_no,
            "报名id": int(request.get("id", 0)),
            "drill_id": int(request.get("drill_id", 0)),
            "班组": request.get("班组", ""),
            "状态": "待确认",
            "安排人": _clean(owner) or request.get("报名人", ""),
            "计划日期": _clean(plan_date) or date.today().isoformat(),
            "培训讲师": _clean(instructor) or "待定",
            "培训地点": _clean(location),
            "实际受理人数": int(request.get("实际受理人数", 0)),
            "依据快照": dict(request.get("依据快照") or {}),
            "备注": _clean(note),
            "创建时间": _now(),
            "确认时间": None,
            "确认人": None,
            "完训时间": None,
            "完训结论": None,
        }
        self._state["next_session_id"] += 1
        self._state["sessions"].append(session)
        request["课次id"] = session["id"]
        request["课次号"] = session["课次号"]
        self._upsert_todo(request, "待完训", session=session)
        self._event(request, "安排课次", session["安排人"],
                    f"课次 {session['课次号']} 待确认，人数按受理结果 {session['实际受理人数']} 人")
        return session

    def _upsert_todo(
        self,
        request: dict[str, Any],
        status: str,
        *,
        session: dict[str, Any] | None = None,
        conclusion: str | None = None,
    ) -> dict[str, Any]:
        todo = self._todo_for_request(request)
        if todo is None:
            todo = {"补训接续号": request.get("补训接续号", "")}
            self._state["todos"].append(todo)
        if session is None:
            session = self._session_for_request(request)
        todo.update({
            "演练id": request.get("drill_id", 0),
            "班组": request.get("班组", ""),
            "报名id": request.get("id", 0),
            "报名人": request.get("报名人", ""),
            "课次号": (session or {}).get("课次号", ""),
            "安排人": (session or {}).get("安排人", ""),
            "状态": status,
            "完训结论": conclusion,
            "更新时间": _now(),
            "依据快照": dict(request.get("依据快照") or {}),
        })
        self._sync_todo_to_drill(todo)
        return todo

    @staticmethod
    def _sync_todo_to_drill(todo: dict[str, Any]) -> None:
        """把补训待办同步到演练记录，演练页打开的待办列表以这里为准。"""
        drill = store.find("drill_record", int(todo.get("演练id", 0)))
        if drill is None:
            return
        pending = drill.setdefault("补训待办", [])
        for index, item in enumerate(pending):
            if str(item.get("补训接续号", "")) == str(todo.get("补训接续号", "")):
                pending[index] = dict(todo)
                break
        else:
            pending.append(dict(todo))
        if str(todo.get("状态")) == "已完训" and not any(
            str(item.get("状态")) != "已完训" for item in pending
        ):
            drill["补训已结清"] = True

    def arrange_session(
        self,
        continuity_no: str,
        owner: str | None = None,
        *,
        team: str | None = None,
        plan_date: str | None = None,
        instructor: str | None = None,
        location: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """按接续号安排课次；已经安排过就返回原课次，不重复建课。"""
        owner = _clean(owner) or "安全培训负责人"
        with self._lock:
            request = self._find_request(continuity_no)
            if request is None:
                return self._error(f"补训接续号 {continuity_no} 不存在", "continuity_not_found")
            if team is not None and _clean(team) != _clean(request.get("班组")):
                return self._error(
                    f"班组与报名不一致：报名班组为 {request.get('班组')}",
                    "team_mismatch",
                    expected_team=request.get("班组"),
                )
            if str(request.get("状态")) == "已完训":
                return self._ok(request, duplicate=True,
                                message=f"补训 {continuity_no} 已完训，沿用原课次")
            existing = self._session_for_request(request)
            if existing is not None:
                self._event(request, "重复安排", owner, f"沿用已有课次 {existing.get('课次号')}")
                self._save()
                return self._ok(
                    request,
                    duplicate=True,
                    message=(
                        f"该演练该班组已有课次 {existing.get('课次号')}，"
                        "不重复安排，人数沿用实际受理结果"
                    ),
                )
            session = self._create_session(
                request, owner, plan_date=plan_date,
                instructor=instructor, location=location, note=note)
            self._save()
            return self._ok(
                request,
                message=f"已安排课次 {session.get('课次号')}，待安全培训确认班组",
            )

    def confirm_session(
        self,
        continuity_no: str,
        *,
        team: str | None = None,
        owner: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """安全培训确认班组与课次；确认后仍未完训，补训义务继续保留。"""
        owner = _clean(owner) or "安全培训负责人"
        with self._lock:
            request = self._find_request(continuity_no)
            if request is None:
                return self._error(f"补训接续号 {continuity_no} 不存在", "continuity_not_found")
            if team is not None and _clean(team) != _clean(request.get("班组")):
                return self._error(
                    f"接续号不属于该班组：报名班组为 {request.get('班组')}",
                    "team_mismatch",
                    expected_team=request.get("班组"),
                )
            if str(request.get("状态")) == "已完训":
                return self._ok(request, duplicate=True,
                                message=f"补训 {continuity_no} 已完训，无需重复确认")
            session = self._session_for_request(request)
            if session is None:
                return self._error(
                    f"补训 {continuity_no} 尚未安排课次，不能确认班组",
                    "session_missing",
                )
            if str(session.get("状态")) == "已确认":
                self._event(request, "重复确认", owner, "课次已确认")
                self._save()
                return self._ok(request, duplicate=True,
                                message=f"课次 {session.get('课次号')} 已确认，沿用原确认结果")
            session["状态"] = "已确认"
            session["确认时间"] = _now()
            session["确认人"] = owner
            request["确认班组"] = True
            request["确认班组时间"] = session["确认时间"]
            self._upsert_todo(request, "待完训", session=session)
            self._event(request, "确认班组", owner,
                        f"确认班组 {request.get('班组')}，课次 {session.get('课次号')}；尚未完训")
            self._save()
            return self._ok(
                request,
                message=(
                    f"已确认班组 {request.get('班组')} 与课次 {session.get('课次号')}；"
                    "报名成功但尚未完训，补训义务仍在"
                ),
            )

    # ------------------------------------------------------------------
    # 完训
    # ------------------------------------------------------------------

    def _ensure_training_record(
        self,
        request: dict[str, Any],
        session: dict[str, Any] | None,
        *,
        owner: str,
        conclusion: str,
        instructor: str | None,
        subject: str | None,
        pass_rate: Any,
        note: str | None,
    ) -> dict[str, Any]:
        registration = f"TRAI-{request.get('补训接续号', '')}"
        rows = store.rows("training_safe")
        for row in rows:
            if str(row.get("登记编号", "")) == registration:
                return row
        snapshot = request.get("依据快照") or {}
        record_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        record = {
            "id": record_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "培训主题": _clean(subject) or (
                f"{snapshot.get('演练科目', '') or '演练'}补训"),
            "培训讲师": _clean(instructor) or "安全培训",
            "参训人次": int(request.get("实际受理人数", 0)),
            "考核通过率": _clean(pass_rate) if pass_rate is not None else "",
            "登记编号": registration,
            "补训接续号": request.get("补训接续号", ""),
            "参训班组": request.get("班组", ""),
            "drill_id": request.get("drill_id", 0),
            "报名id": request.get("id", 0),
            "课次号": (session or {}).get("课次号", ""),
            "负责人": owner,
            "生效版本": "v1",
            "备注说明": (
                f"由演练 {snapshot.get('登记编号', '')} 补训办结登记；"
                f"依据快照得分 {snapshot.get('评估得分', '')}，完成结论 {conclusion}"
            ),
            "完训结论": conclusion,
            "依据快照": dict(snapshot),
        }
        rows.append(record)
        self._state["training_records"].append(dict(record))
        return record

    def complete(
        self,
        continuity_no: str,
        *,
        team: str | None = None,
        conclusion: str | None = None,
        owner: str | None = None,
        instructor: str | None = None,
        subject: str | None = None,
        pass_rate: Any = None,
        note: str | None = None,
        auto_arrange: bool = True,
    ) -> dict[str, Any]:
        """安全培训登记办结；完训结论同步回演练待办。

        已办结的补训再次提交时返回原办结结果，不覆盖首次完训结论，也不改变
        报名时固化的演练依据。
        """
        owner = _clean(owner) or "安全培训负责人"
        conclusion = _clean(conclusion) or "完训"
        with self._lock:
            request = self._find_request(continuity_no)
            if request is None:
                return self._error(f"补训接续号 {continuity_no} 不存在", "continuity_not_found")
            if team is not None and _clean(team) != _clean(request.get("班组")):
                return self._error(
                    f"接续号不属于该班组：报名班组为 {request.get('班组')}",
                    "team_mismatch",
                    expected_team=request.get("班组"),
                )
            if str(request.get("状态")) == "已完训":
                self._event(request, "重复办结", owner, "沿用原完训结论")
                self._save()
                return self._ok(
                    request,
                    duplicate=True,
                    message=f"补训 {continuity_no} 已完训，沿用原办结结果",
                    extra={"training_record": self._training_record_for(request)},
                )

            session = self._session_for_request(request)
            if session is None:
                if not auto_arrange:
                    return self._error(
                        f"补训 {continuity_no} 尚未安排课次，不能登记完训",
                        "session_missing",
                    )
                session = self._create_session(request, owner, instructor=instructor, note=note)
            if str(session.get("状态")) == "待确认":
                session["状态"] = "已确认"
                session["确认时间"] = _now()
                session["确认人"] = owner
                request["确认班组"] = True
                request["确认班组时间"] = session["确认时间"]
                self._event(request, "确认班组", owner,
                            f"办结时确认班组 {request.get('班组')}")

            completed_at = _now()
            request["状态"] = "已完训"
            request["完训时间"] = completed_at
            request["完训结论"] = conclusion
            request["办结人"] = owner
            session["状态"] = "已完训"
            session["完训时间"] = completed_at
            session["完训结论"] = conclusion
            self._upsert_todo(request, "已完训", session=session, conclusion=conclusion)
            record = self._ensure_training_record(
                request, session, owner=owner, conclusion=conclusion,
                instructor=instructor, subject=subject, pass_rate=pass_rate, note=note,
            )
            self._event(request, "登记完训", owner,
                        f"完训结论 {conclusion}，同步演练待办；培训记录 {record.get('登记编号')}")
            self._save()
            return self._ok(
                request,
                message=(
                    f"补训 {continuity_no} 已办结，班组 {request.get('班组')} "
                    f"{request.get('实际受理人数')} 人，完训结论已同步演练待办"
                ),
                extra={
                    "training_record": record,
                    "完训结论": conclusion,
                    "completion": {
                        "补训接续号": continuity_no,
                        "班组": request.get("班组"),
                        "实际受理人数": request.get("实际受理人数"),
                        "完训时间": completed_at,
                        "完训结论": conclusion,
                        "办结人": owner,
                    },
                },
            )

    def _training_record_for(self, request: dict[str, Any]) -> dict[str, Any] | None:
        registration = f"TRAI-{request.get('补训接续号', '')}"
        for row in store.rows("training_safe"):
            if str(row.get("登记编号", "")) == registration:
                return row
        for record in self._state["training_records"]:
            if str(record.get("登记编号", "")) == registration:
                return record
        return None

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def get(self, continuity_no: str) -> dict[str, Any]:
        with self._lock:
            request = self._find_request(continuity_no)
            if request is None:
                return self._error(f"补训接续号 {continuity_no} 不存在", "continuity_not_found")
            return {"ok": True, "message": "", **self._view(request)}

    def find_continuity(self, drill_id: int, team: str | None = None) -> str:
        """按演练（可选班组）找到已有补训接续号，供模块动作复用。"""
        with self._lock:
            for request in self._state["requests"]:
                if int(request.get("drill_id", 0)) != int(drill_id):
                    continue
                if team and _clean(request.get("班组")) != _clean(team):
                    continue
                return str(request.get("补训接续号", ""))
        return ""

    @staticmethod
    def _snapshot_suggestion(requests: list[dict[str, Any]]) -> dict[str, Any]:
        """演练主记录已归档时，用报名时固化的快照还原补训建议。"""
        reasons = [
            str(request.get("依据快照", {}).get("触发建议", ""))
            for request in requests
            if request.get("依据快照", {}).get("触发建议")
        ]
        return {
            "needs_training": bool(reasons),
            "reason": "；".join(dict.fromkeys(reasons)),
            "score": None,
            "participants": None,
            "from_snapshot": True,
        }

    def by_drill(self, drill_id: int) -> dict[str, Any]:
        with self._lock:
            drill = store.find("drill_record", int(drill_id))
            requests = [
                request for request in self._state["requests"]
                if int(request.get("drill_id", 0)) == int(drill_id)
            ]
            if drill is None and not requests:
                return self._error(f"演练记录 {drill_id} 不存在", "drill_not_found")
            suggestion = (
                self._drill_suggestion(drill) if drill is not None
                else self._snapshot_suggestion(requests)
            )
            views = [self._view(request) for request in requests]
            sessions = [
                dict(session) for session in self._state["sessions"]
                if int(session.get("drill_id", 0)) == int(drill_id)
            ]
            todos = [
                dict(todo) for todo in self._state["todos"]
                if int(todo.get("演练id", 0)) == int(drill_id)
            ]
            pending_sessions = [s for s in sessions if str(s.get("状态")) == "待确认"]
            obligations = [view for view in views if not view.get("已完训")]
            return {
                "ok": True,
                "message": "",
                "drill_id": int(drill_id),
                "演练": drill,
                "suggestion": suggestion,
                "needs_training": suggestion["needs_training"],
                "reason": suggestion["reason"],
                "补训建议": suggestion["reason"],
                "报名": views,
                "enrollments": views,
                "课次": sessions,
                "sessions": sessions,
                "演练待办": todos,
                "todos": todos,
                "有效补训数": len(views),
                "待确认课次": pending_sessions,
                "可接续办理": bool(pending_sessions or obligations),
                "补训义务": obligations,
                "obligations": obligations,
                "归属": {view.get("班组", ""): view.get("归属") for view in views},
            }

    def todos(self, *, drill_id: int | None = None, pending_only: bool = False) -> dict[str, Any]:
        with self._lock:
            rows = [dict(todo) for todo in self._state["todos"]]
        if drill_id is not None:
            rows = [todo for todo in rows if int(todo.get("演练id", 0)) == int(drill_id)]
        if pending_only:
            rows = [todo for todo in rows if str(todo.get("状态")) != "已完训"]
        return {"ok": True, "total": len(rows), "items": rows, "演练待办": rows}

    def obligations(self) -> dict[str, Any]:
        with self._lock:
            views = [
                self._view(request) for request in self._state["requests"]
                if str(request.get("状态")) != "已完训"
            ]
        return {
            "ok": True,
            "total": len(views),
            "items": views,
            "补训义务": views,
            "message": f"仍有 {len(views)} 个班组未完成补训" if views else "补训义务已全部完成",
        }


retrain_service = RetrainService()
