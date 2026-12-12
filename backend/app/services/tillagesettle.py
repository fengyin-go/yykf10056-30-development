"""耕耘交割结清领域服务：值班员按已核实地段办理，未办地段保留在原派工通知里补交。"""
from __future__ import annotations

import csv
import io
from typing import Any

from app.services import tillage_flow as flow
from app.services.base import BaseModuleService
from app.store import store

SETTLE_FIELDS = [
    "派工单号", "作业单id", "结清方式", "覆盖田块", "待办说明",
    "结清时点", "值班员", "关联回执", "欠项说明",
]
HEADER = [
    "派工单号", "作业单id", "结清方式", "覆盖田块", "待办说明",
    "结清时点", "值班员", "关联回执", "欠项说明", "状态",
]


class TillageSettleService(BaseModuleService):
    MODULE = flow.SETTLE_MODULE
    ENTITY = "耕耘交割"
    OPERATION_TERM = "办理结清"
    ACTION_HOLD = None
    LIST_FIELDS = list(SETTLE_FIELDS)
    REQUIRED_FIELDS = ["派工单号", "结清方式", "覆盖田块"]
    STATUS_ORDER = [flow.SETTLE_PENDING_WHOLE, flow.SETTLE_PARTIAL, flow.SETTLE_DONE, flow.SETTLE_WITHDRAWN]
    ACTION_RULES = {"整趟交割": flow.SETTLE_DONE, "撤回记录": flow.SETTLE_WITHDRAWN}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id: int, action: str):
        # 撤回结清要同步回执和作业单待办，三个模块放在同一个事务里提交。
        with store.edit(flow.SETTLE_MODULE, flow.RECEIPT_MODULE, "task"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str):
        row = flow.settle_by_id(entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "整趟交割":
            result = self.settle_task(
                int(row["task_id"]), mode="整趟交割", operator=str(row.get("值班员") or ""),
            )
            if not result.get("ok"):
                return None, str(result.get("message"))
            return result.get("entry"), str(result.get("message"))
        row["status"] = target
        row["pending"] = target != flow.SETTLE_DONE
        row["abnormal"] = action in self.NEGATIVE_ACTIONS
        if action == "撤回记录":
            from app.services import service_for
            task_id = int(row["task_id"])
            if row.get("status") == flow.SETTLE_WITHDRAWN:
                flow.sync_receipt_statuses(task_id)
            task = flow.task_by_id(task_id)
            if task is not None:
                service = service_for("tillagereceipt")
                if service is not None:
                    service.task_progress(task)
        return row, f"{self.ENTITY}已{action}"

    def list_entries(self, **kwargs):
        items, total = super().list_entries(**kwargs)
        for item in items:
            self._annotate(item)
        return items, total

    def get_entry(self, entry_id: int):
        row = flow.settle_by_id(entry_id)
        if row is not None:
            self._annotate(row)
        return row

    @staticmethod
    def _annotate(row: dict[str, Any]) -> None:
        task = flow.task_by_id(int(row.get("task_id", 0) or 0))
        if task is not None:
            evidence = flow.task_evidence(task)
            row["作业单状态"] = task.get("status")
            row["未结田块"] = "、".join(evidence["missing_plots"]) or "无"
            row["当日进度"] = task.get("实测进度", "")
        row["status"] = row.get("status") or flow.SETTLE_PENDING_WHOLE

    # ---- 办理 ---------------------------------------------------------

    def settle_task(
        self,
        task_id: int,
        *,
        mode: str = "实测结清",
        plots: list[str] | None = None,
        operator: str = "",
        keep_request: bool = False,
        remark: str = "",
    ) -> dict[str, Any]:
        """用同一份原派工办理结清。

        mode=实测结清：按已核实且证据齐备的地段先行结清，其余欠项留在原派工待办；
        mode=整趟交割：只有全部田块证据齐备才允许，否则说明欠哪一行。
        """
        task = flow.task_by_id(task_id)
        if task is None:
            return {"ok": False, "message": f"作业单 {task_id} 不存在"}
        evidence = flow.task_evidence(task)
        if not evidence["plots"] and not evidence["settled_plots"]:
            return {"ok": False, "message": "该作业单未登记作业田块，无法核对结清范围"}

        with store.edit(flow.SETTLE_MODULE, flow.RECEIPT_MODULE, "task"):
            task = flow.task_by_id(task_id) or task
            evidence = flow.task_evidence(task)
            if mode == "整趟交割":
                return self._settle_whole(task, evidence, operator=operator, remark=remark)
            if mode not in ("实测结清", "部分结清"):
                return {"ok": False, "message": f"不支持的结清方式：{mode}"}
            return self._settle_partial(
                task, evidence, plots=plots, operator=operator,
                keep_request=keep_request, remark=remark,
            )

    def _settle_whole(
        self,
        task: dict[str, Any],
        evidence: dict[str, Any],
        *,
        operator: str,
        remark: str,
    ) -> dict[str, Any]:
        task_id = int(task["id"])
        already = evidence["settled_plots"]
        if evidence["incomplete"]:
            owed = "；".join(
                f"{item['田块']}：{'、'.join(item['缺项'])}" for item in evidence["incomplete"]
            )
            return {
                "ok": False,
                "message": (
                    f"整趟交割还不能办理，欠 {owed}。"
                    "已核实的田块证据保留，补齐后可用同一份派工再办整趟。"
                ),
                "owed": evidence["incomplete"],
                "completable_plots": evidence["completable_plots"],
            }
        if not evidence["completable_plots"] and not already:
            return {"ok": False, "message": "整趟交割缺少可核实的实测回执"}
        if not evidence["completable_plots"]:
            return {"ok": False, "message": f"该派工已整趟结清（{'、'.join(already)}），无需重复办理"}

        pending_request = flow.open_request(task_id)
        if pending_request is not None:
            pending_request["status"] = "已并入整趟"
            pending_request["待办说明"] = "已随整趟交割办结"
            pending_request["结清时点"] = flow.now_text()

        plots = [plot for plot in evidence["plots"] if plot not in already]
        for plot in plots:
            receipt = flow.find_receipt(task_id, plot)
            if receipt is not None:
                receipt["status"] = flow.RECEIPT_SETTLED
                receipt["pending"] = False
                receipt["abnormal"] = False
        row = self._record(
            task, plots, mode="整趟交割", operator=operator, remark=remark,
            owed="", status=flow.SETTLE_DONE, new_only=True,
        )
        row["覆盖田块"] = "、".join(evidence["plots"])
        row["关联回执"] = "、".join(
            str(receipt.get("id"))
            for receipt in store.rows(flow.RECEIPT_MODULE)
            if flow.receipt_task_id(receipt) == task_id
        )
        self._close_task(task, row)
        return {
            "ok": True,
            "message": (
                f"整趟交割已办结，覆盖{'、'.join(evidence['plots'])}"
                + (f"（{'、'.join(already)}此前已结清）" if already else "")
            ),
            "entry": row,
            "task": task,
        }

    def _settle_partial(
        self,
        task: dict[str, Any],
        evidence: dict[str, Any],
        *,
        plots: list[str] | None,
        operator: str,
        keep_request: bool,
        remark: str,
    ) -> dict[str, Any]:
        task_id = int(task["id"])
        wanted = [flow.normalize_plot(plot) for plot in (plots or []) if str(plot).strip()]
        verified = evidence["completable_plots"]
        chosen = [plot for plot in (wanted or verified) if plot in verified]
        rejected = [plot for plot in wanted if plot not in verified]

        if rejected:
            details = []
            for plot in rejected:
                if plot in evidence["settled_plots"]:
                    details.append(f"{plot}已结清")
                elif plot not in evidence["plots"]:
                    details.append(f"{plot}不在本派工范围")
                else:
                    receipt = flow.find_receipt(task_id, plot)
                    details.append(f"{plot}（{'、'.join(flow.missing_items(receipt))}）")
            return {
                "ok": False,
                "message": f"不能结清：{'；'.join(details)}。未齐备的地段不能记为已完成。",
                "rejected": details,
            }
        if not chosen:
            return {
                "ok": False,
                "message": "暂时没有证据齐备的地段可先行结清",
                "incomplete": evidence["incomplete"],
            }

        owed = [
            f"{item['田块']}（{'、'.join(item['缺项'])}）"
            for item in evidence["incomplete"]
        ]
        if not keep_request:
            pending_request = flow.open_request(task_id)
            if pending_request is not None:
                pending_request["status"] = flow.SETTLE_PARTIAL
                pending_request["待办说明"] = f"已并入实际结清：{'、'.join(chosen)}"
                pending_request["结清时点"] = flow.now_text()

        for plot in chosen:
            receipt = flow.find_receipt(task_id, plot)
            if receipt is not None:
                receipt["status"] = flow.RECEIPT_SETTLED
                receipt["pending"] = False
                receipt["abnormal"] = False

        row = self._record(
            task, chosen, mode="实测结清", operator=operator, remark=remark,
            owed="；".join(owed), status=flow.SETTLE_PARTIAL,
        )
        self._close_task(task, row)
        message = f"已按已核实地段结清{'、'.join(chosen)}"
        if owed:
            message += f"；未办地段仍留在原派工待办，待补：{'；'.join(owed)}"
        if keep_request:
            message += "；原整趟申请保留"
        return {
            "ok": True,
            "message": message,
            "entry": row,
            "covered": chosen,
            "owed": evidence["incomplete"],
            "task": task,
        }

    def _record(
        self,
        task: dict[str, Any],
        plots: list[str],
        *,
        mode: str,
        operator: str,
        remark: str,
        owed: str,
        status: str,
        new_only: bool = False,
    ) -> dict[str, Any]:
        # new_only 保留给调用方决定覆盖范围，记录本身始终按传入的 plots 关联回执
        task_id = int(task["id"])
        receipts = [
            str(row.get("id")) for row in store.rows(flow.RECEIPT_MODULE)
            if flow.receipt_task_id(row) == task_id
            and flow.normalize_plot(row.get("田块")) in plots
        ]
        row = {
            "id": flow.next_id(store.rows(flow.SETTLE_MODULE)),
            "status": status,
            "pending": status != flow.SETTLE_DONE,
            "abnormal": bool(owed),
            **{field: "" for field in SETTLE_FIELDS},
        }
        row.update({
            "派工单号": flow.dispatch_no(task),
            "作业单id": str(task_id),
            "task_id": task_id,
            "结清方式": mode,
            "覆盖田块": "、".join(plots),
            "待办说明": f"待补：{owed}" if owed else "无",
            "结清时点": flow.now_text(),
            "值班员": operator.strip() or "值班员",
            "关联回执": "、".join(receipts),
            "欠项说明": owed,
            "备注说明": remark,
        })
        store.rows(flow.SETTLE_MODULE).append(row)
        return row

    @staticmethod
    def _close_task(task: dict[str, Any], row: dict[str, Any]) -> None:
        """回写原派工待办：结清状态、覆盖范围和剩余欠项。"""
        evidence = flow.task_evidence(task)
        settled = evidence["settled_plots"]
        all_done = evidence["all_settled"]
        row["task_status"] = "已结清" if all_done else "部分结清"
        row["经手作业单状态"] = task.get("status")
        progress = []
        for plot in evidence["plots"]:
            receipt = flow.find_receipt(int(task["id"]), plot)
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
        task["实测进度"] = "；".join(progress)
        task["结清情况"] = (
            "已整趟交割" if all_done
            else (f"部分结清：{'、'.join(settled)}" if settled else "待结清")
        )
        task["待办说明"] = (
            "无" if all_done
            else "待补：" + "、".join(
                f"{item['田块']}（{'、'.join(item['缺项'])}）" for item in evidence["incomplete"]
            )
        )
        task["pending"] = not all_done
        task["abnormal"] = bool(evidence["incomplete"])
        task["签收时点"] = max(
            (
                str(row.get("签收时点") or "")
                for row in store.rows(flow.RECEIPT_MODULE)
                if flow.receipt_task_id(row) == int(task["id"])
            ),
            default="",
        )

    # ---- 查询 ---------------------------------------------------------

    def request_whole(self, task_id: int, operator: str = "") -> dict[str, Any]:
        """先受理整趟申请；证据未齐时保留申请，不把已掌握的证据抹掉。"""
        task = flow.task_by_id(task_id)
        if task is None:
            return {"ok": False, "message": f"作业单 {task_id} 不存在"}
        evidence = flow.task_evidence(task)
        if evidence["all_settled"]:
            return {"ok": False, "message": "该派工已整趟结清，无需再申请"}
        if flow.open_request(task_id) is not None:
            return {"ok": False, "message": "已有受理中的整趟结清申请"}
        with store.edit(flow.SETTLE_MODULE):
            owed = "；".join(
                f"{item['田块']}（{'、'.join(item['缺项'])}）" for item in evidence["incomplete"]
            )
            row = self._record(
                task, [], mode="整趟交割", operator=operator,
                remark="申请整趟交割，等待证据齐备", owed=owed,
                status=flow.SETTLE_PENDING_WHOLE,
            )
        return {
            "ok": True,
            "message": (
                f"已受理整趟结清申请；{('仍欠' + owed) if owed else '证据已齐，可办理整趟交割'}"
            ),
            "entry": row,
        }

    def settle_evidence(self, task_id: int) -> dict[str, Any]:
        task = flow.task_by_id(task_id)
        if task is None:
            return {"ok": False, "message": f"作业单 {task_id} 不存在"}
        evidence = flow.task_evidence(task)
        pending = flow.open_request(task_id)
        return {
            "ok": True,
            "task_id": task_id,
            "dispatch_no": flow.dispatch_no(task),
            "plots": evidence["plots"],
            "settled_plots": evidence["settled_plots"],
            "completable_plots": evidence["completable_plots"],
            "incomplete": evidence["incomplete"],
            "rows": [
                {
                    **row,
                    "缺项": flow.missing_items(flow.find_receipt(task_id, row["田块"])),
                    "已结清": row["田块"] in evidence["settled_plots"],
                }
                for row in evidence["rows"]
            ],
            "pending_request": pending,
            "can_settle_whole": not evidence["incomplete"],
            "can_settle_partial": bool(evidence["completable_plots"]),
            "message": (
                "证据齐备，可整趟交割" if not evidence["incomplete"]
                else "可按已核实地段先行结清，其余保留原派工待补"
            ),
        }

    def export_rows(self, *, keyword: str | None = None, status: str | None = None) -> str:
        items, _ = self.list_entries(keyword=keyword, status=status, page=1, size=1_000_000)
        return render_csv(HEADER, items)

    def template(self) -> str:
        return render_csv(HEADER, [])


def render_csv(header: list[str], items: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(header)
    for item in items:
        writer.writerow([item.get(field, "") for field in header])
    return output.getvalue()


TillageSettleService.render_csv = staticmethod(render_csv)
