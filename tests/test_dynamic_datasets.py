"""Comprehensive tests for dynamic dataset upload, cleaning, auto-analysis, A->B switching & isolation."""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from qryvix.api import create_app
from qryvix.config import Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def ds_client(tmp_path: Path, warehouse_path: Path) -> TestClient:
    cfg = Settings(
        GROQ_API_KEY="",
        QRYVIX_ENV="test",
        QRYVIX_LLM_MODE="offline",
        QRYVIX_JWT_SECRET="dynamic-dataset-test-jwt-secret-key-123456",
        QRYVIX_WAREHOUSE_PATH=warehouse_path,
        QRYVIX_STATE_DIR=tmp_path / "runtime",
        QRYVIX_AUTH_DB_PATH=tmp_path / "runtime" / "auth.db",
        QRYVIX_CORS_ORIGINS="http://localhost:3000",
        QRYVIX_RATE_LIMIT_CHAT_PER_MIN=100,
        QRYVIX_RATE_LIMIT_API_PER_MIN=500,
    )
    with TestClient(create_app(cfg)) as client:
        yield client


def _auth_header(client: TestClient, label: str = "Tester") -> dict[str, str]:
    tok = client.post("/api/v1/auth/guest", json={"display_name": label}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _messy_sales_csv() -> bytes:
    # Intentionally messy CSV: empty col, whitespace, null tokens, currency text,
    # mixed dates, inconsistent casing, duplicate rows, missing value, extreme outlier
    return (
        b"Order Date,Region,Revenue,Empty Col,Notes\n"
        b'2024-01-10, north ,"$1,000.00",,ok\n'
        b'2024-01-10, north ,"$1,000.00",,ok\n'
        b'15/02/2024,NORTH,"$1,500.50",,ok\n'
        b'2024-02-20,North,"$1,200.00",,N/A\n'
        b'2024-03-05, south ,"$900.00",,ok\n'
        b'2024-03-10,South,"$950.00",,null\n'
        b"2024-03-18,SOUTH,,-,missing\n"
        b'2024-04-01,East,"$1,100.00",,ok\n'
        b'2024-04-05,east,"$1,050.00",,ok\n'
        b'2024-04-12,East,"$1,120.00",,ok\n'
        b'2024-05-01,West,"$1,000.00",,ok\n'
        b'2024-05-05,West,"$99,999.00",,outlier\n'
    )


def test_messy_csv_cleaning_approval_and_original_preservation(ds_client: TestClient) -> None:
    hdr = _auth_header(ds_client, "Cleaner")
    up = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("messy_sales.csv", _messy_sales_csv(), "text/csv")},
        headers=hdr,
    )
    assert up.status_code == 202
    ds = up.json()["dataset"]
    ds_id = ds["dataset_id"]
    assert ds["status"] == "ready"
    assert ds["progress_pct"] == 100
    assert ds["raw_rows"] == 12
    assert ds["clean_rows"] == 11  # 1 exact duplicate removed

    cl = ds_client.get(f"/api/v1/datasets/{ds_id}/cleaning", headers=hdr).json()
    ba = cl["before_after"]
    assert ba["duplicates_removed"] == 1
    assert "empty_col" in ba["empty_cols_dropped"]
    assert "revenue" in ba["numeric_cols_coerced"]
    assert "order_date" in ba["date_cols_parsed"]
    assert "region" in ba["category_cols_standardized"]
    assert ba["whitespace_cells_trimmed"] >= 1
    assert ba["placeholders_normalized"] >= 2

    # Original raw_data table is untouched (still 12 rows, 5 cols)
    raw_prev = ds_client.get(
        f"/api/v1/datasets/{ds_id}/preview?table=raw_data&limit=20", headers=hdr
    ).json()
    assert raw_prev["total_rows"] == 12
    assert len(raw_prev["columns"]) == 5

    # Risky actions await explicit approval (median impute on revenue, cap outliers on revenue)
    pending_ids = [a["action_id"] for a in cl["pending_approvals"]]
    assert "impute_median:revenue" in pending_ids
    assert "cap_outliers:revenue" in pending_ids

    approved = ds_client.post(
        f"/api/v1/datasets/{ds_id}/cleaning/approve",
        json={"action_ids": ["impute_median:revenue", "cap_outliers:revenue"]},
        headers=hdr,
    )
    assert approved.status_code == 200
    assert set(approved.json()["applied_action_ids"]) == {
        "impute_median:revenue",
        "cap_outliers:revenue",
    }
    after_cl = approved.json()["cleaning"]
    modes = {e["mode"] for e in after_cl["cleaning_log"]}
    assert "auto" in modes and "approved" in modes

    # Cleaned CSV & Original downloads both work
    dl_clean = ds_client.get(f"/api/v1/datasets/{ds_id}/download?version=cleaned", headers=hdr)
    assert dl_clean.status_code == 200
    assert b"empty_col" not in dl_clean.content

    dl_orig = ds_client.get(f"/api/v1/datasets/{ds_id}/download?version=original", headers=hdr)
    assert dl_orig.status_code == 200
    assert b"Empty Col" in dl_orig.content


