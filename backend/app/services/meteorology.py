"""气象记录领域服务：登记站点气象来报，并把风险判定交给风险巡查凭据服务。

三种来报（原时段补传、原时段读数更正、后来一轮实测）都从登记入口写入，
但只有同一巡查区域的站点记录才参与防火巡查风险判定。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import risk_patrol
from app.store import store


class MeteorologyService(BaseModuleService):
    MODULE = "meteorology"
    ENTITY = "气象数据"
    OPERATION_TERM = "确认数据"
    LIST_FIELDS = ["记录站点", "气温", "降水量", "风速", "记录日期", "记录人员", "数据状态", "备注说明"]
    REQUIRED_FIELDS = ["记录站点", "气温", "降水量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已存档"]
    ACTION_RULES = {"确认数据": "已确认", "修正异常": "草稿", "存档入库": "已存档"}
    NEGATIVE_ACTIONS = []
    # 由登记入口接收、但不进入列表展示的字段。
    EXTRA_FIELDS = [
        "巡查区域", "记录时段", "来源类型", "实测风速", "近一小时降水量",
        "更正原记录id", "班组", "登记时间",
    ]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        entry, _ = super().create_entry(values)
        for field in self.EXTRA_FIELDS:
            if values.get(field) not in (None, ""):
                entry[field] = values.get(field)
        # 未登记实测风速时，尝试从「风速」文本里解析每秒速率；
        # 只有风力级别的记录在判定时会被标为待核。
        if entry.get("实测风速") in (None, ""):
            speed = risk_patrol.measured_wind_speed(entry)
            if speed is not None:
                entry["实测风速"] = speed
        if entry.get("近一小时降水量") in (None, ""):
            rain = risk_patrol.rain_1h(entry)
            if rain is not None:
                entry["近一小时降水量"] = rain
        entry["登记时间"] = risk_patrol.now()
        # 站点上报时可能已带确认标记（例如已核对过的自动站数据），
        # 只有确认后记录才进入风险判定。
        if str(values.get("数据状态") or "") in ("已确认", "已入库", "已存档") \
                or str(values.get("status") or "") in ("已确认", "已存档"):
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["数据状态"] = str(values.get("数据状态") or "已确认")
        risk_patrol.refresh_all()
        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        shift: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "确认数据" and not risk_patrol.is_confirmed(entry):
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["数据状态"] = "已确认"
            risk_patrol.refresh_all()
            return entry, "气象数据已确认，风险判定已更新"
        return super().run_action(entry_id, action)

    def risk_snapshot(self) -> dict[str, Any]:
        """值班台用的风险总览：告警、凭据和规则阈值。"""
        return {
            "policy": risk_patrol.policy(),
            "records": risk_patrol.get_records(),
            "alerts": risk_patrol.get_alerts(),
            "receipts": risk_patrol.get_receipts(),
        }
