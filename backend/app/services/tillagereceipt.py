"""耕耘回执领域服务：承包方交回现场验收实测，导入即回写原派工待办。"""
from __future__ import annotations

import csv
import hashlib
import io
from typing import Any

from app.services import tillage_flow as flow
from app.services.base import BaseModuleService
from app.store import store


COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "派工单号": ("派工单号", "作业单号", "登记编号", "任务编号", "作业单"),
    "田块": ("田块", "田块编号", "地块", "地块编号"),
    "实测深度厘米": ("实测深度厘米", "实测深度", "耕地深度", "深度", "耕深厘米"),
    "旋耕次数": ("旋耕次数", "旋耕遍数", "旋耕", "作业遍数"),
    "执行车辆": ("执行车辆", "车辆", "农机编号", "机具编号", "机车编号"),
    "验收结论": ("验收结论", "验收结果", "实测结论", "质量结论"),
    "签收时点": ("签收时点", "签收时间", "验收时间", "交回时点", "实测时点"),
    "备注说明": ("备注说明", "备注", "说明"),
}

HEADER = ["派工单号", "田块", "实测深度厘米", "旋耕次数", "执行车辆", "验收结论", "签收时点", "备注说明"]


def _pick(row: dict[str, str], field: str) -> str:
    for alias in COLUMN_ALIASES[field]:
        value = row.get(alias)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _clean(value: str) -> str:
    text = value.strip()
    if text.lower() in ("none", "null", "nan", "-", "—"):
        return ""
    return text


def parse_receipts(content: str) -> tuple[list[dict[str, str]], list[str]]:
    """解析回执 CSV；返回数据行和表头层面的错误。"""
    text = content.lstrip("﻿")
    if not text.strip():
        return [], ["回执文件为空"]
    reader = csv.DictReader(io.StringIO(text))
    headers = [str(name or "").strip() for name in (reader.fieldnames or [])]
    if not any(alias in headers for alias in COLUMN_ALIASES["田块"]):
        return [], [f"回执表缺少田块列，表头应为：{'、'.join(HEADER)}"]
    rows: list[dict[str, str]] = []
    for raw in reader:
        row = {_clean(str(key or "")): _clean(str(value or "")) for key, value in raw.items()}
        if not any(row.values()):
            continue
        item = {field: _pick(row, field) for field in COLUMN_ALIASES}
        if not item["派工单号"] and not item["田块"]:
            continue
        rows.append(item)
    return rows, []


