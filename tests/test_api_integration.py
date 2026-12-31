"""API integration tests for FastAPI endpoints, JWT auth, isolation, rate limits, and security headers."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qryvix.api import create_app
from qryvix.config import Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def api_client(tmp_path: Path, warehouse_path: Path) -> TestClient:
    cfg = Settings(
        GROQ_API_KEY="",
        QRYVIX_ENV="test",
        QRYVIX_LLM_MODE="offline",
        QRYVIX_JWT_SECRET="test-secret-key-for-qryvix-ci-only-12345",
        QRYVIX_WAREHOUSE_PATH=warehouse_path,
        QRYVIX_STATE_DIR=tmp_path / "runtime",
        QRYVIX_AUTH_DB_PATH=tmp_path / "runtime" / "auth.db",
        QRYVIX_CORS_ORIGINS="http://localhost:3000",
        QRYVIX_RATE_LIMIT_CHAT_PER_MIN=4,
        QRYVIX_RATE_LIMIT_API_PER_MIN=200,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        yield client


def test_health_readiness_and_security_headers(api_client: TestClient) -> None:
    res = api_client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "x-request-id" in res.headers

    ready = api_client.get("/api/v1/readiness")
    assert ready.status_code == 200
    assert ready.json()["latest_complete_month"] == "2018-08"


def test_metrics_and_governance_endpoints(api_client: TestClient) -> None:
    kpis = api_client.get("/api/v1/kpis")
    assert kpis.status_code == 200
    assert kpis.json()["delivered_orders"] == 5508

    monthly = api_client.get("/api/v1/metrics/monthly")
    assert monthly.status_code == 200
    assert len(monthly.json()) == 9

    targets = api_client.get("/api/v1/metrics/targets?month=2018-06")
    assert targets.status_code == 200
    assert len(targets.json()) == 5

    rc = api_client.get("/api/v1/metrics/root-cause?base_month=2018-05&compare_month=2018-06")
    assert rc.status_code == 200
    assert rc.json()["delta_revenue"] < 0

    same_month = api_client.get(
        "/api/v1/metrics/root-cause?base_month=2018-06&compare_month=2018-06"
    )
    assert same_month.status_code == 400

    assert api_client.get("/api/v1/metrics/delivery-reviews").status_code == 200
    assert api_client.get("/api/v1/metrics/payments").status_code == 200
    assert len(api_client.get("/api/v1/metrics/promos").json()) == 9
    assert len(api_client.get("/api/v1/quality").json()) >= 8
    assert api_client.get("/api/v1/freshness").status_code == 200
    assert "v_monthly_kpis" in api_client.get("/api/v1/schema").json()["tables"]
    assert api_client.get("/api/v1/schema/secret_table").status_code == 403


def test_sql_validate_endpoint(api_client: TestClient) -> None:
    ok = api_client.post("/api/v1/sql/validate", json={"sql": "SELECT * FROM v_monthly_kpis"})
    assert ok.status_code == 200
    assert ok.json()["is_valid"] is True

    bad = api_client.post("/api/v1/sql/validate", json={"sql": "DROP TABLE orders"})
    assert bad.status_code == 200
    assert bad.json()["is_valid"] is False
    assert bad.json()["error_code"] == "FORBIDDEN_KEYWORD"


def test_auth_required_and_cross_user_chat_isolation(api_client: TestClient) -> None:
    # Unauthenticated access rejected
    assert api_client.post("/api/v1/chat", json={"question": "Hello"}).status_code == 401
    assert api_client.get("/api/v1/chats").status_code == 401
    assert (
        api_client.get(
            "/api/v1/chats", headers={"Authorization": "Bearer forged.jwt.token"}
        ).status_code
        == 401
    )

    # Register Alice
    reg_a = api_client.post(
        "/api/v1/auth/register",
        json={"email": "alice@test.local", "password": "StrongPassword1!", "display_name": "Alice"},
    )
    assert reg_a.status_code == 201
    tok_a = reg_a.json()["access_token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}

    # Duplicate register fails
    dup = api_client.post(
        "/api/v1/auth/register",
        json={"email": "alice@test.local", "password": "StrongPassword1!", "display_name": "Alice"},
    )
    assert dup.status_code == 400

    # Wrong password rejected
    bad_login = api_client.post(
        "/api/v1/auth/login",
        json={"email": "alice@test.local", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    # Alice asks a real business question
    chat_a = api_client.post(
        "/api/v1/chat",
        json={"question": "June 2018 mein kaun se regions ne target miss kiya?"},
        headers=hdr_a,
    )
    assert chat_a.status_code == 200
    body = chat_a.json()
    cid_a = body["chat_id"]
    assert body["response"]["language"] == "Hinglish"
    assert body["response"]["grounding"]["is_grounded"] is True

    # Guest Bob cannot read, export, or delete Alice's chat
    tok_b = api_client.post("/api/v1/auth/guest", json={"display_name": "Bob"}).json()[
        "access_token"
    ]
    hdr_b = {"Authorization": f"Bearer {tok_b}"}
    assert api_client.get(f"/api/v1/chats/{cid_a}", headers=hdr_b).status_code == 404
    assert (
        api_client.get(f"/api/v1/chats/{cid_a}/export?format=md", headers=hdr_b).status_code == 404
    )
    assert api_client.delete(f"/api/v1/chats/{cid_a}", headers=hdr_b).status_code == 404

    # Alice can export her report in md and json
    exp_md = api_client.get(f"/api/v1/chats/{cid_a}/export?format=md", headers=hdr_a)
    assert exp_md.status_code == 200
    assert "# QRYVIX BI Report" in exp_md.text
    exp_json = api_client.get(f"/api/v1/chats/{cid_a}/export?format=json", headers=hdr_a)
    assert exp_json.status_code == 200
    assert exp_json.json()["application"] == "QRYVIX AI BI Platform v2.0"

    # Alice deletes her own chat
    assert api_client.delete(f"/api/v1/chats/{cid_a}", headers=hdr_a).status_code == 200
    assert api_client.get("/api/v1/chats", headers=hdr_a).json()["chats"] == []


def test_chat_rate_limiting_returns_429(api_client: TestClient) -> None:
    tok = api_client.post("/api/v1/auth/guest").json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    statuses = [
        api_client.post("/api/v1/chat", json={"question": "Hello"}, headers=hdr).status_code
        for _ in range(5)
    ]
    assert statuses[:4] == [200, 200, 200, 200]
    assert statuses[4] == 429