def test_dataset_a_to_b_acceptance_no_stale_context(ds_client: TestClient) -> None:
    hdr = _auth_header(ds_client, "Analyst")

    # Dataset A: HR Compensation
    csv_a = (
        b"department,salary,bonus\n"
        b"Engineering,120000,15000\n"
        b"Engineering,130000,18000\n"
        b"Sales,90000,25000\n"
        b"HR,80000,5000\n"
    )
    ds_a = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("hr_comp.csv", csv_a, "text/csv")},
        headers=hdr,
    ).json()["dataset"]
    id_a = ds_a["dataset_id"]

    ans_a = ds_client.post(
        f"/api/v1/datasets/{id_a}/chat",
        json={"question": "Total salary by department"},
        headers=hdr,
    ).json()
    assert ans_a["response"]["grounding"]["is_grounded"] is True
    assert "250,000.00" in ans_a["response"]["answer"] or any(
        r.get("sum_salary") == 250000.0 for r in ans_a["response"]["data_rows"]
    )
    assert "department" in ans_a["response"]["data_columns"]

    # Dataset B: Completely different Retail Store Sales
    csv_b = b"store,units_sold,revenue\nDowntown,50,5000\nAirport,80,9600\nMall,40,3200\n"
    ds_b = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("store_sales.csv", csv_b, "text/csv")},
        headers=hdr,
    ).json()["dataset"]
    id_b = ds_b["dataset_id"]
    assert id_a != id_b

    analysis_b = ds_client.get(f"/api/v1/datasets/{id_b}/analysis", headers=hdr).json()
    cols_b = {c["name"] for c in analysis_b["columns"]}
    assert cols_b == {"store", "units_sold", "revenue"}
    assert "salary" not in cols_b and "department" not in cols_b

    ans_b = ds_client.post(
        f"/api/v1/datasets/{id_b}/chat",
        json={"question": "Total revenue by store"},
        headers=hdr,
    ).json()
    assert "store" in ans_b["response"]["data_columns"]
    assert "salary" not in ans_b["response"]["answer"].lower()
    assert "engineering" not in ans_b["response"]["answer"].lower()
    assert any(r.get("sum_revenue") == 9600.0 for r in ans_b["response"]["data_rows"])

    # Switching back to Dataset A preserves A's own chat & data untouched
    chats_a = ds_client.get(f"/api/v1/datasets/{id_a}/chats", headers=hdr).json()["chats"]
    chats_b = ds_client.get(f"/api/v1/datasets/{id_b}/chats", headers=hdr).json()["chats"]
    assert len(chats_a) == 1 and len(chats_b) == 1
    assert chats_a[0]["chat_id"] != chats_b[0]["chat_id"]

    # Repeated upload of the same file creates an independent workspace
    ds_a2 = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("hr_comp.csv", csv_a, "text/csv")},
        headers=hdr,
    ).json()["dataset"]
    assert ds_a2["dataset_id"] != id_a
    assert len(ds_client.get("/api/v1/datasets", headers=hdr).json()["datasets"]) == 3


