"""Comprehensive security test suite for Voice Katha."""

from pathlib import Path

import pytest
from app.db import get_db, init_db
from app.main import create_app
from app.security import api_rate_limiter, hash_session_token, login_rate_limiter
from fastapi.testclient import TestClient


@pytest.fixture()
def sec_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    db_file = str(tmp_path / "sec_khata.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    init_db(db_file)
    return db_file


def _register_client(
    app,
    *,
    shop_name: str,
    username: str,
    password: str = "StrongPass123",
    base_url: str = "http://testserver",
) -> tuple[TestClient, dict]:
    tc = TestClient(app, base_url=base_url)
    res = tc.post(
        "/api/auth/register",
        json={"shop_name": shop_name, "username": username, "password": password},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    tc.headers["X-CSRF-Token"] = body["csrf_token"]
    return tc, body


def test_unauthenticated_requests_rejected(sec_env: str) -> None:
    app = create_app()
    anon = TestClient(app)

    assert anon.get("/health").status_code == 200

    protected_gets = [
        "/api/auth/me",
        "/api/customers",
        "/api/customers/1",
        "/api/summary/today",
        "/api/promises",
        "/api/promises/1",
        "/api/lost-sales",
        "/api/deliveries",
        "/api/deliveries/1",
        "/api/overview",
        "/api/suppliers",
    ]
    for path in protected_gets:
        resp = anon.get(path)
        assert resp.status_code == 401, f"{path} returned {resp.status_code}"

    protected_posts = [
        ("/api/entries", {"customer_name": "Ramesh", "type": "credit", "amount": 100}),
        ("/api/promises", {"party_name": "Mohan", "description": "Test"}),
        ("/api/lost-sales", {"product_name": "Butter"}),
        ("/api/deliveries", {"supplier_name": "Mohan", "items": [{"product_name": "Oil", "expected_quantity": 2, "received_quantity": 1}]}),
        ("/api/voice/interpret", {"text": "Ramesh 100 credit"}),
        ("/api/demo/seed", {}),
    ]
    for path, payload in protected_posts:
        resp = anon.post(path, json=payload)
        assert resp.status_code == 401, f"POST {path} returned {resp.status_code}"


def test_argon2id_password_rules_and_no_hash_leak(sec_env: str) -> None:
    app = create_app()
    tc = TestClient(app)

    # Weak password rejected
    weak = tc.post(
        "/api/auth/register",
        json={"shop_name": "Shop 1", "username": "owner1", "password": "short"},
    )
    assert weak.status_code == 400
    assert weak.json()["error"]["code"] == "weak_password"

    # Valid registration stores Argon2id hash and never exposes it
    reg = tc.post(
        "/api/auth/register",
        json={"shop_name": "Shop 1", "username": "owner1", "password": "ValidPassword99"},
    )
    assert reg.status_code == 201
    assert "password_hash" not in str(reg.json())

    with get_db(sec_env) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE username = 'owner1'").fetchone()
        assert row is not None
        assert str(row["password_hash"]).startswith("$argon2id$")

    # Wrong password rejected
    bad_login = tc.post(
        "/api/auth/login",
        json={"username": "owner1", "password": "WrongPassword99"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "invalid_credentials"


def test_cookie_attributes_session_fixation_expiry_and_logout(
    sec_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SECURE_COOKIES", "true")
    app = create_app()
    tc = TestClient(app, base_url="https://testserver")

    reg = tc.post(
        "/api/auth/register",
        json={"shop_name": "Secure Shop", "username": "sec_owner", "password": "SecurePass123"},
    )
    assert reg.status_code == 201
    set_cookie = reg.headers.get("set-cookie", "")
    assert "__Host-vk_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=lax" in set_cookie.replace("samesite=lax", "SameSite=lax")
    assert "Path=/" in set_cookie

    first_cookie_val = tc.cookies.get("__Host-vk_session")
    assert first_cookie_val is not None

    # Login rotates session token (session fixation protection)
    login = tc.post(
        "/api/auth/login",
        json={"username": "sec_owner", "password": "SecurePass123"},
    )
    assert login.status_code == 200
    second_cookie_val = tc.cookies.get("__Host-vk_session")
    assert second_cookie_val is not None
    assert second_cookie_val != first_cookie_val

    # Old session token is deleted in DB
    with get_db(sec_env) as conn:
        old_row = conn.execute(
            "SELECT * FROM sessions WHERE id_hash = ?",
            (hash_session_token(first_cookie_val),),
        ).fetchone()
        assert old_row is None

    # CSRF check: missing header -> 403
    no_csrf = tc.post("/api/auth/logout")
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "invalid_csrf"

    # Valid CSRF -> logout revokes session
    csrf = login.json()["csrf_token"]
    logout = tc.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 200

    # Subsequent request with revoked session is rejected
    tc.cookies.set("__Host-vk_session", second_cookie_val)
    assert tc.get("/api/auth/me").status_code == 401
    tc.cookies.clear()

    # Expired session is rejected and cleaned up
    login2 = tc.post(
        "/api/auth/login",
        json={"username": "sec_owner", "password": "SecurePass123"},
    )
    tok2 = tc.cookies.get("__Host-vk_session")
    assert tok2 is not None
    with get_db(sec_env) as conn:
        conn.execute(
            "UPDATE sessions SET expires_at = '2020-01-01T00:00:00Z' WHERE id_hash = ?",
            (hash_session_token(tok2),),
        )
    expired = tc.get("/api/auth/me")
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "session_expired"


def test_multishop_idor_isolation_across_all_modules(sec_env: str) -> None:
    app = create_app()
    shop_a, _ = _register_client(app, shop_name="Shop Alpha", username="alpha_owner")
    shop_b, _ = _register_client(app, shop_name="Shop Beta", username="beta_owner")

    # Shop A creates customer + entry
    e_res = shop_a.post(
        "/api/entries",
        json={"customer_name": "Secret Customer", "type": "credit", "amount": 900},
    )
    assert e_res.status_code == 201
    cust_a_id = e_res.json()["customer"]["id"]
    entry_a_id = e_res.json()["entry"]["id"]

    # Shop A creates promise
    p_res = shop_a.post(
        "/api/promises",
        json={"party_name": "Alpha Supplier", "description": "Replace 4 jars", "quantity": 4},
    )
    assert p_res.status_code == 201
    promise_a_id = p_res.json()["commitment"]["id"]

    # Shop A creates lost sale
    ls_res = shop_a.post(
        "/api/lost-sales",
        json={"product_name": "Alpha Butter", "customer_count": 3, "reason": "out_of_stock"},
    )
    assert ls_res.status_code == 201
    ls_a_id = ls_res.json()["event"]["id"]

    # Shop A creates delivery audit
    d_res = shop_a.post(
        "/api/deliveries",
        json={
            "supplier_name": "Alpha Wholesale",
            "items": [
                {
                    "product_name": "Oil tins",
                    "expected_quantity": 5,
                    "received_quantity": 3,
                    "damaged_quantity": 0,
                }
            ],
        },
    )
    assert d_res.status_code == 201
    del_a_id = d_res.json()["delivery"]["id"]

    # Shop B CANNOT read or mutate ANY of Shop A's records
    assert shop_b.get("/api/customers").json()["customers"] == []
    assert shop_b.get(f"/api/customers/{cust_a_id}").status_code == 404
    assert shop_b.post(f"/api/entries/{entry_a_id}/void").status_code == 404

    assert shop_b.get("/api/promises").json()["commitments"] == []
    assert shop_b.get(f"/api/promises/{promise_a_id}").status_code == 404
    assert (
        shop_b.post(
            f"/api/promises/{promise_a_id}/fulfil",
            json={"mark_fulfilled": True},
        ).status_code
        == 404
    )

    assert shop_b.get("/api/lost-sales").json()["events"] == []
    assert (
        shop_b.patch(
            f"/api/lost-sales/{ls_a_id}/reason",
            json={"reason": "not_stocked"},
        ).status_code
        == 404
    )

    assert shop_b.get("/api/deliveries").json()["deliveries"] == []
    assert shop_b.get(f"/api/deliveries/{del_a_id}").status_code == 404
    assert shop_b.post(f"/api/deliveries/{del_a_id}/commitments", json={}).status_code == 404

    assert shop_b.get("/api/suppliers").json()["suppliers"] == []
    ov_b = shop_b.get("/api/overview").json()
    assert ov_b["khata"]["total_baaki"] == 0
    assert ov_b["promises"]["open_count"] == 0
    assert ov_b["deliveries"]["recent_count"] == 0

    # Voice queries for Shop B do NOT see Shop A's promises or customers
    vq_b = shop_b.post(
        "/api/voice/interpret",
        json={"text": "What am I still waiting for?"},
    )
    assert vq_b.status_code == 200
    assert vq_b.json()["result"]["commitments"] == []

    vc_b = shop_b.post(
        "/api/voice/interpret",
        json={"text": "how much does Secret Customer owe"},
    )
    assert vc_b.status_code == 200
    assert vc_b.json()["customer"]["status"] != "existing"


def test_rate_limit_body_size_sqli_cors_and_prod_guards(
    sec_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://voicekhata.example.com")
    monkeypatch.setenv("TRUSTED_HOSTS", "voicekhata.example.com,testserver")
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "2048")

    app = create_app()
    # OpenAPI docs disabled in production
    anon = TestClient(app)
    assert anon.get("/docs").status_code == 404
    assert anon.get("/openapi.json").status_code == 404

    # Security headers present
    h = anon.get("/health")
    assert h.status_code == 200
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("referrer-policy") == "no-referrer"
    assert "microphone=(self)" in h.headers.get("permissions-policy", "")
    assert "on-device-speech-recognition=(self)" in h.headers.get("permissions-policy", "")
    assert "max-age=31536000" in h.headers.get("strict-transport-security", "")

    # CORS allows configured HTTPS origin, rejects unauthorized origin
    cors_ok = anon.options(
        "/api/auth/login",
        headers={
            "Origin": "https://voicekhata.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert cors_ok.headers.get("access-control-allow-origin") == "https://voicekhata.example.com"

    cors_bad = anon.options(
        "/api/auth/login",
        headers={
            "Origin": "https://evil.attacker.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in cors_bad.headers

    # Register owner & test prod demo guard, cache-control, oversized payload, SQLi
    owner_tc, _ = _register_client(
        app,
        shop_name="Prod Kirana",
        username="prod_owner",
        base_url="https://testserver",
    )
    me = owner_tc.get("/api/auth/me")
    assert me.headers.get("cache-control") == "no-store"

    # Production demo seed blocked for non-admin owner
    demo_block = owner_tc.post("/api/demo/seed?reset=true")
    assert demo_block.status_code == 403
    assert demo_block.json()["error"]["code"] == "demo_disabled"

    # Oversized payload rejected with 413
    big_res = owner_tc.post(
        "/api/entries",
        json={
            "customer_name": "Ramesh",
            "type": "credit",
            "amount": 100,
            "spoken_text": "x" * 3000,
        },
    )
    assert big_res.status_code == 413

    # SQL injection attempt treated strictly as literal parameter
    sqli = owner_tc.get("/api/promises", params={"party_name": "' OR 1=1 --"})
    assert sqli.status_code == 200
    assert sqli.json()["commitments"] == []

    # Login rate limit triggers 429 after 5 failed attempts on same username
    login_rate_limiter.reset()
    for _ in range(5):
        r = anon.post(
            "/api/auth/login",
            json={"username": "prod_owner", "password": "WrongPassword1"},
        )
        assert r.status_code == 401
    blocked = anon.post(
        "/api/auth/login",
        json={"username": "prod_owner", "password": "WrongPassword1"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"


def test_create_shop_registration_duplicates_validation_and_db_failure(
    sec_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from pathlib import Path
    from app.config import get_db_path

    # Default DB_PATH when unset must resolve inside repo/data/khata.db rather than /data/khata.db
    monkeypatch.delenv("DB_PATH", raising=False)
    default_path = Path(get_db_path())
    assert default_path.name == "khata.db"
    assert default_path.parent.name == "data"
    assert str(default_path) != "/data/khata.db"

    monkeypatch.setenv("DB_PATH", sec_env)
    app = create_app()
    tc = TestClient(app, base_url="http://localhost:8000")

    # 1. Invalid inputs produce structured, safe error codes
    empty_shop = tc.post(
        "/api/auth/register",
        json={"shop_name": "", "username": "ramesh_store", "password": "KhataTest!123"},
    )
    assert empty_shop.status_code == 400
    assert empty_shop.json()["error"]["code"] == "invalid_shop_name"

    short_user = tc.post(
        "/api/auth/register",
        json={"shop_name": "Sri Lakshmi Kirana", "username": "ab", "password": "KhataTest!123"},
    )
    assert short_user.status_code == 400
    assert short_user.json()["error"]["code"] == "invalid_username"

    empty_pw = tc.post(
        "/api/auth/register",
        json={"shop_name": "Sri Lakshmi Kirana", "username": "ramesh_store", "password": ""},
    )
    assert empty_pw.status_code == 400
    assert empty_pw.json()["error"]["code"] == "weak_password"

    # 2. Successful registration creates shop + owner and enables immediate login
    reg = tc.post(
        "/api/auth/register",
        json={"shop_name": "Sri Lakshmi Kirana", "username": "ramesh_store", "password": "KhataTest!123"},
    )
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["shop"]["name"] == "Sri Lakshmi Kirana"
    assert reg_body["user"]["username"] == "ramesh_store"
    assert reg_body["user"]["role"] == "owner"
    assert reg_body["csrf_token"]

    me_res = tc.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["shop"]["name"] == "Sri Lakshmi Kirana"

    # Logout and sign back in with the newly registered credentials
    logout_res = tc.post("/api/auth/logout", headers={"X-CSRF-Token": reg_body["csrf_token"]})
    assert logout_res.status_code == 200

    login_res = tc.post(
        "/api/auth/login",
        json={"username": "ramesh_store", "password": "KhataTest!123"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["username"] == "ramesh_store"

    # 3. Duplicate username (case-insensitive) returns 409 username_taken
    dup = tc.post(
        "/api/auth/register",
        json={"shop_name": "Duplicate Shop", "username": "RAMESH_STORE", "password": "KhataTest!123"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "username_taken"

    # 4. Database failure returns safe 503 without leaking file paths, tracebacks, or passwords
    def _failing_connect(*args, **kwargs):
        raise sqlite3.OperationalError("unable to open database file /secret/path.db")

    monkeypatch.setattr("app.routes.auth.get_db", _failing_connect)
    db_err = tc.post(
        "/api/auth/register",
        json={"shop_name": "Fail Shop", "username": "fail_owner", "password": "SecretPassword!99"},
    )
    assert db_err.status_code == 503
    err_text = db_err.text
    assert db_err.json()["error"]["code"] == "database_unavailable"
    assert "/secret/path.db" not in err_text
    assert "SecretPassword!99" not in err_text
    assert "Traceback" not in err_text


def test_bootstrap_accounts_serverless_cold_start(
    sec_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from app.db import get_db
    from app.services.auth import ensure_bootstrap_accounts

    monkeypatch.setenv("DB_PATH", sec_env)
    monkeypatch.setenv("BOOTSTRAP_SHOP_USERNAME", "demo_shop")
    monkeypatch.setenv("BOOTSTRAP_SHOP_PASSWORD", "1234")
    monkeypatch.setenv("BOOTSTRAP_SHOP_NAME", "Demo Kirana")
    monkeypatch.setenv("BOOTSTRAP_SEED_DEMO", "true")
    monkeypatch.setenv(
        "BOOTSTRAP_ACCOUNTS_JSON",
        json.dumps(
            [
                {
                    "shop_name": "Kaveri Stores",
                    "username": "kaveri_owner",
                    "password": "KaveriPass!456",
                    "seed_demo": False,
                }
            ]
        ),
    )

    with get_db(sec_env) as conn:
        created_first = ensure_bootstrap_accounts(conn)
        created_second = ensure_bootstrap_accounts(conn)
    assert created_first == 2
    assert created_second == 0

    # Invalid BOOTSTRAP_ACCOUNTS_JSON must not crash startup
    monkeypatch.setenv("BOOTSTRAP_ACCOUNTS_JSON", "{not-valid-json")
    with get_db(sec_env) as conn:
        assert ensure_bootstrap_accounts(conn) == 0

    app = create_app()
    tc = TestClient(app, base_url="http://localhost:8000")

    # Public signup must still enforce the strong password policy
    weak_reg = tc.post(
        "/api/auth/register",
        json={"shop_name": "Weak Shop", "username": "weak_user", "password": "1234"},
    )
    assert weak_reg.status_code == 400
    assert weak_reg.json()["error"]["code"] == "weak_password"

    login_demo = tc.post(
        "/api/auth/login",
        json={"username": "demo_shop", "password": "1234"},
    )
    assert login_demo.status_code == 200
    assert login_demo.json()["shop"]["name"] == "Demo Kirana"
    assert len(tc.get("/api/customers").json()["customers"]) > 0

    login_kaveri = tc.post(
        "/api/auth/login",
        json={"username": "kaveri_owner", "password": "KaveriPass!456"},
    )
    assert login_kaveri.status_code == 200
    assert login_kaveri.json()["shop"]["name"] == "Kaveri Stores"
    assert tc.get("/api/customers").json()["customers"] == []


def test_demo_entry_endpoint_seeds_all_five_modules(
    sec_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DB_PATH", sec_env)
    app = create_app()
    tc = TestClient(app, base_url="http://localhost:8000")

    r1 = tc.post("/api/auth/demo")
    assert r1.status_code == 200
    body = r1.json()
    assert body["shop"]["name"] == "Demo Kirana"
    assert body["user"]["role"] == "owner"
    assert body["csrf_token"]

    assert len(tc.get("/api/customers").json()["customers"]) == 5
    assert len(tc.get("/api/promises").json()["commitments"]) == 3
    assert len(tc.get("/api/lost-sales").json()["events"]) == 3
    assert len(tc.get("/api/deliveries").json()["deliveries"]) == 1
    inv = tc.get("/api/inventory").json()
    assert len(inv["items"]) == 6
    assert inv["counts"]["low_stock"] >= 2

    # Second click reuses the same demo shop idempotently without duplicating records
    r2 = tc.post("/api/auth/demo")
    assert r2.status_code == 200
    assert r2.json()["shop"]["id"] == body["shop"]["id"]
    assert len(tc.get("/api/inventory").json()["items"]) == 6


def test_serverless_cross_container_signed_session_auth(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Signed v1 session cookies remain valid across isolated Vercel serverless containers."""
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_PROJECT_ID", "prj_test_khata_01")
    monkeypatch.setenv("BOOTSTRAP_SHOP_USERNAME", "demo")
    monkeypatch.setenv("BOOTSTRAP_SHOP_NAME", "Demo")
    monkeypatch.setenv("BOOTSTRAP_SHOP_PASSWORD", "1234")
    monkeypatch.setenv("TRUSTED_HOSTS", "localhost,127.0.0.1,testserver")

    # Container A creates the demo session in its ephemeral /tmp DB.
    db_a = str(tmp_path / "container_a.db")
    monkeypatch.setenv("DB_PATH", db_a)
    init_db(db_a)
    app_a = create_app()
    tc_a = TestClient(app_a, base_url="http://localhost:8000")
    demo_res = tc_a.post("/api/auth/demo")
    assert demo_res.status_code == 200
    cookie_val = demo_res.cookies.get("vk_session") or tc_a.cookies.get("vk_session")
    assert cookie_val and cookie_val.startswith("v1.")

    # Container B starts completely cold with a brand-new empty SQLite DB.
    db_b = str(tmp_path / "container_b.db")
    monkeypatch.setenv("DB_PATH", db_b)
    init_db(db_b)
    app_b = create_app()
    tc_b = TestClient(app_b, base_url="http://localhost:8000")
    tc_b.cookies.set("vk_session", cookie_val)

    for path in (
        "/api/overview",
        "/api/summary/today",
        "/api/customers",
        "/api/promises?status=open",
        "/api/lost-sales?period=30d",
        "/api/deliveries",
        "/api/inventory",
        "/api/voice/providers",
        "/api/voice/vocabulary",
        "/api/security/status",
    ):
        resp = tc_b.get(path)
        assert resp.status_code == 200, f"{path} failed with {resp.status_code}: {resp.text}"

    assert len(tc_b.get("/api/customers").json()["customers"]) == 5
    assert len(tc_b.get("/api/promises").json()["commitments"]) == 3
    assert len(tc_b.get("/api/lost-sales").json()["events"]) == 3
    assert len(tc_b.get("/api/deliveries").json()["deliveries"]) == 1
    assert len(tc_b.get("/api/inventory").json()["items"]) == 6

    # Tampered signature must still be rejected.
    tampered = cookie_val[:-1] + ("A" if cookie_val[-1] != "A" else "B")
    tc_bad = TestClient(app_b, base_url="http://localhost:8000")
    tc_bad.cookies.set("vk_session", tampered)
    assert tc_bad.get("/api/customers").status_code == 401

    # When not running in serverless stateless mode, unknown cookies stay rejected.
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("STATELESS_SESSIONS", raising=False)
    db_c = str(tmp_path / "container_c.db")
    monkeypatch.setenv("DB_PATH", db_c)
    init_db(db_c)
    tc_c = TestClient(create_app(), base_url="http://localhost:8000")
    tc_c.cookies.set("vk_session", cookie_val)
    assert tc_c.get("/api/customers").status_code == 401
