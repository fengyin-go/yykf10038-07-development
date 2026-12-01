"""防火巡查风险判定与风险巡查凭据。

职责：
* 把「站点气象记录」按巡查区域、记录时段和来报类型整理成风险判定；
* 只有同一巡查区域的已确认站点记录才参与判定，未确认、缺读数（实测风速/降水量）、
  缺时段或只有风力级别的记录一律标为「待核」；
* 区分三种气象来报：原时段补传、原时段读数更正、后来一轮实测；
* 生成不可回写的「风险巡查凭据」，凭据保存办理当时采用的时段、读数、阈值和班组；
* 防火的「升级响应」「解除风险」只能使用完整凭据，办理结果回写气象记录和防火记录；
* 阈值变更只重算尚未办理的告警，已接手/已解除的凭据保持原读数。

内部表以下划线开头，不计入业务模块数量，也不出现在运营概览里。
"""
from __future__ import annotations

import re
from copy import deepcopy
from datetime import datetime
from typing import Any

from app.seed import SEED_ROWS
from app.store import store

REPORT_BACKFILL = "原时段补传"
REPORT_CORRECTION = "原时段读数更正"
REPORT_LATER = "后来一轮实测"
REPORT_TYPES = (REPORT_BACKFILL, REPORT_CORRECTION, REPORT_LATER)

VERDICT_PENDING = "待核"
VERDICT_ESCALATE = "升级依据"
VERDICT_BELOW = "未达阈值"
VERDICT_CORRECTED = "已被更正"

POLICY_TABLE = "_risk_rule_policy"
RECEIPT_TABLE = "_risk_patrol_receipts"
ALERT_TABLE = "_risk_patrol_alerts"

DEFAULT_WIND_THRESHOLD = 12.0
DEFAULT_RAIN_THRESHOLD = 2.0

RECEIPT_ACTIVE = ("待接手", "已接手")
RECEIPT_HANDLED = ("已接手", "已解除")
_RESULT_TEXT = {"待接手": "待接手", "已接手": "已接手巡查", "已解除": "已解除风险"}

_WIND_KEYS = (
    "实测风速", "实测风速(m/s)", "实测风速（m/s）", "风速实测",
    "实测速率", "实测风速值", "wind_speed", "measured_wind_speed",
)
_RAIN_KEYS = (
    "降水量", "近一小时降水量", "一小时降水量", "小时降水量",
    "降水", "rain_1h", "precipitation", "rainfall",
)
_PERIOD_KEYS = ("记录时段", "时段", "观测时段", "监测时段", "period", "time_window")
_STATION_KEYS = ("记录站点", "站点", "station")
_AREA_KEYS = ("巡查区域", "站点区域", "监测区域", "区域", "area")
_SHIFT_KEYS = ("班组", "巡查班组", "接手班组", "值班班组", "上报班组", "shift", "team")
_SOURCE_KEYS = ("来源类型", "报数类型", "气象来报", "report_type", "source_type")
_CORRECTION_TARGET_KEYS = (
    "更正原记录id", "更正原记录", "原记录id", "更正记录id",
    "correction_of", "corrects_id", "corrects_record_id",
)
_FIRE_LINK_KEYS = ("关联防火记录", "关联防火记录id", "linked_fire_id", "fire_id")


def _first(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


_SPEED_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:m/s|米/秒|米每秒|公尺/秒|mps)",
    re.IGNORECASE,
)


def measured_wind_speed(record: dict[str, Any]) -> float | None:
    """取实测风速（m/s）。只有「西北风3级」这类风力级别时返回 None。"""
    raw = _first(record, _WIND_KEYS)
    if raw is not None:
        return _to_float(raw)
    text = str(_first(record, ("风速", "wind_force", "wind")) or "")
    match = _SPEED_PATTERN.search(text)
    return float(match.group(1)) if match else None


def rain_1h(record: dict[str, Any]) -> float | None:
    raw = _first(record, _RAIN_KEYS)
    return _to_float(raw) if raw is not None else None


