"""防火巡查风险判定与风险巡查凭据测试。

覆盖题目要求：
* 同一巡查区域、已确认、实测风速 + 近一小时降水量齐备才参与判定；
* 原时段补传 / 原时段读数更正 / 后来一轮实测三种来报；
* 更正替代原读数，另一时段实测独立告警；
* 凭据办理升级响应与解除风险，结果回写气象记录和防火记录；
* 阈值变更只重算未办理告警，已接手凭据保留当时读数；
* 交错办理更正与解除时实际采用的时段与接班记录可回查。
"""
from __future__ import annotations

from copy import deepcopy

import pytest

from app.seed import SEED_ROWS
from app.services import risk_patrol as rp
from app.services.fire_prevention import FirePreventionService
from app.services.meteorology import MeteorologyService
from app.store import store

BASE = {
    "记录站点": "北坡站",
    "气温": "6℃",
    "降水量": "1mm",
    "记录日期": "2026-12-01",
    "记录人员": "自动气象站",
    "数据状态": "已确认",
}


@pytest.fixture
def services():
    rp.reset_state()
    # 每个用例都从同一份种子开始：前一个用例登记的气象记录不参与本用例的判定。
    for module in ("meteorology", "fire_prevention"):
        rows = store.rows(module)
        rows.clear()
        rows.extend(deepcopy(SEED_ROWS[module]))
    rp.refresh_all()
    yield MeteorologyService(), FirePreventionService()
    rp.reset_state()
    for module in ("meteorology", "fire_prevention"):
        rows = store.rows(module)
        rows.clear()
        rows.extend(deepcopy(SEED_ROWS[module]))
    rp.refresh_all()


def add_record(svc: MeteorologyService, **extra):
    values = dict(BASE)
    values.update(extra)
    entry, missing = svc.create_entry(values)
    assert missing == [], missing
    return entry


def add_backfill_13(svc: MeteorologyService):
    return add_record(
        svc, 风速="13m/s", 记录时段="08:00-09:00",
        来源类型="原时段补传", 巡查区域="云顶山北坡", 班组="北坡站",
    )


def add_correction_9(svc: MeteorologyService, target_id: int):
    return add_record(
        svc, 风速="9m/s", 记录时段="08:00-09:00",
        来源类型="原时段读数更正", 巡查区域="云顶山北坡",
        班组="北坡站", 更正原记录id=target_id,
    )


def add_later_16(svc: MeteorologyService):
    return add_record(
        svc, 风速="16m/s", 记录时段="09:00-10:00",
        来源类型="后来一轮实测", 巡查区域="云顶山北坡", 班组="后一班",
    )


def test_three_report_types_judged_independently(services):
    svc, _ = services
    a = add_backfill_13(svc)
    assert next(r for r in rp.get_records() if r["id"] == a["id"])["判定"] == rp.VERDICT_ESCALATE
    c = add_correction_9(svc, a["id"])
    b = add_later_16(svc)
    records = {item["id"]: item for item in rp.get_records()}
    # 13 被同一时段的更正替代，9 为原时段实际读数。
    assert records[a["id"]]["判定"] == rp.VERDICT_CORRECTED
    assert records[a["id"]]["更正为记录id"] == c["id"]
    assert records[c["id"]]["判定"] == rp.VERDICT_BELOW
    # 后一时段 16 是独立来报，不受原时段更正影响。
    assert records[b["id"]]["判定"] == rp.VERDICT_ESCALATE
    assert records[b["id"]]["有效"] is True
    assert records[b["id"]]["来源类型"] == rp.REPORT_LATER
    # 其他站的种子记录全部待核（无实测风速或未确认）。
    others = [item for item in rp.get_records() if item["id"] not in (a["id"], c["id"], b["id"])]
    assert others and all(item["判定"] == rp.VERDICT_PENDING for item in others)


def test_pending_reasons(services):
    svc, _ = services
    wind_level = add_record(svc, 记录站点="其他站", 风速="西北风5级",
                            记录时段="08:00-09:00", 来源类型="后来一轮实测")
    unconfirmed = add_record(svc, 风速="14m/s", 记录时段="09:00-10:00",
                             来源类型="后来一轮实测", 巡查区域="云顶山北坡",
                             数据状态="待校核", status="待确认")
    records = {item["id"]: item for item in rp.get_records()}
    assert records[wind_level["id"]]["判定"] == rp.VERDICT_PENDING
    assert any("只有风力级别" in reason for reason in records[wind_level["id"]]["缺失项"])
    assert records[unconfirmed["id"]]["判定"] == rp.VERDICT_PENDING
    assert "气象记录未确认" in records[unconfirmed["id"]]["缺失项"]
    receipt, message = rp.create_receipt(record_id=wind_level["id"])
    assert receipt is None and "待核" in message


