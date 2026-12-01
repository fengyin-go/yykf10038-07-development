"""风险巡查 API：防火巡查风险判定、凭据开具/办理与气象记录回查。

前缀 /api/risk-patrol。所有判定与状态流转都落在 app/services/risk_patrol.py。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import risk_patrol
from app.store import store

router = APIRouter(prefix="/api/risk-patrol", tags=["防火风险巡查"])


class PolicyPayload(BaseModel):
    wind_threshold: float = Field(default=risk_patrol.DEFAULT_WIND_THRESHOLD, gt=0)
    rain_threshold: float = Field(default=risk_patrol.DEFAULT_RAIN_THRESHOLD, ge=0)
    changed_by: str = "管理局防火办"


class ReceiptPayload(BaseModel):
    record_id: int | None = None
    alert_id: int | None = None
    fire_id: int | None = None
    shift: str = "防火班"


class ReceiptActionPayload(BaseModel):
    receipt_id: int | None = None
    shift: str | None = None


@router.get("")
def risk_overview() -> dict[str, Any]:
    """值班台风险总览：规则阈值、站点气象判定、告警和凭据。"""
    return {
        "ok": True,
        "policy": risk_patrol.policy(),
        "records": risk_patrol.get_records(),
        "alerts": risk_patrol.get_alerts(),
        "receipts": risk_patrol.get_receipts(),
    }


@router.get("/policy")
def get_policy() -> dict[str, Any]:
    return {"ok": True, "policy": risk_patrol.policy()}


@router.post("/policy")
def update_policy(payload: PolicyPayload) -> dict[str, Any]:
    """阈值变更：按新标准重算尚未办理的告警，已接手凭据保留当时读数。"""
    result = risk_patrol.set_policy(payload.wind_threshold, payload.rain_threshold, payload.changed_by)
    return {"ok": True, "message": "风险阈值已更新，未办理告警已按新标准重算", **result}


@router.get("/records")
def list_records() -> dict[str, Any]:
    return {"ok": True, "items": risk_patrol.get_records(), "total": len(risk_patrol.get_records())}


@router.get("/records/{record_id}/trace")
def trace_record(record_id: int) -> dict[str, Any]:
    """回查一条气象记录实际采用的时段、读数与更正时已接手的班组。"""
    result, message = risk_patrol.trace_record(record_id)
    if result is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, **result}


@router.get("/alerts")
def list_alerts() -> dict[str, Any]:
    alerts = risk_patrol.get_alerts()
    return {"ok": True, "items": alerts, "total": len(alerts)}


@router.get("/receipts")
def list_receipts() -> dict[str, Any]:
    receipts = risk_patrol.get_receipts()
    return {"ok": True, "items": receipts, "total": len(receipts)}


@router.post("/receipts")
def create_receipt(payload: ReceiptPayload) -> dict[str, Any]:
    receipt, message = risk_patrol.create_receipt(
        payload.alert_id,
        record_id=payload.record_id,
        fire_id=payload.fire_id,
        shift=payload.shift,
    )
    if receipt is None:
        return {"ok": False, "message": message, "receipt": None}
    return {"ok": True, "message": message, "receipt": receipt}


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: int) -> dict[str, Any]:
    for receipt in risk_patrol.get_receipts():
        if int(receipt.get("id", 0)) == receipt_id:
            return receipt
    raise HTTPException(status_code=404, detail=f"风险巡查凭据 {receipt_id} 不存在")


@router.post("/receipts/{receipt_id}/release")
def release_receipt(receipt_id: int, payload: ReceiptActionPayload | None = None) -> dict[str, Any]:
    """按原凭据解除风险：结果写回气象记录和防火监测记录。"""
    receipt: dict[str, Any] | None = None
    for item in risk_patrol.get_receipts():
        if int(item.get("id", 0)) == receipt_id:
            receipt = item
            break
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"风险巡查凭据 {receipt_id} 不存在")
    fire_id = receipt.get("关联防火记录id")
    if fire_id is None:
        return {"ok": False, "message": "凭据尚未关联防火监测记录，不能解除风险"}
    shift = payload.shift if payload else None
    entry, message = risk_patrol.handle_fire_action(
        int(fire_id), "解除风险", receipt_id=receipt_id, shift=shift,
    )
    return {"ok": entry is not None, "message": message, "entry": entry, "receipt_id": receipt_id}


@router.get("/fire/{fire_id}")
def fire_risk(fire_id: int) -> dict[str, Any]:
    """单条防火记录的凭据办理轨迹。"""
    fire = store.find("fire_prevention", fire_id)
    if fire is None:
        raise HTTPException(status_code=404, detail=f"防火监测记录 {fire_id} 不存在")
    receipts = [
        item for item in risk_patrol.get_receipts()
        if item.get("关联防火记录id") == fire_id
    ]
    return {"ok": True, "fire": fire, "receipts": receipts}