def record_period(record: dict[str, Any]) -> str | None:
    value = _first(record, _PERIOD_KEYS)
    return str(value).strip() if value else None


def record_area(record: dict[str, Any]) -> str | None:
    value = _first(record, _AREA_KEYS)
    if value:
        return str(value).strip()
    # 站点名可以推出巡查区域：北坡站→北坡、云顶山北坡气象站→云顶山北坡。
    station = record_station(record)
    if station:
        return re.sub(r"(气象站|自动站|监测点|观测点|临时站|站)$", "", normalize_area(station)) or None
    return None


def record_station(record: dict[str, Any]) -> str:
    return str(_first(record, _STATION_KEYS) or "")


def record_shift(record: dict[str, Any]) -> str | None:
    value = _first(record, _SHIFT_KEYS)
    return str(value).strip() if value else None


def normalize_area(value: str) -> str:
    """把「云顶山北坡（对应路线A段）」归一成「云顶山北坡」。"""
    text = re.sub(r"（[^）]*）|\([^)]*\)", "", str(value or ""))
    return re.sub(r"\s+", "", text).strip()


def same_area(left: str, right: str) -> bool:
    a, b = normalize_area(left), normalize_area(right)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def report_type(record: dict[str, Any]) -> str | None:
    raw = _first(record, _SOURCE_KEYS)
    if raw is None:
        return None
    text = str(raw).strip()
    aliases = {
        "补传": REPORT_BACKFILL, "原时段补报": REPORT_BACKFILL,
        "更正": REPORT_CORRECTION, "读数更正": REPORT_CORRECTION,
        "实测": REPORT_LATER, "新一轮实测": REPORT_LATER,
    }
    if text in REPORT_TYPES:
        return text
    return aliases.get(text, text)


def correction_target(record: dict[str, Any]) -> int | None:
    raw = _first(record, _CORRECTION_TARGET_KEYS)
    value = _to_float(raw)
    return int(value) if value is not None else None


def is_confirmed(record: dict[str, Any]) -> bool:
    status = str(record.get("status") or "")
    data_status = str(record.get("数据状态") or "")
    return status in ("已确认", "已存档") or data_status in ("已确认", "已入库", "已存档")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def now() -> str:
    return _now()


# ---------------------------------------------------------------- 规则与阈值


def _policy_row() -> dict[str, Any]:
    rows = store.rows(POLICY_TABLE)
    if not rows:
        rows.append({
            "id": 1,
            "风速阈值": DEFAULT_WIND_THRESHOLD,
            "降水阈值": DEFAULT_RAIN_THRESHOLD,
            "变更人员": "系统默认",
            "变更时间": _now(),
            "状态": "生效",
        })
    return rows[0]


def policy() -> dict[str, Any]:
    row = _policy_row()
    wind = float(row.get("风速阈值", DEFAULT_WIND_THRESHOLD))
    rain = float(row.get("降水阈值", DEFAULT_RAIN_THRESHOLD))
    return {
        "风速阈值": wind,
        "降水阈值": rain,
        "变更人员": row.get("变更人员"),
        "变更时间": row.get("变更时间"),
        "规则": f"实测风速达到每秒{wind:g}米且近一小时降水不足{rain:g}毫米时升级巡查",
    }


def set_policy(wind_threshold: float, rain_threshold: float, changed_by: str = "管理局防火办") -> dict[str, Any]:
    """修改阈值并只重算尚未办理的告警；已办理凭据保留原快照。"""
    row = _policy_row()
    row["风速阈值"] = float(wind_threshold)
    row["降水阈值"] = float(rain_threshold)
    row["变更人员"] = changed_by
    row["变更时间"] = _now()
    refresh_all()
    unhandled = [alert for alert in _alerts() if alert.get("办理状态") == "未办理"]
    handled = [
        alert for alert in _alerts()
        if alert.get("办理状态") not in ("未办理", None)
    ]
    return {
        "policy": policy(),
        "recomputed_alerts": len(unhandled),
        "handled_alerts_untouched": [alert.get("记录id") for alert in handled],
    }


