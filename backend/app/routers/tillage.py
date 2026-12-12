"""耕耘回执导入导出与派工结清接口。

不依赖 python-multipart：回执文件按原始字节接收，兼容 text/csv、text/plain
和 multipart/form-data 里的单个文件字段，服务端统一按 CSV 解析。
"""
from __future__ import annotations

import io
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionResult
from app.services import service_for
from app.services import tillage_flow as flow

router = APIRouter(prefix="/api", tags=["耕耘回执"])


def _service(key: str):
    service = service_for(key)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{key}")
    return service


def _decode(raw: bytes, content_type: str) -> tuple[str, str]:
    """从原始请求体里取出回执文本和文件名。"""
    content_type = (content_type or "").lower()
    if "multipart/form-data" in content_type:
        boundary = ""
        for part in content_type.split(";"):
            part = part.strip()
            if part.startswith("boundary="):
                boundary = part.split("=", 1)[1].strip('"')
        if boundary:
            marker = ("--" + boundary).encode()
            for chunk in raw.split(marker):
                if b"filename=" not in chunk:
                    continue
                head, _, body = chunk.partition(b"\r\n\r\n")
                filename = ""
                for line in head.decode("utf-8", "replace").splitlines():
                    if "filename=" in line:
                        filename = line.split("filename=", 1)[1].strip().strip('"')
                        break
                return body.rstrip(b"\r\n-").decode("utf-8-sig"), filename
        raise HTTPException(status_code=400, detail="回执文件表单缺少 boundary")
    if "application/json" in content_type:
        try:
            payload = json.loads(raw.decode("utf-8-sig") or "{}")
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="回执 JSON 无法解析")
        return str(payload.get("content") or ""), str(payload.get("filename") or "")
    return raw.decode("utf-8-sig", "replace"), ""


def _csv_response(text: str, filename: str) -> StreamingResponse:
    return StreamingResponse(
        iter([text]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/tillagereceipt/template")
def receipt_template() -> StreamingResponse:
    """下载回执导入模板（表头可由作业通知导出时预填）。"""
    service = _service("tillagereceipt")
    return _csv_response(service.template(), "tillagereceipt-template.csv")


@router.get("/tillagereceipt/export")
def receipt_export(
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = _service("tillagereceipt")
    items, _ = service.list_entries(keyword=keyword, status=status, page=1, size=1_000_000)
    from app.services.tillagesettle import render_csv
    header = ["id", *service.LIST_FIELDS, "status", "派工单号", "task_id", "回执来源", "来源指纹"]
    return _csv_response(render_csv(header, items), "tillagereceipt.csv")


@router.post("/tillagereceipt/import", response_model=ActionResult)
async def receipt_import(
    request: Request,
    task_id: int | None = Query(default=None),
) -> ActionResult:
    """导入承包方交回的实测回执；同一派工同一田块只记一次实测。"""
    raw = await request.body()
    content, filename = _decode(raw, request.headers.get("content-type", ""))
    if not content.strip():
        return ActionResult(ok=False, message="回执文件为空，未导入任何实测")
    service = _service("tillagereceipt")
    result = service.import_text(content, filename=filename, task_id=task_id)
    return ActionResult(ok=bool(result["ok"]), message=str(result["message"]), entry=result)


@router.get("/tillagereceipt/by-task/{task_id}")
def receipts_by_task(task_id: int) -> dict[str, Any]:
    service = _service("tillagereceipt")
    if flow.task_by_id(task_id) is None:
        raise HTTPException(status_code=404, detail=f"作业单 {task_id} 不存在")
    evidence = service.evidence(task_id)
    assert evidence is not None
    return evidence


@router.get("/tillagesettle/template")
def settle_template() -> StreamingResponse:
    service = _service("tillagesettle")
    return _csv_response(service.template(), "tillagesettle-template.csv")


@router.get("/tillagesettle/export")
def settle_export(
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = _service("tillagesettle")
    return _csv_response(service.export_rows(keyword=keyword, status=status), "tillagesettle.csv")


@router.get("/tillagesettle/evidence/{task_id}")
def settle_evidence(task_id: int) -> dict[str, Any]:
    """工作台按原派工查看可结清范围、已签收时点和欠项。"""
    service = _service("tillagesettle")
    result = service.settle_evidence(task_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=str(result.get("message")))
    return result


@router.post("/tillagesettle/settle/{task_id}", response_model=ActionResult)
def settle_task(task_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """用同一份原派工办理结清：实测结清可只覆盖已核实地段，整趟交割需证据齐备。"""
    payload = payload or {}
    service = _service("tillagesettle")
    result = service.settle_task(
        task_id,
        mode=str(payload.get("mode") or "实测结清"),
        plots=list(payload.get("plots") or []) or None,
        operator=str(payload.get("operator") or ""),
        keep_request=bool(payload.get("keep_request")),
        remark=str(payload.get("remark") or ""),
    )
    return ActionResult(
        ok=bool(result.get("ok")), message=str(result.get("message")),
        entry=result.get("entry") or result,
    )


@router.post("/tillagesettle/request/{task_id}", response_model=ActionResult)
def request_whole(task_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """受理整趟交割申请；证据不齐时保留申请，不抹掉已掌握的回执。"""
    payload = payload or {}
    service = _service("tillagesettle")
    result = service.request_whole(task_id, operator=str(payload.get("operator") or ""))
    return ActionResult(
        ok=bool(result.get("ok")), message=str(result.get("message")),
        entry=result.get("entry") or result,
    )


@router.get("/task/receipt-sheet/{task_id}")
def task_receipt_sheet(task_id: int) -> StreamingResponse:
    """从作业通知导出带派工单号的回执表，承包方按行补实测。"""
    task = flow.task_by_id(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"作业单 {task_id} 不存在")
    plots = flow.task_plots(task) or [str(task.get("田块编号") or "")]
    lines = ["派工单号,田块,实测深度厘米,旋耕次数,执行车辆,验收结论,签收时点,备注说明"]
    lines += [f"{flow.dispatch_no(task)},{plot},,,,,," for plot in plots]
    return _csv_response("﻿" + "\n".join(lines) + "\n", f"task-{task_id}-receipt.csv")


@router.get("/task/evidence/{task_id}")
def task_evidence(task_id: int) -> dict[str, Any]:
    """作业通知 → 耕耘回执：可办范围、已签收时点与欠项。"""
    task = flow.task_by_id(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"作业单 {task_id} 不存在")
    service = _service("tillagereceipt")
    evidence = service.evidence(task_id)
    assert evidence is not None
    settle = _service("tillagesettle")
    return {**evidence, "settle": settle.settle_evidence(task_id)}