def test_xlsx_upload_and_multi_sheet_support(ds_client: TestClient) -> None:
    hdr = _auth_header(ds_client, "ExcelUser")
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(
            {"product": ["A", "B", "C"], "price": [10.0, 20.0, 30.0], "qty": [5, 3, 2]}
        ).to_excel(writer, sheet_name="Sales", index=False)
        pd.DataFrame({"region": ["East", "West"], "manager": ["Sam", "Kai"]}).to_excel(
            writer, sheet_name="Managers", index=False
        )
    up = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={
            "file": (
                "quarterly.xlsx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=hdr,
    )
    assert up.status_code == 202
    ds = up.json()["dataset"]
    assert ds["status"] == "ready"
    assert "data" in ds["tables"] and "raw_data" in ds["tables"]
    assert "sheet_managers" in ds["tables"]


def test_cross_user_dataset_isolation_and_sql_security(ds_client: TestClient) -> None:
    hdr_a = _auth_header(ds_client, "UserA")
    hdr_b = _auth_header(ds_client, "UserB")

    csv_data = b"city,amount\nAustin,500\nBoston,700\n"
    ds_a = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("private.csv", csv_data, "text/csv")},
        headers=hdr_a,
    ).json()["dataset"]
    id_a = ds_a["dataset_id"]

    # User B cannot access, chat, download, or delete User A's dataset
    assert ds_client.get("/api/v1/datasets", headers=hdr_b).json()["datasets"] == []
    assert ds_client.get(f"/api/v1/datasets/{id_a}", headers=hdr_b).status_code == 404
    assert ds_client.get(f"/api/v1/datasets/{id_a}/analysis", headers=hdr_b).status_code == 404
    assert ds_client.get(f"/api/v1/datasets/{id_a}/cleaning", headers=hdr_b).status_code == 404
    assert ds_client.get(f"/api/v1/datasets/{id_a}/download", headers=hdr_b).status_code == 404
    assert (
        ds_client.post(
            f"/api/v1/datasets/{id_a}/chat", json={"question": "Total amount"}, headers=hdr_b
        ).status_code
        == 404
    )
    assert ds_client.delete(f"/api/v1/datasets/{id_a}", headers=hdr_b).status_code == 404

    # SQL injection blocked on User A's own dataset
    blk = ds_client.post(
        f"/api/v1/datasets/{id_a}/chat",
        json={"question": "DROP TABLE data; SELECT * FROM read_csv('/etc/passwd')"},
        headers=hdr_a,
    ).json()
    assert blk["response"]["blocked"] is True

    # Invalid & empty file uploads rejected
    assert (
        ds_client.post(
            "/api/v1/datasets/upload?sync=true",
            files={"file": ("bad.exe", b"mz", "application/octet-stream")},
            headers=hdr_a,
        ).status_code
        == 400
    )
    assert (
        ds_client.post(
            "/api/v1/datasets/upload?sync=true",
            files={"file": ("empty.csv", b"", "text/csv")},
            headers=hdr_a,
        ).status_code
        == 400
    )

    # Delete dataset cleans up
    assert ds_client.delete(f"/api/v1/datasets/{id_a}", headers=hdr_a).status_code == 200
    assert ds_client.get(f"/api/v1/datasets/{id_a}", headers=hdr_a).status_code == 404


