"""风险巡查 API 集成测试：登记、交接、解除与回查走 HTTP 接口。"""
from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.seed import SEED_ROWS
from app.services import risk_patrol as rp
from app.store import store


@pytest.fixture(autouse=True)
def clean_state(store):
    for module in ("meteorology", "fire_prevention"):
        rows = store.rows(module)
        rows.clear()
        rows.extend(deepcopy(SEED_ROWS[module]))
    rp.reset_state()
    yield
    rp.reset_state()


def register(client: TestClient, **extra) -> dict:
    values = {
        "记录站点": "北坡站", "气温": "6℃", "降水量": "1mm",
        "记录日期": "2026-12-01", "记录人员": "自动气象站", "数据状态": "已确认",
    }
    values.update(extra)
    resp = client.post("/api/meteorology", json={"values": values})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True, body
    return body["entry"]


def test_risk_endpoint_and_three_reports(client: TestClient):
    a = register(client, 风速="13m/s", 记录时段="08:00-09:00",
                 来源类型="原时段补传", 巡查区域="云顶山北坡", 班组="北坡站")
    overview = client.get("/api/risk-patrol").json()
    records = {item["id"]: item for item in overview["records"]}
    assert records[a["id"]]["判定"] == rp.VERDICT_ESCALATE

    # 北坡站先上报 13，防火班据此接手巡查。
    resp = client.post("/api/fire_prevention/1/actions",
                       json={"action": "升级响应", "shift": "防火班"})
    assert resp.json()["ok"] is True, resp.text
    receipts = client.get("/api/risk-patrol/receipts").json()["items"]
    receipt = next(item for item in receipts if item["关联防火记录id"] == 1)
    assert receipt["记录id"] == a["id"]
    assert receipt["采用风速"] == 13.0
    assert receipt["记录时段"] == "08:00-09:00"

    # 站点随后把这次读数更正为 9；同一班里又测到更晚时段的 16。
    c = register(client, 风速="9m/s", 记录时段="08:00-09:00",
                 来源类型="原时段读数更正", 巡查区域="云顶山北坡", 更正原记录id=a["id"])
    b = register(client, 风速="16m/s", 记录时段="09:00-10:00",
                 来源类型="后来一轮实测", 巡查区域="云顶山北坡", 班组="后一班")
    records = {item["id"]: item for item in client.get("/api/risk-patrol/records").json()["items"]}
    # 已接手的告警保留办理当时的判定快照，但轨迹标明原读数已被更正替代。
    assert records[a["id"]]["有效"] is False
    assert records[a["id"]]["更正为记录id"] == c["id"]
    assert records[c["id"]]["判定"] == rp.VERDICT_BELOW
    assert records[b["id"]]["判定"] == rp.VERDICT_ESCALATE

    # 更正之后，原记录上可核对更正发生时已接手的班组；原凭据仍是 13。
    resp = client.get(f"/api/risk-patrol/records/{a['id']}/trace")
    trace = resp.json()
    assert trace["采用的时段"] == "08:00-09:00"
    assert trace["采用的读数"]["风速"] == 13.0
    assert trace["更正时接手班组"] == "防火班"
    receipt = client.get(f"/api/risk-patrol/receipts/{receipt['id']}").json()
    assert receipt["采用风速"] == 13.0

    # 值班员只提交原班解除回执；后一时段 16 仍留在待办。
    resp = client.post(f"/api/risk-patrol/receipts/{receipt['id']}/release", json={})
    assert resp.json()["ok"] is True, resp.text
    fire = client.get("/api/fire_prevention/1").json()
    assert fire["status"] == "已解除"
    assert fire["采用风速"] == 13.0
    alerts = {item["记录id"]: item for item in client.get("/api/risk-patrol/alerts").json()["items"]}
    assert alerts[b["id"]]["办理状态"] == "未办理"

    # 另一班到岗接手 16。
    resp = client.post("/api/fire_prevention/1/actions",
                       json={"action": "升级响应", "shift": "后一班"})
    assert resp.json()["ok"] is True, resp.text
    new_receipt = next(
        item for item in client.get("/api/risk-patrol/receipts").json()["items"]
        if item["状态"] == "已接手"
    )
    assert new_receipt["记录id"] == b["id"]
    assert new_receipt["采用风速"] == 16.0


def test_policy_endpoint_recomputes_unhandled(client: TestClient):
    a = register(client, 风速="13m/s", 记录时段="08:00-09:00",
                 来源类型="原时段补传", 巡查区域="云顶山北坡")
    client.post("/api/fire_prevention/1/actions", json={"action": "升级响应"})
    resp = client.post("/api/risk-patrol/policy",
                       json={"wind_threshold": 10, "rain_threshold": 2, "changed_by": "管理局"})
    assert resp.json()["ok"] is True
    assert a["id"] in resp.json()["handled_alerts_untouched"]
    receipt = client.get("/api/risk-patrol/receipts").json()["items"][0]
    assert receipt["风速阈值"] == 12.0
    assert receipt["采用风速"] == 13.0
    # 未办理的记录按新阈值重算。
    register(client, 风速="11m/s", 记录时段="09:00-10:00",
             来源类型="后来一轮实测", 巡查区域="云顶山北坡")
    records = {item["id"]: item for item in client.get("/api/risk-patrol/records").json()["items"]}
    new_id = max(records)
    assert records[new_id]["判定"] == rp.VERDICT_ESCALATE


def test_pending_and_area_rules_over_api(client: TestClient):
    register(client, 记录站点="其他站", 风速="西北风5级",
             记录时段="08:00-09:00", 来源类型="后来一轮实测")
    record = client.get("/api/risk-patrol/records").json()["items"][-1]
    assert record["判定"] == rp.VERDICT_PENDING
    resp = client.post("/api/risk-patrol/receipts", json={"record_id": record["id"]})
    assert resp.json()["ok"] is False
    assert "待核" in resp.json()["message"]

    resp = client.post("/api/fire_prevention/2/actions",
                       json={"action": "升级响应", "shift": "防火班"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