# ---------------------------------------------------------------- 判定


def _issues(record: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not is_confirmed(record):
        issues.append("气象记录未确认")
    if not record_area(record):
        issues.append("缺少巡查区域，无法与站点匹配")
    if not record_period(record):
        issues.append("缺少记录时段")
    if report_type(record) not in REPORT_TYPES:
        issues.append("缺少或无法识别气象来报类型（原时段补传/原时段读数更正/后来一轮实测）")
    wind = measured_wind_speed(record)
    if wind is None:
        raw = str(_first(record, ("风速", "wind_force", "wind")) or "")
        if raw:
            issues.append(f"只有风力级别「{raw}」，没有实测速率")
        else:
            issues.append("缺少实测风速")
    if rain_1h(record) is None:
        issues.append("缺少近一小时降水量")
    return issues


def _describe(record: dict[str, Any], verdict: str, wind: float | None, rain: float | None, limits: dict[str, Any]) -> str:
    if verdict == VERDICT_PENDING:
        return "；".join(_issues(record))
    if verdict == VERDICT_CORRECTED:
        return "原读数已被同一时段的更正来报替代"
    if verdict == VERDICT_ESCALATE:
        return (
            f"实测风速 {wind:g}m/s ≥ {float(limits['风速阈值']):g}m/s，"
            f"近一小时降水 {rain:g}mm < {float(limits['降水阈值']):g}mm"
        )
    return (
        f"未达升级阈值：实测风速 {wind:g}m/s（阈值 {float(limits['风速阈值']):g}），"
        f"近一小时降水 {rain:g}mm（阈值 {float(limits['降水阈值']):g}）"
    )


def _effective_map(rows: list[dict[str, Any]]) -> dict[int, tuple[bool, int | None]]:
    """计算每条记录在所属时段内是否为有效来报。

    同一 (巡查区域, 记录时段) 内，更正链最末端的记录为有效，被更正的记录标为无效。
    补传与后来的新一轮实测使用不同时段，互不覆盖。
    """
    by_id = {int(row.get("id", 0)): row for row in rows}
    children: dict[int, list[int]] = {}
    for row in rows:
        rid = int(row.get("id", 0))
        target = correction_target(row)
        parent = by_id.get(target) if target else None
        if parent is None:
            continue
        if record_period(row) != record_period(parent):
            continue
        if not same_area(str(record_area(row) or ""), str(record_area(parent) or "")):
            continue
        children.setdefault(target, []).append(rid)

    def tip(rid: int) -> int:
        kids = sorted(children.get(rid, []))
        return tip(kids[-1]) if kids else rid

    result: dict[int, tuple[bool, int | None]] = {}
    for rid in by_id:
        if rid in children:
            # 有后续更正：本记录失效，由更正链末端记录生效。
            result[rid] = (False, tip(rid))
        else:
            result[rid] = (True, None)
    return result


def _alert_for(record: dict[str, Any], limits: dict[str, Any], effective: bool, effective_id: int | None) -> dict[str, Any]:
    rid = int(record.get("id", 0))
    wind = measured_wind_speed(record)
    rain = rain_1h(record)
    issues = _issues(record)
    if not effective:
        verdict = VERDICT_CORRECTED
    elif issues:
        verdict = VERDICT_PENDING
    elif wind is not None and rain is not None and wind >= float(limits["风速阈值"]) and rain < float(limits["降水阈值"]):
        verdict = VERDICT_ESCALATE
    elif wind is None or rain is None:
        verdict = VERDICT_PENDING
    else:
        verdict = VERDICT_BELOW
    return {
        "记录id": rid,
        "区域": record_area(record),
        "站点": record_station(record),
        "记录时段": record_period(record),
        "来源类型": report_type(record),
        "实测风速": wind,
        "降水量": rain,
        "判定": verdict,
        "判定说明": _describe(record, verdict, wind, rain, limits),
        "缺失项": issues,
        "完整": (not issues) and effective,
        "风速阈值": float(limits["风速阈值"]),
        "降水阈值": float(limits["降水阈值"]),
        "判定阈值": {"风速阈值": float(limits["风速阈值"]), "降水阈值": float(limits["降水阈值"])},
        "有效": effective,
        "更正为记录id": effective_id,
        "班组": record_shift(record),
    }


# ---------------------------------------------------------------- 存储与刷新


def _receipts() -> list[dict[str, Any]]:
    return store.rows(RECEIPT_TABLE)


def _alerts() -> list[dict[str, Any]]:
    return store.rows(ALERT_TABLE)


def _receipt_by_id(receipt_id: int | None) -> dict[str, Any] | None:
    if receipt_id is None:
        return None
    for receipt in _receipts():
        if int(receipt.get("id", 0)) == int(receipt_id):
            return receipt
    return None


def _latest_receipt(record_id: int) -> dict[str, Any] | None:
    candidates = [item for item in _receipts() if item.get("记录id") == record_id]
    return sorted(candidates, key=lambda item: int(item.get("id", 0)))[-1] if candidates else None


def _receipt_for_fire(fire_id: int, states: tuple[str, ...]) -> dict[str, Any] | None:
    candidates = [
        receipt for receipt in _receipts()
        if receipt.get("关联防火记录id") == fire_id and receipt.get("状态") in states
    ]
    return sorted(candidates, key=lambda item: int(item.get("id", 0)))[-1] if candidates else None


def _fire_for_area(area: str) -> dict[str, Any] | None:
    """同一巡查区域里尚未归档的防火记录；已解除的记录可因新一轮实测重新升级。"""
    candidates = [
        fire for fire in store.rows("fire_prevention")
        if fire.get("status") in ("草稿", "待巡查", "已巡查", "已解除")
        and same_area(normalize_area(str(fire.get("监测区域") or "")), area)
    ]
    return sorted(candidates, key=lambda item: int(item.get("id", 0)))[-1] if candidates else None


def _latest_alert(area: str | None, *, include_pending: bool = False) -> dict[str, Any] | None:
    if not area:
        return None

    def pick(verdict: str) -> dict[str, Any] | None:
        candidates = [
            alert for alert in _alerts()
            if alert.get("办理状态") == "未办理"
            and alert.get("有效")
            and alert.get("判定") == verdict
            and same_area(str(alert.get("区域") or ""), area)
            and _latest_receipt(int(alert.get("记录id", 0))) is None
        ]
        if not candidates:
            return None
        # 先发生的事情先办理：按记录时段升序，同时段再按登记 id。
        return sorted(
            candidates,
            key=lambda item: (
                str((store.find("meteorology", int(item.get("记录id", 0))) or {}).get("记录时段") or ""),
                int(item.get("id", 0)),
            ),
        )[0]

    found = pick(VERDICT_ESCALATE)
    if found is None and include_pending:
        found = pick(VERDICT_PENDING)
    return found


def refresh_all() -> None:
    """按当前气象记录重建告警表；凭据表是快照，不因更正或阈值变更而改写。"""
    limits = policy()
    rows = [row for row in store.rows("meteorology") if row.get("id")]
    effective_map = _effective_map(rows)
    existing = {int(alert.get("记录id", 0)): alert for alert in _alerts()}
    next_id = max((int(alert.get("id", 0)) for alert in _alerts()), default=0) + 1

    for record in rows:
        rid = int(record.get("id", 0))
        effective, effective_id = effective_map.get(rid, (True, None))
        alert = existing.get(rid)
        if alert is None:
            alert = {
                "id": next_id,
                "记录id": rid,
                "登记时间": str(record.get("登记时间") or _now()),
                "办理状态": "未办理",
                "凭据编号": None,
                "办理班组": None,
            }
            next_id += 1
            _alerts().append(alert)
        handled = alert.get("办理状态") not in ("未办理", None)
        if not handled or not alert.get("判定"):
            alert.update(_alert_for(record, limits, effective, effective_id))
        # 已办理告警保留办理时的判定、读数与阈值快照，只更新轨迹字段。
        else:
            alert["有效"] = effective
            alert["更正为记录id"] = effective_id
            if not effective:
                alert["判定"] = VERDICT_CORRECTED
                alert["判定说明"] = "原读数已被同一时段的更正来报替代"

        receipt = _latest_receipt(rid)
        if receipt is not None:
            alert["办理状态"] = receipt.get("状态")
            alert["凭据编号"] = receipt.get("凭据编号")
            alert["办理班组"] = receipt.get("办理班组")
        _sync_record_fields(record, alert, receipt)

    _annotate_correction_shifts()


def _sync_record_fields(record: dict[str, Any], alert: dict[str, Any], receipt: dict[str, Any] | None) -> None:
    record["风险判定"] = alert.get("判定")
    record["风险判定说明"] = alert.get("判定说明")
    record["判定风速阈值"] = alert.get("风速阈值")
    record["判定降水阈值"] = alert.get("降水阈值")
    if receipt is None:
        receipt = _latest_receipt(int(record.get("id", 0)))
    if receipt is not None:
        record["凭据编号"] = receipt.get("凭据编号")
        record["接手班组"] = receipt.get("办理班组")
        record["处理结果"] = _RESULT_TEXT.get(
            str(receipt.get("状态") or ""), str(receipt.get("状态") or "")
        )
        record["采用时段"] = receipt.get("记录时段")
        record["采用风速"] = receipt.get("采用风速")
        record["采用降水量"] = receipt.get("采用降水量")
    else:
        for field in ("凭据编号", "接手班组", "处理结果", "采用时段", "采用风速", "采用降水量"):
            record.setdefault(field, "")


def _annotate_correction_shifts() -> None:
    """更正发生时已经接手的班组记在原记录上，值班员可核对。"""
    for record in store.rows("meteorology"):
        target = correction_target(record)
        if not target:
            continue
        target_record = store.find("meteorology", target)
        if target_record is None:
            continue
        correction_time = str(record.get("登记时间") or "")
        shifts = [
            item for item in _receipts()
            if item.get("记录id") == target
            and item.get("状态") in RECEIPT_HANDLED
            and str(item.get("创建时间") or "") <= correction_time
        ]
        if shifts:
            target_record["更正时接手班组"] = "、".join(
                str(item.get("办理班组") or "未登记班组") for item in shifts
            )
            target_record["更正时凭据编号"] = "、".join(str(item.get("凭据编号")) for item in shifts)
        else:
            target_record["更正时接手班组"] = "无班组接手"
            target_record["更正时凭据编号"] = ""
        target_record["更正来源记录id"] = int(record.get("id", 0))


# ---------------------------------------------------------------- 查询


def get_records() -> list[dict[str, Any]]:
    refresh_all()
    result: list[dict[str, Any]] = []
    alerts = {int(item.get("记录id", 0)): item for item in _alerts()}
    for record in store.rows("meteorology"):
        rid = int(record.get("id", 0))
        alert = alerts.get(rid, {})
        result.append({
            "id": rid,
            "记录站点": record_station(record),
            "巡查区域": record_area(record),
            "记录时段": record_period(record),
            "来源类型": report_type(record),
            "实测风速": measured_wind_speed(record),
            "降水量": rain_1h(record),
            "已确认": is_confirmed(record),
            "判定": alert.get("判定"),
            "判定说明": alert.get("判定说明"),
            "缺失项": alert.get("缺失项", []),
            "有效": alert.get("有效"),
            "更正原记录id": correction_target(record),
            "更正为记录id": alert.get("更正为记录id"),
            "办理状态": alert.get("办理状态"),
            "凭据编号": alert.get("凭据编号"),
            "接手班组": alert.get("办理班组"),
            "更正时接手班组": record.get("更正时接手班组"),
            "记录状态": record.get("status"),
        })
    return result


def get_alerts() -> list[dict[str, Any]]:
    refresh_all()
    return [dict(alert) for alert in _alerts()]


def get_receipts() -> list[dict[str, Any]]:
    refresh_all()
    return [dict(receipt) for receipt in _receipts()]


def trace_record(record_id: int) -> tuple[dict[str, Any] | None, str]:
    """回查一条气象记录：时段、来报类型、实际采用的时段以及更正时的接手班组。"""
    refresh_all()
    record = store.find("meteorology", record_id)
    if record is None:
        return None, f"气象记录 {record_id} 不存在"
    alert = next((item for item in _alerts() if item.get("记录id") == record_id), None)
    receipts = [item for item in _receipts() if item.get("记录id") == record_id]
    corrections = [
        item for item in store.rows("meteorology")
        if correction_target(item) == record_id
    ]
    return {
        "record": dict(record),
        "alert": dict(alert) if alert else None,
        "receipts": [dict(item) for item in receipts],
        "corrections": [dict(item) for item in corrections],
        "更正时接手班组": record.get("更正时接手班组"),
        "采用的时段": record.get("采用时段") or (alert or {}).get("记录时段"),
        "采用的读数": {
            "风速": record.get("采用风速"),
            "降水量": record.get("采用降水量"),
        },
    }, f"气象记录 {record_id} 风险巡查凭据回查完成"


# ---------------------------------------------------------------- 凭据办理


def create_receipt(
    alert_id: int | None = None,
    *,
    record_id: int | None = None,
    fire_id: int | None = None,
    shift: str = "防火班",
) -> tuple[dict[str, Any] | None, str]:
    """从一条有效气象告警开具风险巡查凭据；凭据保存开具时的读数与阈值快照。"""
    refresh_all()
    target_id = int(alert_id) if alert_id is not None else record_id
    alert = None
    if alert_id is not None:
        alert = next((item for item in _alerts() if int(item.get("id", 0)) == int(alert_id)), None)
    elif record_id is not None:
        alert = next((item for item in _alerts() if int(item.get("记录id", 0)) == int(record_id)), None)
    if alert is None:
        return None, f"气象告警 {target_id} 不存在"
    if not alert.get("有效"):
        return None, "该气象来报已被同一时段的更正替代，不能开具新凭据"
    if not alert.get("完整"):
        return None, (
            "该气象来报判定为待核，不能开具风险巡查凭据："
            + "；".join(alert.get("缺失项") or ["缺少必要读数"])
        )
    if _latest_receipt(int(alert.get("记录id", 0))) is not None:
        return None, f"该气象来报已生成凭据 {alert.get('凭据编号')}，不能重复开具"

    fire = store.find("fire_prevention", int(fire_id)) if fire_id is not None else None
    if fire_id is not None and fire is None:
        return None, f"防火监测记录 {fire_id} 不存在"
    if fire is None and alert.get("有效") and alert.get("判定") == VERDICT_ESCALATE:
        # 未指定防火记录时，按同一巡查区域找到待巡查的防火班记录绑定。
        fire = _fire_for_area(str(alert.get("区域") or "")) if alert.get("区域") else None
    if fire is not None and not same_area(str(alert.get("区域") or ""), str(fire.get("监测区域") or "")):
        return None, (
            f"巡查区域不匹配：气象记录区域「{alert.get('区域')}」与防火监测区域"
            f"「{fire.get('监测区域')}」不在同一巡查区域"
        )
    if fire is not None:
        duplicate = [
            item for item in _receipts()
            if item.get("关联防火记录id") == int(fire.get("id", 0))
            and item.get("状态") in RECEIPT_ACTIVE
            and item.get("记录时段") == alert.get("记录时段")
        ]
        if duplicate:
            return None, f"防火监测记录 {fire.get('id')} 的同一时段已有未解除的巡查凭据"

    receipt_id = max((int(item.get("id", 0)) for item in _receipts()), default=0) + 1
    complete = bool(alert.get("完整"))
    receipt = {
        "id": receipt_id,
        "凭据编号": f"RP-2026-{receipt_id:03d}",
        "区域": alert.get("区域"),
        "记录时段": alert.get("记录时段"),
        "站点": alert.get("站点"),
        "记录id": alert.get("记录id"),
        "来源类型": alert.get("来源类型"),
        "采用风速": alert.get("实测风速"),
        "采用降水量": alert.get("降水量"),
        "风速阈值": alert.get("风速阈值"),
        "降水阈值": alert.get("降水阈值"),
        "判定": alert.get("判定"),
        "判定说明": alert.get("判定说明"),
        "完整": complete,
        "缺失项": list(alert.get("缺失项") or []),
        "办理班组": shift,
        "关联防火记录id": int(fire.get("id", 0)) if fire is not None else None,
        "状态": "待接手",
        "创建时间": _now(),
        "接手时间": None,
        "解除时间": None,
        "解除班组": None,
    }
    _receipts().append(receipt)
    refresh_all()
    message = (
        f"已开具风险巡查凭据 {receipt['凭据编号']}：采用 {receipt['记录时段']} "
        f"风速 {receipt['采用风速']:g}m/s，降水 {receipt['采用降水量']:g}mm"
    )
    return receipt, message


def _write_result(receipt: dict[str, Any], result: str) -> None:
    record = store.find("meteorology", int(receipt.get("记录id") or 0))
    if record is None:
        return
    record["凭据编号"] = receipt.get("凭据编号")
    record["接手班组"] = receipt.get("办理班组")
    record["处理结果"] = result
    record["最近办理时间"] = _now()
    if result == "已解除风险":
        record["解除班组"] = receipt.get("解除班组")
        record["解除时间"] = receipt.get("解除时间")


def _activate_receipt(receipt: dict[str, Any], fire: dict[str, Any]) -> None:
    receipt["状态"] = "已接手"
    receipt["关联防火记录id"] = int(fire.get("id", 0))
    receipt["接手时间"] = _now()
    fire["风险判定"] = receipt.get("判定")
    fire["风险凭据编号"] = receipt.get("凭据编号")
    fire["风险凭据id"] = receipt.get("id")
    fire["巡查时段"] = receipt.get("记录时段")
    fire["采用时段"] = receipt.get("记录时段")
    fire["采用风速"] = receipt.get("采用风速")
    fire["采用降水量"] = receipt.get("采用降水量")
    fire["接手班组"] = receipt.get("办理班组")
    fire["处理结果"] = "已接手巡查"
    _write_result(receipt, "已接手巡查")


def handle_fire_action(
    fire_id: int,
    action: str,
    *,
    receipt_id: int | None = None,
    shift: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """防火班的升级响应/解除风险入口；两者都只接受完整的风险巡查凭据。"""
    fire = store.find("fire_prevention", fire_id)
    if fire is None:
        return None, f"监测记录 {fire_id} 不存在或已归档"
    if action not in ("升级响应", "解除风险"):
        return None, f"动作「{action}」应通过风险巡查凭据办理"

    if receipt_id is not None:
        receipt = _receipt_by_id(int(receipt_id))
        if receipt is None:
            return None, f"风险巡查凭据 {receipt_id} 不存在"
        if receipt.get("关联防火记录id") not in (None, fire_id):
            return None, (
                f"凭据 {receipt.get('凭据编号')} 属于防火监测记录"
                f" {receipt.get('关联防火记录id')}，不能用于本条记录"
            )

    if action == "升级响应":
        receipt = _receipt_by_id(int(receipt_id)) if receipt_id is not None else _receipt_for_fire(fire_id, RECEIPT_ACTIVE)
        if receipt is not None and receipt.get("状态") == "已接手" and receipt.get("关联防火记录id") == fire_id:
            return fire, f"凭据 {receipt.get('凭据编号')} 已由{receipt.get('办理班组')}接手巡查"
        if receipt is not None and receipt.get("完整") and receipt.get("状态") == "待接手":
            _activate_receipt(receipt, fire)
            fire["status"] = "待巡查"
            fire["pending"] = True
            fire["abnormal"] = True
            refresh_all()
            return fire, (
                f"凭据 {receipt.get('凭据编号')} 已交接，{receipt.get('办理班组')}接手"
                f"{receipt.get('记录时段')} 的巡查（采用风速 {receipt.get('采用风速'):g}m/s）"
            )
        if receipt is not None and not receipt.get("完整"):
            return fire, (
                f"升级响应被拒绝：凭据 {receipt.get('凭据编号')} 不完整，待核："
                + "；".join(receipt.get("缺失项") or ["缺少必要读数"])
            )

        alert = _latest_alert(str(fire.get("监测区域") or ""), include_pending=True)
        if alert is None:
            return None, (
                f"区域「{fire.get('监测区域')}」没有尚未办理的气象告警，无法生成风险巡查凭据"
            )
        receipt, message = create_receipt(
            int(alert.get("id", 0)),
            fire_id=fire_id,
            shift=shift or "防火班",
        )
        if receipt is None:
            return None, message
        _activate_receipt(receipt, fire)
        fire["status"] = "待巡查"
        fire["pending"] = True
        fire["abnormal"] = True
        refresh_all()
        if not receipt.get("完整"):
            return fire, (
                f"凭据 {receipt.get('凭据编号')} 已登记但判定为待核，"
                "不能作为升级依据，需补齐读数后重新判定："
                + "；".join(receipt.get("缺失项") or ["缺少必要读数"])
            )
        return fire, (
            f"已开具凭据 {receipt.get('凭据编号')}，{receipt.get('办理班组')}接手"
            f"{receipt.get('记录时段')} 的巡查（采用风速 {receipt.get('采用风速'):g}m/s）"
        )

    # 解除风险：只认已接手、完整且绑定本防火记录的凭据；
    # 后来的更正或新一轮实测不阻断原巡查解除，原凭据的时段与读数原样保留。
    receipt = _receipt_by_id(int(receipt_id)) if receipt_id is not None else _receipt_for_fire(fire_id, RECEIPT_ACTIVE)
    if receipt is None:
        return None, f"防火监测记录 {fire_id} 没有已接手或待接手的风险巡查凭据，不能解除风险"
    if receipt.get("状态") != "已接手":
        if receipt.get("状态") == "待接手":
            return None, (
                f"凭据 {receipt.get('凭据编号')} 仍待接线班组接手，"
                "不能由未接手原巡查的班组办理解除"
            )
        return None, f"凭据 {receipt.get('凭据编号')} 当前状态为「{receipt.get('状态')}」，不能解除风险"
    if not receipt.get("完整"):
        return None, (
            f"解除风险被拒绝：凭据 {receipt.get('凭据编号')} 不完整，待核："
            + "；".join(receipt.get("缺失项") or ["缺少必要读数"])
        )
    release_shift = shift or str(receipt.get("办理班组") or "防火班")
    receipt["状态"] = "已解除"
    receipt["解除时间"] = _now()
    receipt["解除班组"] = release_shift
    fire["status"] = "已解除"
    fire["pending"] = False
    fire["abnormal"] = False
    fire["处理结果"] = "已解除风险"
    fire["解除班组"] = release_shift
    _write_result(receipt, "已解除风险")
    refresh_all()
    return fire, (
        f"凭据 {receipt.get('凭据编号')} 已解除风险：采用 {receipt.get('记录时段')} "
        f"风速 {receipt.get('采用风速'):g}m/s、降水 {receipt.get('采用降水量'):g}mm，"
        f"原接手班组 {receipt.get('办理班组')}，气象依据已保留"
    )


def reset_state() -> None:
    """测试用：恢复种子中的策略与凭据，并重建告警。"""
    for name in (POLICY_TABLE, RECEIPT_TABLE, ALERT_TABLE):
        rows = store.rows(name)
        rows.clear()
        rows.extend(deepcopy(SEED_ROWS.get(name, [])))
    refresh_all()