def test_load_sample_dataset_and_refresh_cancel(ds_client: TestClient) -> None:
    hdr = _auth_header(ds_client, "Sampler")
    res = ds_client.post("/api/v1/datasets/load-sample?sync=true", headers=hdr)
    assert res.status_code == 202
    ds = res.json()["dataset"]
    assert ds["status"] == "ready"
    assert ds["clean_rows"] == 5804

    # Refresh re-runs pipeline cleanly
    ref = ds_client.post(f"/api/v1/datasets/{ds['dataset_id']}/refresh?sync=true", headers=hdr)
    assert ref.status_code == 202
    assert ref.json()["dataset"]["status"] == "ready"


def test_casing_tiebreak_and_sparse_column_drop_approval(ds_client: TestClient) -> None:
    """Verify Title Case wins casing ties (no lowercase 'north'/'south') and sparse-col drop approval works."""
    hdr = _auth_header(ds_client, "CasingQA")
    up = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("messy_sales.csv", _messy_sales_csv(), "text/csv")},
        headers=hdr,
    )
    ds_id = up.json()["dataset"]["dataset_id"]

    chat = ds_client.post(
        f"/api/v1/datasets/{ds_id}/chat",
        json={"question": "Total revenue by region"},
        headers=hdr,
    ).json()["response"]
    regions = {row["region"] for row in chat["data_rows"]}
    assert regions == {"North", "South", "East", "West"}

    # Sparse >50%-missing column + categorical missing-value approval
    sparse_csv = b"team,score,sparse_note\nAlpha,10,ok\nBeta,20,\n,30,\nGamma,40,\n"
    sp = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("sparse.csv", sparse_csv, "text/csv")},
        headers=hdr,
    ).json()["dataset"]["dataset_id"]
    cl = ds_client.get(f"/api/v1/datasets/{sp}/cleaning", headers=hdr).json()
    pending_ids = {a["action_id"] for a in cl["pending_approvals"]}
    assert "drop_column:sparse_note" in pending_ids
    assert "fill_unknown:team" in pending_ids

    res = ds_client.post(
        f"/api/v1/datasets/{sp}/cleaning/approve",
        json={"action_ids": ["drop_column:sparse_note", "fill_unknown:team"]},
        headers=hdr,
    )
    assert res.status_code == 200
    assert "sparse_note" not in {c["name"] for c in res.json()["analysis"]["columns"]}


def test_dynamic_agent_covers_all_offline_intents(ds_client: TestClient) -> None:
    """Exercise missing, duplicates, schema, raw-vs-clean, row count, outliers, correlation, trend, agg & greeting."""
    hdr = _auth_header(ds_client, "IntentQA")
    up = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("messy_sales.csv", _messy_sales_csv(), "text/csv")},
        headers=hdr,
    )
    ds_id = up.json()["dataset"]["dataset_id"]

    questions = [
        ("hi", "greeting"),
        ("Which columns have missing values?", "data_quality"),
        ("Check duplicate rows", "data_quality"),
        ("Compare raw vs cleaned row count", "data_quality"),
        ("Show table schema", "analytics_query"),
        ("How many rows are in this dataset?", "analytics_query"),
        ("Show outliers in revenue", "analytics_query"),
        ("Monthly trend of revenue", "analytics_query"),
        ("Lowest average revenue by region", "analytics_query"),
        ("Total revenue summary", "analytics_query"),
        ("Show top 3 rows", "analytics_query"),
    ]
    for q, expected_intent in questions:
        r = ds_client.post(f"/api/v1/datasets/{ds_id}/chat", json={"question": q}, headers=hdr)
        assert r.status_code == 200, q
        body = r.json()["response"]
        assert body["intent"] == expected_intent, (q, body["intent"])
        assert body["blocked"] is False, q
        if expected_intent != "greeting":
            assert body["data_rows"], q
            assert body["validation_results"][0]["is_valid"] is True

    # Two-numeric dataset for Pearson correlation intent
    num_csv = b"spend,revenue\n10,100\n20,200\n30,300\n40,400\n"
    num_id = ds_client.post(
        "/api/v1/datasets/upload?sync=true",
        files={"file": ("corr.csv", num_csv, "text/csv")},
        headers=hdr,
    ).json()["dataset"]["dataset_id"]
    corr = ds_client.post(
        f"/api/v1/datasets/{num_id}/chat",
        json={"question": "Correlation between spend and revenue"},
        headers=hdr,
    ).json()["response"]
    assert corr["data_rows"][0]["pearson_r"] == pytest.approx(1.0)


