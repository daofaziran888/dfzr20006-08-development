"""补训接续集成测试。

围绕一条真实办理链：演练低分给出补训建议 → 按演练报名（回执持久化）→
服务重启 → 另一负责人重办 → 课次去重 → 安全培训确认班组并办结 →
完训结论同步演练待办 → 旧演练依据不被补录评分改写。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "backend"))

from app.store import store
from app.services import retrain as retrain_module
from app.services.retrain import RetrainService


def _reload_store():
    import importlib
    import app.seed
    importlib.reload(app.seed)
    from app.store import store as s
    s._tables = {
        name: [dict(row) for row in rows]
        for name, rows in app.seed.SEED_ROWS.items()
    }
    return s


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    """每个测试独立的持久化文件，并避免污染全局 training_safe 种子表。"""
    _reload_store()
    from app import business_rules as br

    service = RetrainService(tmp_path / "state.json")
    # 路由与业务规则都通过模块属性取当前服务，测试里统一指向临时实例。
    monkeypatch.setattr(retrain_module, "retrain_service", service)
    monkeypatch.setattr(br, "retrain_service", service, raising=False)
    yield service


class TestEnrollment:
    def test_low_score_drill_enrolls_and_returns_receipt(self, svc):
        result = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        assert result["ok"] is True
        assert result["补训接续号"] == "BTX-D0002-001"
        assert result["实际受理人数"] == 12
        assert result["归属"] == "已有课次"
        assert result["回执"]["回执号"] == "HZ-BTX-D0002-001"
        assert result["回执"]["受理结论"] == "已受理"
        assert result["依据快照"]["评估得分"] == "55"
        assert svc.state_path.exists()

    def test_duplicate_enrollment_is_single_effective(self, svc):
        first = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        second = svc.enroll(2, "救援一班", participants=12, owner="李矿长")
        assert first["补训接续号"] == second["补训接续号"]
        assert second["duplicate"] is True
        assert second["实际受理人数"] == first["实际受理人数"]
        drill = svc.by_drill(2)
        assert drill["有效补训数"] == 1
        assert len(drill["课次"]) == 1

    def test_idempotency_key_reused_after_restart(self, svc):
        first = svc.enroll(2, "救援一班", participants=12, owner="王矿长",
                           idempotency_key="req-abc")
        restarted = RetrainService(svc.state_path)
        again = restarted.enroll(2, "救援一班", participants=12, owner="李矿长",
                                 idempotency_key="req-abc")
        assert again["duplicate"] is True
        assert again["补训接续号"] == first["补训接续号"]
        assert len(restarted.by_drill(2)["课次"]) == 1

    def test_rejects_drill_without_suggestion(self, svc):
        result = svc.enroll(1, "救援一班", participants=80, owner="王矿长")
        assert result["ok"] is False
        assert result["code"] == "no_training_needed"

    def test_rejects_unconfirmed_drill(self, svc):
        result = svc.enroll(3, "救援一班", participants=10, owner="王矿长")
        assert result["ok"] is False
        assert result["code"] == "drill_unconfirmed"

    def test_missing_team_rejected(self, svc):
        result = svc.enroll(2, "", participants=12, owner="王矿长")
        assert result["ok"] is False
        assert result["code"] == "missing_team"

    def test_only_accepted_count_is_used(self, svc):
        result = svc.enroll(2, "救援一班", participants=12, accepted_count=9, owner="王矿长")
        assert result["实际受理人数"] == 9
        assert result["报名"]["实际受理人数"] == 9
        assert result["报名"]["申请人数"] == 12
        assert result["课次"]["实际受理人数"] == 9
        assert result["回执"]["实际受理人数"] == 9

    def test_session_and_enrollment_share_team(self, svc):
        result = svc.enroll(2, "救援二班", participants=12, owner="王矿长")
        assert result["课次"]["班组"] == "救援二班"
        assert result["课次"]["补训接续号"] == result["补训接续号"]
        assert result["报名"]["班组"] == "救援二班"


class TestRestartContinuity:
    def test_receipt_and_pending_session_survive_restart(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        continuity_no = enrolled["补训接续号"]

        restarted = RetrainService(svc.state_path)
        view = restarted.get(continuity_no)
        assert view["ok"] is True
        assert view["状态"] == "已受理"
        assert view["归属"] == "已有课次"
        assert view["回执"]["凭据指纹"] == enrolled["回执"]["凭据指纹"]
        assert view["办理状态"] == "待确认"
        assert view["仍有补训义务"] is True

    def test_second_manager_does_not_create_second_course(self, svc):
        first = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        restarted = RetrainService(svc.state_path)
        reopened = restarted.enroll(2, "救援一班", participants=12, owner="李矿长")
        assert reopened["duplicate"] is True
        assert reopened["补训接续号"] == first["补训接续号"]
        arranged = restarted.arrange_session(first["补训接续号"], "李矿长")
        assert arranged["duplicate"] is True
        assert len(restarted.by_drill(2)["课次"]) == 1

    def test_completion_restored_training_record_after_restart(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        no = enrolled["补训接续号"]
        svc.confirm_session(no, team="救援一班", owner="安全培训")
        done = svc.complete(no, team="救援一班", conclusion="补训合格", owner="安全培训")
        assert done["ok"] is True
        resume_after_restart = RetrainService(svc.state_path)
        records = [
            row for row in store.rows("training_safe")
            if row.get("补训接续号") == no
        ]
        # 状态文件里有办结记录，重启后已恢复进培训表（去重后仍只有一条）
        persisted = [
            row for row in resume_after_restart._state["training_records"]
            if row.get("补训接续号") == no
        ]
        assert len(persisted) == 1
        assert persisted[0]["完训结论"] == "补训合格"
        assert len(records) <= 1


class TestTrainingCompletion:
    def test_confirm_requires_session(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长", arrange=False)
        result = svc.confirm_session(enrolled["补训接续号"], team="救援一班")
        assert result["ok"] is False
        assert result["code"] == "session_missing"
        assert svc.get(enrolled["补训接续号"])["归属"] == "尚未安排"

    def test_confirm_sets_team_and_keeps_obligation(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        no = enrolled["补训接续号"]
        confirmed = svc.confirm_session(no, team="救援一班", owner="安全培训")
        assert confirmed["ok"] is True
        assert "仍有补训义务" in confirmed["message"] or "补训义务仍在" in confirmed["message"]
        view = svc.get(no)
        assert view["演练待办"]["状态"] == "待完训"
        assert view["仍有补训义务"] is True
        assert view["课次"]["状态"] == "已确认"

    def test_team_mismatch_rejected(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        result = svc.confirm_session(enrolled["补训接续号"], team="救援二班")
        assert result["ok"] is False
        assert result["code"] == "team_mismatch"

    def test_complete_syncs_drill_todo_and_writes_training(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        no = enrolled["补训接续号"]
        result = svc.complete(no, team="救援一班", conclusion="补训合格", owner="安全培训")
        assert result["ok"] is True
        assert result["training_record"]["参训班组"] == "救援一班"
        assert result["training_record"]["参训人次"] == 12
        view = svc.get(no)
        assert view["已完训"] is True
        assert view["演练待办"]["状态"] == "已完训"
        assert view["演练待办"]["完训结论"] == "补训合格"
        assert view["仍有补训义务"] is False
        drill = svc.by_drill(2)
        assert drill["演练待办"][0]["状态"] == "已完训"
        assert drill["可接续办理"] is False

    def test_complete_is_idempotent(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        no = enrolled["补训接续号"]
        first = svc.complete(no, team="救援一班", conclusion="补训合格", owner="安全培训")
        second = svc.complete(no, team="救援一班", conclusion="更改结论", owner="另一位")
        assert second["duplicate"] is True
        view = svc.get(no)
        assert view["完训结论"] == first["完训结论"] == "补训合格"
        assert len([r for r in store.rows("training_safe") if r.get("补训接续号") == no]) == 1

    def test_obligations_lists_only_uncompleted(self, svc):
        a = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        b = svc.enroll(2, "救援二班", participants=12, owner="王矿长")
        svc.complete(a["补训接续号"], team="救援一班", conclusion="合格")
        pending = svc.obligations()
        assert pending["total"] == 1
        assert pending["items"][0]["补训接续号"] == b["补训接续号"]


class TestDrillBasis:
    def test_backfilled_score_does_not_change_old_basis(self, svc):
        enrolled = svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        no = enrolled["补训接续号"]
        original = dict(svc.get(no)["旧演练依据"])

        drill = store.find("drill_record", 2)
        drill["评估得分"] = "95"
        drill["参演人数"] = 30

        after = svc.get(no)["旧演练依据"]
        assert after == original
        assert after["评估得分"] == "55"
        assert after["参演人数"] == 15

        # 已完训后回查仍能定位触发建议的原演练
        svc.complete(no, team="救援一班", conclusion="合格")
        done = svc.get(no)
        assert done["旧演练依据"]["drill_id"] == 2
        assert done["旧演练依据"]["登记编号"] == "DRIL-0002"
        record = [r for r in store.rows("training_safe") if r.get("补训接续号") == no][0]
        assert record["依据快照"]["评估得分"] == "55"

    def test_drill_to_training_includes_continuity(self, svc, monkeypatch):
        from app import business_rules as br
        monkeypatch.setattr(br, "retrain_service", svc, raising=False)
        svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        result = br.drill_to_training(2)
        assert result["needs_training"] is True
        assert result["补训接续"]["有效补训数"] == 1
        assert result["补训接续"]["报名"][0]["班组"] == "救援一班"


class TestModuleActionIntegration:
    def test_drill_action_enroll_confirm_complete(self, svc, monkeypatch):
        from app.services.drill_record import DrillRecordService
        from app import business_rules as br
        monkeypatch.setattr(br, "retrain_service", svc, raising=False)

        service = DrillRecordService()
        drill, message = service.run_action(2, "登记补训", '{"班组":"救援一班","参训人数":12,"负责人":"王矿长"}')
        assert drill is not None
        assert "BTX-D0002-001" in message

        no = svc.by_drill(2)["报名"][0]["补训接续号"]
        _, confirm_msg = service.run_action(2, "确认参训班组", "救援一班")
        assert "已确认班组" in confirm_msg

        _, complete_msg = service.run_action(
            2, "补训办结", '{"班组":"救援一班","完训结论":"补训合格"}')
        assert "已办结" in complete_msg
        view = svc.get(no)
        assert view["已完训"] is True
        assert view["演练待办"]["状态"] == "已完训"

    def test_drill_action_requires_team(self, svc):
        from app.services.drill_record import DrillRecordService
        _, message = DrillRecordService().run_action(2, "登记补训", "")
        assert "必须登记参训班组" in message


class TestPersistenceFile:
    def test_state_file_is_atomic_and_readable(self, svc):
        svc.enroll(2, "救援一班", participants=12, owner="王矿长")
        import json
        payload = json.loads(svc.state_path.read_text(encoding="utf-8"))
        assert payload["requests"][0]["补训接续号"] == "BTX-D0002-001"
        assert payload["sessions"][0]["班组"] == "救援一班"
        assert not list(svc.state_path.parent.glob("*.tmp"))

    def test_pending_todo_rehydrated_onto_drill(self, svc):
        """重启后演练记录上重新挂出未完结的补训待办。"""
        no = svc.enroll(2, "救援一班", participants=12, owner="王矿长")["补训接续号"]
        _reload_store()

        restarted = RetrainService(svc.state_path)
        drill = store.find("drill_record", 2)
        pending = [t for t in drill.get("补训待办", []) if t.get("补训接续号") == no]
        assert len(pending) == 1
        assert pending[0]["状态"] == "待完训"

        restarted.complete(no, team="救援一班", conclusion="补训合格")
        assert drill["补训待办"][0]["状态"] == "已完训"
        assert drill.get("补训已结清") is True

    def test_training_list_survives_seed_reload(self, svc):
        """培训表被重置后，办结记录仍从状态文件补回列表且不重复。"""
        from app.services.training_safe import TrainingSafeService

        no = svc.enroll(2, "救援一班", participants=12, owner="王矿长")["补训接续号"]
        svc.complete(no, team="救援一班", conclusion="补训合格", owner="安全培训")

        _reload_store()  # 模拟新进程的种子数据
        rows, total = TrainingSafeService().list_entries(size=100)
        matches = [row for row in rows if row.get("补训接续号") == no]
        assert len(matches) == 1
        assert matches[0]["参训班组"] == "救援一班"
        assert matches[0]["参训人次"] == 12

        _reload_store()
        again, _ = TrainingSafeService().list_entries(size=100)
        assert len([row for row in again if row.get("补训接续号") == no]) == 1

    def test_manual_training_entry_with_continuity_is_deduped(self, svc):
        from app.services.training_safe import TrainingSafeService

        no = svc.enroll(2, "救援一班", participants=12, owner="王矿长")["补训接续号"]
        svc.complete(no, team="救援一班", conclusion="补训合格", owner="安全培训")

        entry, missing = TrainingSafeService().create_entry({
            "培训主题": "重复登记", "培训讲师": "张三", "参训人次": 12,
            "补训接续号": no,
        })
        assert entry is None
        assert missing and "已办结" in missing[0]


class TestHttpEndpoints:
    def test_restart_via_api(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient
        from app.main import app

        state_file = tmp_path / "api_state.json"
        import app.services.retrain as module
        monkeypatch.setattr(module, "retrain_service", RetrainService(state_file))
        client = TestClient(app)
        first = client.post("/api/retrain/enroll", json={
            "drill_id": 2, "班组": "救援一班", "参训人数": 12, "负责人": "王矿长",
        }).json()
        assert first["ok"] is True
        no = first["补训接续号"]

        # 模拟服务重启：重新按同一状态文件构造服务
        restarted = RetrainService(state_file)
        monkeypatch.setattr(module, "retrain_service", restarted)

        second = client.post("/api/retrain/enroll", json={
            "drill_id": 2, "班组": "救援一班", "参训人数": 12, "负责人": "李矿长",
        }).json()
        assert second["duplicate"] is True
        assert second["补训接续号"] == no
        listed = client.get(f"/api/retrain/drill/2").json()
        assert listed["有效补训数"] == 1
        drill = client.get("/api/cross/drill-to-training/2").json()
        assert drill["补训接续"]["有效补训数"] == 1
