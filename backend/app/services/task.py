"""作业通知领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.store import store


def _receipt_service():
    from app.services import service_for
    return service_for("tillagereceipt")


class TaskService(BaseModuleService):
    MODULE = "task"
    ENTITY = "作业单"
    OPERATION_TERM = "发送通知"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "作业日期", "作业类型", "田块编号", "农机编号", "登记编号", "负责人", "生效版本", "备注说明",
        "作业田块", "实测进度", "结清情况", "待办说明", "签收时点",
    ]
    REQUIRED_FIELDS = ["作业日期", "作业类型", "田块编号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "发送通知": "已确认", "提交确认": "待确认", "撤回记录": "已撤回",
        "实测结清": "已结清", "整趟交割": "已结清", "整趟申请": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    DERIVED_FIELDS = ["实测进度", "结清情况", "待办说明", "签收时点", "作业田块"]

    def create_entry(self, values: dict):
        # 实测进度、结清情况等由回执与结清回写，登记时不允许手填。
        clean = {key: value for key, value in values.items() if key not in self.DERIVED_FIELDS}
        if clean.get("田块编号") and not clean.get("作业田块"):
            clean["作业田块"] = clean["田块编号"]
        return super().create_entry(clean)

    def run_action(self, entry_id: int, action: str):
        if action in ("实测结清", "整趟交割", "整趟申请"):
            # 结清与申请是跨模块回写，不套通用的单模块事务。
            return self._run_action(entry_id, action)
        return super().run_action(entry_id, action)

    def list_entries(self, **kwargs):
        items, total = super().list_entries(**kwargs)
        receipt_service = _receipt_service()
        for item in items:
            if receipt_service is not None:
                receipt_service.task_progress(item)
        return items, total

    def get_entry(self, entry_id: int):
        entry = store.find(self.MODULE, entry_id)
        receipt_service = _receipt_service()
        if entry is not None and receipt_service is not None:
            receipt_service.task_progress(entry)
        return entry

    def _run_action(self, entry_id: int, action: str):
        from app.services import tillagesettle
        if action == "实测结清":
            result = tillagesettle.TillageSettleService().settle_task(entry_id)
            if not result.get("ok"):
                return None, str(result.get("message"))
            return result.get("task") or store.find(self.MODULE, entry_id), str(result.get("message"))
        if action == "整趟交割":
            result = tillagesettle.TillageSettleService().settle_task(entry_id, mode="整趟交割")
            if not result.get("ok"):
                return None, str(result.get("message"))
            return result.get("task") or store.find(self.MODULE, entry_id), str(result.get("message"))
        if action == "整趟申请":
            result = tillagesettle.TillageSettleService().request_whole(entry_id)
            if not result.get("ok"):
                return None, str(result.get("message"))
            return store.find(self.MODULE, entry_id), str(result.get("message"))
        return super()._run_action(entry_id, action)

    def match_machine(self, task_id: int) -> dict:
        """任务调度 → 农机调配：根据作业类型匹配农机资源。"""
        from app.store import store
        task = store.find(self.MODULE, task_id)
        if not task:
            return {"ok": False, "error": f"作业单 {task_id} 不存在"}
        machines = store.rows("machine")
        task_type = task.get("作业类型", "")
        matched = [m for m in machines if task_type.casefold() in (m.get("登记编号", "").casefold())]
        available = [m for m in machines if m.get("status") == "已确认" and not m.get("异常标记")]
        return {
            "ok": True,
            "task_type": task_type,
            "field_code": task.get("田块编号"),
            "matched_machines": len(matched),
            "available_machines": len(available),
            "suggested": matched[:3] if matched else available[:3],
        }