class TillageReceiptService(BaseModuleService):
    MODULE = flow.RECEIPT_MODULE
    ENTITY = "耕耘回执"
    OPERATION_TERM = "确认实测"
    ACTION_HOLD = None
    LIST_FIELDS = ["派工单号", "田块", "实测深度厘米", "旋耕次数", "执行车辆", "验收结论", "签收时点", "备注说明"]
    REQUIRED_FIELDS = ["派工单号", "田块", "实测深度厘米", "旋耕次数"]
    STATUS_ORDER = [flow.RECEIPT_PENDING, flow.RECEIPT_READY, flow.RECEIPT_SETTLED, "已撤回"]
    ACTION_RULES = {"确认实测": flow.RECEIPT_READY, "标记补测": flow.RECEIPT_PENDING, "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["标记补测", "撤回记录"]

    def _run_action(self, entry_id: int, action: str):
        row = flow.receipt_by_id(entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "确认实测" and not flow.receipt_complete(row):
            return None, f"缺{'、'.join(flow.missing_items(row))}，不能确认实测；请先补报"
        if row.get("status") == flow.RECEIPT_SETTLED and action != "撤回记录":
            return None, f"{row.get('田块')}已结清，实测以首次回执为准，不再改动"
        row["status"] = target
        row["pending"] = target == flow.RECEIPT_PENDING
        row["abnormal"] = action in self.NEGATIVE_ACTIONS
        task = flow.task_by_id(flow.receipt_task_id(row))
        if task is not None:
            self.task_progress(task)
        return row, f"{self.ENTITY}已{action}"

    # ---- 导入 ---------------------------------------------------------

    def import_text(
        self,
        content: str,
        *,
        filename: str = "",
        task_id: int | None = None,
    ) -> dict[str, Any]:
        """导入回执文件。同一派工同一田块只保留一份实测，重复导入不重复计数。"""
        parsed, header_errors = parse_receipts(content)
        if header_errors:
            return {
                "ok": False, "message": header_errors[0], "imported": 0, "updated": 0,
                "duplicates": 0, "rejected": [], "tasks": [],
            }
        fingerprint = hashlib.sha256(content.encode("utf-8")).hexdigest()
        default_task = flow.task_by_id(task_id) if task_id is not None else None
        if task_id is not None and default_task is None:
            return {
                "ok": False, "message": f"作业单 {task_id} 不存在", "imported": 0, "updated": 0,
                "duplicates": 0, "rejected": [], "tasks": [],
            }
        result: dict[str, Any] = {
            "imported": 0, "updated": 0, "duplicates": 0, "rejected": [], "tasks": [],
        }
        touched: dict[int, dict[str, Any]] = {}
        with store.edit(self.MODULE, "task"):
            for line_no, item in enumerate(parsed, start=2):
                task = flow.task_by_id(task_id) if default_task else flow.task_by_no(item["派工单号"])
                if task is None:
                    result["rejected"].append({
                        "行": line_no, "派工单号": item["派工单号"],
                        "原因": "派工单号不存在，请从作业通知重新导出回执表",
                    })
                    continue
                plot = flow.normalize_plot(item["田块"])
                plots = flow.task_plots(task)
                if not plot:
                    result["rejected"].append({"行": line_no, "派工单号": flow.dispatch_no(task), "原因": "缺少田块"})
                    continue
                if plot not in plots:
                    result["rejected"].append({
                        "行": line_no, "派工单号": flow.dispatch_no(task), "田块": plot,
                        "原因": f"{plot}不在该派工范围（{'、'.join(plots) or '未登记作业田块'}）",
                    })
                    continue
                outcome = self._merge_row(
                    task, plot, item, fingerprint=fingerprint, filename=filename,
                )
                result[outcome] += 1
                touched[int(task["id"])] = task

            for task in touched.values():
                self.sync_task(task)

            summaries = [self.task_progress(task) for task in touched.values()]

        total = result["imported"] + result["updated"]
        if total:
            message = (
                f"已导入{result['imported']}条实测，补全{result['updated']}条；"
                f"重复{result['duplicates']}条未重复计次"
            )
        elif result["duplicates"]:
            message = f"该文件此前已导入，{result['duplicates']}条实测保持首次记录，未重复计次"
        else:
            message = "没有可导入的回执行"
        if result["rejected"]:
            message += f"；{len(result['rejected'])}行未受理"
        return {"ok": total > 0 or result["duplicates"] > 0, "message": message, **result, "tasks": summaries}

    def merge_manual(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """工作台手工登记回执也走同一套去重与待办回写，避免绕过实测口径。"""
        self.create_error = ""
        task = flow.task_by_no(str(values.get("派工单号") or ""))
        plot = flow.normalize_plot(values.get("田块"))
        if task is None:
            self.create_error = "派工单号不存在，请从作业通知导出回执表"
            return None, []
        if plot not in flow.task_plots(task):
            self.create_error = (
                f"{plot or '该田块'}不在该派工范围"
                f"（{'、'.join(flow.task_plots(task)) or '未登记作业田块'}）"
            )
            return None, []
        item = {
            "实测深度厘米": str(values.get("实测深度厘米") or "").strip(),
            "旋耕次数": str(values.get("旋耕次数") or "").strip(),
            "执行车辆": str(values.get("执行车辆") or "").strip(),
            "验收结论": str(values.get("验收结论") or "").strip(),
            "签收时点": str(values.get("签收时点") or "").strip(),
            "备注说明": str(values.get("备注说明") or "").strip(),
        }
        with store.edit(self.MODULE, "task"):
            task = flow.task_by_id(int(task["id"])) or task
            self._merge_row(task, plot, item, fingerprint="", filename="工作台登记")
            self.task_progress(task)
            return flow.find_receipt(int(task["id"]), plot), []

    def _merge_row(
        self,
        task: dict[str, Any],
        plot: str,
        item: dict[str, str],
        *,
        fingerprint: str,
        filename: str,
    ) -> str:
        task_id = int(task["id"])
        existing = flow.find_receipt(task_id, plot)
        if existing is not None and (
            existing.get("status") == flow.RECEIPT_SETTLED or plot in flow.settle_covered(task_id)
        ):
            # 已结清地段沿用首份回执，后到的同一文件或补交件都不能改实测。
            return "duplicates"
        now = flow.now_text()
        if existing is None:
            row = {
                "id": flow.next_id(store.rows(self.MODULE)),
                "status": flow.RECEIPT_PENDING,
                "pending": True,
                "abnormal": False,
                "派工单号": flow.dispatch_no(task),
                "task_id": task_id,
                "田块": plot,
                "实测深度厘米": item["实测深度厘米"],
                "旋耕次数": item["旋耕次数"],
                "执行车辆": item["执行车辆"],
                "验收结论": item["验收结论"],
                "签收时点": item["签收时点"] or now,
                "备注说明": item["备注说明"],
                "回执来源": filename or "回执导入",
                "来源指纹": fingerprint,
            }
            row["status"] = flow.RECEIPT_READY if flow.receipt_complete(row) else flow.RECEIPT_PENDING
            row["abnormal"] = row["status"] == flow.RECEIPT_PENDING
            row["pending"] = row["status"] == flow.RECEIPT_PENDING
            store.rows(self.MODULE).append(row)
            return "imported"

        changed = False
        for field in flow.MEASURE_FIELDS:
            incoming = item.get(field, "")
            if incoming and not str(existing.get(field) or "").strip():
                existing[field] = incoming
                changed = True
        if not str(existing.get("签收时点") or "").strip():
            existing["签收时点"] = item["签收时点"] or now
            changed = True
        if existing["status"] in (flow.RECEIPT_PENDING, flow.RECEIPT_READY):
            status = flow.RECEIPT_READY if flow.receipt_complete(existing) else flow.RECEIPT_PENDING
            if status != existing["status"]:
                existing["status"] = status
                changed = True
            existing["abnormal"] = status == flow.RECEIPT_PENDING
            existing["pending"] = status == flow.RECEIPT_PENDING
        if changed:
            existing.setdefault("回执来源", filename or "回执补交")
            return "updated"
        return "duplicates"

    # ---- 查询与回写 ---------------------------------------------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = self.merge_manual(values)
        return entry, missing

    def receipts_for_task(self, task_id: int) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(self.MODULE)
            if flow.receipt_task_id(row) == task_id
        ]

    def task_progress(self, task: dict[str, Any]) -> dict[str, Any]:
        if not flow.tracked(task):
            return self._plain_progress(task)
        evidence = flow.task_evidence(task)
        task_id = int(task["id"])
        settle = flow.find_settle(task_id)
        settled = evidence["settled_plots"]
        all_done = bool(evidence["plots"]) and len(settled) == len(evidence["plots"])
        progress = []
        for plot in evidence["plots"]:
            receipt = flow.find_receipt(task_id, plot)
            if plot in settled:
                progress.append(f"{plot} 已结清")
            elif flow.receipt_complete(receipt):
                progress.append(
                    f"{plot} {receipt.get('实测深度厘米')}厘米×{receipt.get('旋耕次数')}次"
                )
            elif receipt:
                progress.append(f"{plot} 待补测（{'、'.join(flow.missing_items(receipt))}）")
            else:
                progress.append(f"{plot} 未交回执")
        owed = [
            f"{item['田块']}（{'、'.join(item['缺项'])}）"
            for item in evidence["incomplete"]
        ]
        task["作业田块"] = "、".join(evidence["plots"])
        task["实测进度"] = "；".join(progress)
        task["结清情况"] = (
            "已整趟交割" if all_done
            else (f"部分结清：{'、'.join(settled)}" if settled else "待结清")
        )
        if all_done:
            task["待办说明"] = "无"
        else:
            task["待办说明"] = "待补：" + ("、".join(owed) if owed else "待结清")
        task["签收时点"] = self.latest_signoff(task_id)
        task["pending"] = not all_done
        task["abnormal"] = bool(evidence["incomplete"])
        return {
            "task_id": task_id,
            "dispatch_no": flow.dispatch_no(task),
            "plots": evidence["plots"],
            "settled_plots": settled,
            "completable_plots": evidence["completable_plots"],
            "incomplete": evidence["incomplete"],
            "signed_at": task["签收时点"],
            "settlement_status": settle.get("status") if settle else "未办理",
            "task_status": task.get("status"),
        }

    def sync_task(self, task: dict[str, Any]) -> dict[str, Any]:
        return self.task_progress(task)

    @staticmethod
    def _plain_progress(task: dict[str, Any]) -> dict[str, Any]:
        """普通作业通知没有登记作业田块时，不臆造回执待办。"""
        return {
            "task_id": int(task.get("id", 0) or 0),
            "dispatch_no": flow.dispatch_no(task),
            "plots": [],
            "completable_plots": [],
            "settled_plots": [],
            "incomplete": [],
            "signed_at": "",
            "settlement_status": "未办理",
            "task_status": task.get("status"),
        }

    def latest_signoff(self, task_id: int) -> str:
        stamps = [
            str(row.get("签收时点") or "").strip()
            for row in self.receipts_for_task(task_id)
            if str(row.get("签收时点") or "").strip()
        ]
        return max(stamps) if stamps else ""

    def evidence(self, task_id: int) -> dict[str, Any] | None:
        task = flow.task_by_id(task_id)
        if task is None:
            return None
        progress = self.task_progress(task)
        return {
            "ok": True,
            "task": task,
            "plots": [
                {
                    **row,
                    "缺项": flow.missing_items(flow.find_receipt(task_id, row["田块"])),
                }
                for row in flow.task_evidence(task)["rows"]
            ],
            "progress": progress,
        }

    def template(self) -> str:
        output = io.StringIO()
        output.write("﻿")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(HEADER)
        return output.getvalue()