def test_upgrade_retains_13_then_release_original(services):
    svc, fire = services
    a = add_backfill_13(svc)
    entry, message = fire.run_action(1, "升级响应")
    assert entry is not None, message
    receipt = next(item for item in rp.get_receipts() if item["关联防火记录id"] == 1)
    assert receipt["记录id"] == a["id"]
    assert receipt["采用风速"] == 13.0
    assert receipt["记录时段"] == "08:00-09:00"
    assert receipt["状态"] == "已接手"

    # 站点随后更正为 9，原记录被替代，但已接手凭据仍保留当时的 13。
    c = add_correction_9(svc, a["id"])
    assert store.find("meteorology", a["id"])["更正时接手班组"] == "防火班"
    assert receipt["采用风速"] == 13.0
    assert receipt["状态"] == "已接手"

    # 同一班里又测到更晚时段的 16，已送达值班台，但值班员只提交原班解除回执。
    b = add_later_16(svc)
    entry, message = fire.run_action(1, "解除风险", receipt_id=receipt["id"])
    assert entry is not None, message
    assert entry["status"] == "已解除"
    assert entry["风险凭据编号"] == receipt["凭据编号"]
    assert entry["采用风速"] == 13.0
    assert entry["采用时段"] == "08:00-09:00"
    record = store.find("meteorology", a["id"])
    assert record["处理结果"] == "已解除风险"
    assert record["采用风速"] == 13.0
    # 16 未被原班解除回执消费，仍是未办理的升级依据。
    alerts = {item["记录id"]: item for item in rp.get_alerts()}
    assert alerts[b["id"]]["判定"] == rp.VERDICT_ESCALATE
    assert alerts[b["id"]]["办理状态"] == "未办理"
    # 另一班已到岗，可以接着接手这一轮 16 的巡查。
    entry, message = fire.run_action(1, "升级响应", shift="后一班")
    assert entry is not None, message
    new_receipt = next(
        item for item in rp.get_receipts()
        if item["关联防火记录id"] == 1 and item["状态"] == "已接手"
    )
    assert new_receipt["记录id"] == b["id"]
    assert new_receipt["采用风速"] == 16.0
    assert new_receipt["办理班组"] == "后一班"


def test_release_requires_handed_over_receipt(services):
    svc, fire = services
    a = add_backfill_13(svc)
    receipt, _ = rp.create_receipt(record_id=a["id"], fire_id=1)
    assert receipt["状态"] == "待接手"
    entry, message = fire.run_action(1, "解除风险")
    assert entry is None and "不能由未接手原巡查的班组办理解除" in message
    entry, message = fire.run_action(1, "升级响应", receipt_id=receipt["id"])
    assert entry is not None
    c = add_correction_9(svc, a["id"])
    entry, message = fire.run_action(1, "解除风险")
    assert entry is not None
    assert store.find("meteorology", a["id"])["采用风速"] == 13.0


def test_threshold_change_recomputes_only_unhandled(services):
    svc, fire = services
    a = add_backfill_13(svc)
    fire.run_action(1, "升级响应")
    result = rp.set_policy(10, 2.0, "管理局防火办")
    alerts = {item["记录id"]: item for item in rp.get_alerts()}
    # 已接手的 13 保留 12m/s 阈值快照。
    assert alerts[a["id"]]["风速阈值"] == 12.0
    assert a["id"] in result["handled_alerts_untouched"]
    receipt = store.rows(rp.RECEIPT_TABLE)[0]
    assert receipt["风速阈值"] == 12.0
    assert receipt["采用风速"] == 13.0
    # 未办理的后一时段 16 按新阈值重算。
    b = add_later_16(svc)
    assert next(item for item in rp.get_alerts() if item["记录id"] == b["id"])["风速阈值"] == 10.0
    assert next(item for item in rp.get_alerts() if item["记录id"] == b["id"])["判定"] == rp.VERDICT_ESCALATE


def test_correction_interleaved_with_release_traces_shift(services):
    svc, fire = services
    a = add_backfill_13(svc)
    entry, message = fire.run_action(1, "升级响应")
    assert entry is not None
    c = add_correction_9(svc, a["id"])
    entry, message = fire.run_action(1, "解除风险")
    assert entry is not None
    trace, _ = rp.trace_record(a["id"])
    assert trace["采用的时段"] == "08:00-09:00"
    assert trace["采用的读数"] == {"风速": 13.0, "降水量": 1.0}
    assert trace["receipts"][0]["状态"] == "已解除"
    assert trace["更正时接手班组"] == "防火班"
    # 更正记录本身没有被凭据消费。
    trace_c, _ = rp.trace_record(c["id"])
    assert trace_c["receipts"] == []
    assert trace_c["alert"]["判定"] == rp.VERDICT_BELOW


def test_area_mismatch_rejected(services):
    svc, fire = services
    # 东岭的防火记录不接受北坡的气象记录。
    add_record(svc, 风速="15m/s", 记录时段="08:00-09:00",
               来源类型="后来一轮实测", 巡查区域="云顶山北坡")
    entry, message = fire.run_action(2, "升级响应", shift="防火班")
    assert entry is None and "没有尚未办理的气象告警" in message
