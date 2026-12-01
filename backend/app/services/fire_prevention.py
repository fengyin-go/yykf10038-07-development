"""防火监测领域服务：巡查风险按站点气象记录判定，升级响应和解除风险走风险巡查凭据。

三个动作的入口约束：
* 确认巡查：常规巡查记录，可以不带凭据；
* 升级响应：必须由完整的风险巡查凭据接手，凭据同时保存采用时段与读数；
* 解除风险：按原凭据解除，后来的更正或新一轮实测不会改写原巡查依据。
"""
from __future__ import annotations

from typing import Any

from app.services import risk_patrol
from app.services.base import BaseModuleService
from app.store import store


class FirePreventionService(BaseModuleService):
    MODULE = "fire_prevention"
    ENTITY = "监测记录"
    OPERATION_TERM = "确认巡查"
    LIST_FIELDS = ["监测区域", "监测方式", "火险等级", "巡查周期", "监测人员", "异常处置", "监测状态", "备注说明"]
    REQUIRED_FIELDS = ["监测区域", "监测方式", "火险等级"]
    STATUS_ORDER = ["草稿", "待巡查", "已巡查", "已解除"]
    ACTION_RULES = {"确认巡查": "已巡查", "升级响应": "待巡查", "解除风险": "已解除"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        receipt_id: int | None = None,
        shift: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action in ("升级响应", "解除风险"):
            return risk_patrol.handle_fire_action(
                entry_id, action, receipt_id=receipt_id, shift=shift,
            )
        entry, message = super().run_action(entry_id, action)
        if entry is not None and action == "确认巡查":
            entry["处理结果"] = "已完成巡查"
            entry["巡查完成时间"] = risk_patrol.now()
        return entry, message

    def risk_snapshot(self) -> dict[str, Any]:
        return {
            "policy": risk_patrol.policy(),
            "receipts": risk_patrol.get_receipts(),
        }