def test_dynamic_agent_handles_groq_exception_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated Groq provider failure must be caught, redacted, and never crash with 500."""
    import duckdb

    from qryvix import dynamic_agent

    class FailingRunnable:
        def invoke(self, _prompt: str) -> None:
            raise RuntimeError("API error with gsk_secret1234567890abcdef")

    class FailingGroq:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def with_structured_output(self, *_args: object, **_kwargs: object) -> FailingRunnable:
            return FailingRunnable()

    monkeypatch.setattr(dynamic_agent, "ChatGroq", FailingGroq)

    db_file = tmp_path / "ds.duckdb"
    conn = duckdb.connect(str(db_file))
    conn.execute("CREATE TABLE data (region VARCHAR, sales BIGINT)")
    conn.execute("INSERT INTO data VALUES ('East', 100), ('West', 200)")
    conn.execute("CREATE TABLE raw_data AS SELECT * FROM data")
    conn.close()

    cfg = Settings(
        GROQ_API_KEY="gsk_secret1234567890abcdef",
        QRYVIX_ENV="test",
        QRYVIX_LLM_MODE="groq",
    )
    resp = dynamic_agent.answer_dataset_question(
        "Total sales by region",
        dataset={"name": "test_ds", "tables": ["data", "raw_data"]},
        duckdb_path=db_file,
        analysis={
            "overview": {
                "row_count": 2,
                "numeric_columns": ["sales"],
                "categorical_columns": ["region"],
            },
            "columns": [
                {
                    "name": "region",
                    "type": "VARCHAR",
                    "role": "categorical",
                    "null_count": 0,
                    "distinct_count": 2,
                },
                {
                    "name": "sales",
                    "type": "BIGINT",
                    "role": "numeric",
                    "null_count": 0,
                    "distinct_count": 2,
                },
            ],
        },
        settings=cfg,
    )
    assert resp.llm_backend == "groq"
    assert resp.attempts == cfg.max_sql_retries
    assert "gsk_secret" not in resp.answer
    assert "[REDACTED_GROQ_KEY]" in resp.answer
    assert "Unable to complete query" in resp.answer


def test_per_user_dataset_quota_enforced(tmp_path: Path, warehouse_path: Path) -> None:
    """Uploads exceeding QRYVIX_MAX_DATASETS_PER_USER must fail cleanly with HTTP 413."""
    cfg = Settings(
        GROQ_API_KEY="",
        QRYVIX_ENV="test",
        QRYVIX_LLM_MODE="offline",
        QRYVIX_JWT_SECRET="quota-test-jwt-secret-key-1234567890",
        QRYVIX_WAREHOUSE_PATH=warehouse_path,
        QRYVIX_STATE_DIR=tmp_path / "runtime",
        QRYVIX_AUTH_DB_PATH=tmp_path / "runtime" / "auth.db",
        QRYVIX_MAX_DATASETS_PER_USER=2,
        QRYVIX_CORS_ORIGINS="http://localhost:3000",
    )
    with TestClient(create_app(cfg)) as client:
        hdr = _auth_header(client, "QuotaUser")
        for i in range(2):
            r = client.post(
                "/api/v1/datasets/upload?sync=true",
                files={"file": (f"d{i}.csv", b"a,b\n1,2\n3,4\n", "text/csv")},
                headers=hdr,
            )
            assert r.status_code == 202
        blocked = client.post(
            "/api/v1/datasets/upload?sync=true",
            files={"file": ("d2.csv", b"a,b\n5,6\n", "text/csv")},
            headers=hdr,
        )
        assert blocked.status_code == 413
        assert "Dataset quota reached" in blocked.json()["detail"]
