"""耕耘回执与派工结清的共享领域逻辑。

作业通知（task）仍然只负责派工；承包方交回的现场验收回执单独落在
tillagereceipt，值班员的实际结清记录落在 tillagesettle。三者通过
派工单号与 task_id 关联，所有状态回写都从这里统一计算。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.store import store

RECEIPT_MODULE = "tillagereceipt"
SETTLE_MODULE = "tillagesettle"

RECEIPT_PENDING = "待补测"
RECEIPT_READY = "已实测"
RECEIPT_SETTLED = "已结清"

SETTLE_PENDING_WHOLE = "待整趟"
SETTLE_PARTIAL = "部分结清"
SETTLE_DONE = "已结清"
SETTLE_WITHDRAWN = "已撤回"

MEASURE_FIELDS = ["实测深度厘米", "旋耕次数", "验收结论", "执行车辆", "签收时点", "备注说明"]

_PLOT_RE = re.compile(r"^(\d+)\s*号?\s*(?:田|地块)?$")
_SPLIT_RE = re.compile(r"[、,，;；/|]+|\s+")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def normalize_plot(value: Any) -> str:
    """把 12、12号、12号田 统一成 12号田，便于回执与派工对齐。"""
    text = str(value or "").strip()
    if not text:
        return ""
    match = _PLOT_RE.match(text)
    if match:
        return f"{int(match.group(1))}号田"
    return text


def task_plots(task: dict[str, Any]) -> list[str]:
    raw = str(task.get("作业田块") or task.get("田块编号") or "").strip()
    if not raw:
        return []
    raw = re.sub(r"(?<=田)\s*和\s*(?=\d)", "、", raw)
    plots: list[str] = []
    for part in _SPLIT_RE.split(raw):
        plot = normalize_plot(part)
        if plot and plot not in plots:
            plots.append(plot)
    return plots


def dispatch_no(task: dict[str, Any]) -> str:
    return str(task.get("登记编号") or task.get("派工单号") or task.get("id") or "").strip()


def task_by_id(task_id: int) -> dict[str, Any] | None:
    return next((row for row in store.rows("task") if int(row.get("id", 0) or 0) == task_id), None)


def task_by_no(no: str) -> dict[str, Any] | None:
    wanted = str(no or "").strip()
    if not wanted:
        return None
    for row in store.rows("task"):
        if dispatch_no(row) == wanted or str(row.get("id")) == wanted:
            return row
    return None


def tracked(task: dict[str, Any]) -> bool:
    """只有明确登记了作业田块、或已有回执的派工才走回执结清流程。"""
    if str(task.get("作业田块") or "").strip():
        return True
    task_id = int(task.get("id", 0) or 0)
    return any(receipt_task_id(row) == task_id for row in store.rows(RECEIPT_MODULE))


def receipt_by_id(receipt_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(RECEIPT_MODULE) if int(row.get("id", 0) or 0) == receipt_id),
        None,
    )


def settle_by_id(settle_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(SETTLE_MODULE) if int(row.get("id", 0) or 0) == settle_id),
        None,
    )


def settle_rows(task_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(SETTLE_MODULE)
        if int(row.get("task_id", 0) or 0) == task_id and row.get("status") != SETTLE_WITHDRAWN
    ]


def find_settle(task_id: int) -> dict[str, Any] | None:
    rows = settle_rows(task_id)
    if not rows:
        return None
    done = [row for row in rows if row.get("status") == SETTLE_DONE]
    return (done or rows)[-1]


def settle_covered(task_id: int) -> list[str]:
    """已被值班员办理结清（部分结清或整趟交割，且未撤回）的田块。"""
    covered: list[str] = []
    for row in settle_rows(task_id):
        if row.get("status") not in (SETTLE_PARTIAL, SETTLE_DONE):
            continue
        for plot in str(row.get("覆盖田块") or "").split("、"):
            plot = normalize_plot(plot)
            if plot and plot not in covered:
                covered.append(plot)
    return covered


def sync_receipt_statuses(task_id: int) -> None:
    """按结清记录重算回执状态，撤回结清后对应田块回到已实测/待补测。"""
    covered = settle_covered(task_id)
    for row in store.rows(RECEIPT_MODULE):
        if receipt_task_id(row) != task_id:
            continue
        plot = normalize_plot(row.get("田块"))
        if plot in covered:
            row["status"] = RECEIPT_SETTLED
            row["pending"] = False
            row["abnormal"] = False
        elif row.get("status") == RECEIPT_SETTLED:
            row["status"] = RECEIPT_READY if receipt_complete(row) else RECEIPT_PENDING
            row["pending"] = row["status"] == RECEIPT_PENDING
            row["abnormal"] = row["status"] == RECEIPT_PENDING


def open_request(task_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in settle_rows(task_id) if row.get("status") == SETTLE_PENDING_WHOLE),
        None,
    )


def find_receipt(task_id: int, plot: str) -> dict[str, Any] | None:
    plot = normalize_plot(plot)
    return next(
        (
            row for row in store.rows(RECEIPT_MODULE)
            if receipt_task_id(row) == task_id
            and normalize_plot(row.get("田块")) == plot
        ),
        None,
    )


def receipt_task_id(receipt: dict[str, Any]) -> int:
    return int(receipt.get("task_id") or receipt.get("作业单id") or 0)


def receipt_complete(receipt: dict[str, Any] | None) -> bool:
    if not receipt:
        return False
    return bool(str(receipt.get("实测深度厘米") or "").strip()) and bool(
        str(receipt.get("旋耕次数") or "").strip()
    )


def missing_items(receipt: dict[str, Any] | None) -> list[str]:
    if not receipt:
        return ["缺回执"]
    lacks = []
    if not str(receipt.get("实测深度厘米") or "").strip():
        lacks.append("缺实测深度")
    if not str(receipt.get("旋耕次数") or "").strip():
        lacks.append("缺旋耕次数")
    return lacks


def task_evidence(task: dict[str, Any]) -> dict[str, Any]:
    """汇总一张派工单的田块、回执与结清证据。"""
    task_id = int(task.get("id", 0) or 0)
    plots = task_plots(task)
    receipts = {
        plot: find_receipt(task_id, plot)
        for plot in plots
    }
    settled = {
        plot for plot in plots
        if plot in settle_covered(task_id)
    }
    ready_rows = [
        {
            "田块": plot,
            "回执id": receipts[plot].get("id") if receipts[plot] else None,
            "状态": receipts[plot].get("status") if receipts[plot] else "未导入",
            "实测深度厘米": receipts[plot].get("实测深度厘米", "") if receipts[plot] else "",
            "旋耕次数": receipts[plot].get("旋耕次数", "") if receipts[plot] else "",
            "执行车辆": receipts[plot].get("执行车辆", "") if receipts[plot] else "",
        }
        for plot in plots
    ]
    incomplete = [
        {
            "田块": plot,
            "回执id": receipts[plot].get("id") if receipts[plot] else None,
            "缺项": missing_items(receipts[plot]),
        }
        for plot in plots
        if plot not in settled and not receipt_complete(receipts[plot])
    ]
    completable = [
        plot for plot in plots
        if plot not in settled and receipt_complete(receipts[plot])
    ]
    pending_settle = [
        row for row in store.rows(SETTLE_MODULE)
        if int(row.get("task_id", 0) or 0) == task_id
        and row.get("status") in (SETTLE_PENDING_WHOLE, SETTLE_PARTIAL)
    ]
    return {
        "task_id": task_id,
        "dispatch_no": dispatch_no(task),
        "plots": plots,
        "rows": ready_rows,
        "settled_plots": sorted(settled, key=_plot_order),
        "completable_plots": sorted(completable, key=_plot_order),
        "incomplete": incomplete,
        "missing_plots": [item["田块"] for item in incomplete],
        "pending_settles": pending_settle,
        "all_settled": bool(plots) and len(settled) == len(plots),
    }


def _plot_order(plot: str) -> tuple[int, str]:
    match = re.search(r"\d+", plot)
    return (int(match.group(0)) if match else 0, plot)


def evidence_summary(evidence: dict[str, Any]) -> str:
    settled = "、".join(evidence["settled_plots"]) or "无"
    missing = "、".join(
        f"{item['田块']}（{'/'.join(item['缺项'])}）" for item in evidence["incomplete"]
    ) or "无"
    return f"已核实田块：{settled}；欠证据：{missing}"
