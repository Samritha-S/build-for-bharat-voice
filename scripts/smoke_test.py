"""End-to-end smoke test against running Voice Khata containers (stdlib only).

Checks:
1. GET /health
2. POST /api/demo/seed
3. POST /api/voice/interpret ("Ramesh ko 200 rupaye udhaar")
4. POST /api/entries (save confirmed entry + verify idempotency)
5. GET /api/customers/{id} (verify balance increased by 200)
6. POST /api/entries/{id}/void (undo entry)
7. GET /api/customers/{id} (verify balance restored)
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from typing import Any


def _request(
    base_url: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    url = f"{base_url.rstrip('/')}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} for {method} {url}: {raw}") from exc


def parse_args() -> argparse.Namespace:
    default_port = os.getenv("APP_PORT", "3000")
    default_url = os.getenv("BASE_URL", f"http://localhost:{default_port}")
    parser = argparse.ArgumentParser(description="Voice Khata end-to-end smoke test")
    parser.add_argument(
        "--base-url",
        default=default_url,
        help="Base URL of the running Voice Khata frontend/nginx service (default: http://localhost:3000 or APP_PORT)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    base_url = args.base_url
    print(f"Running Voice Khata smoke test against {base_url} ...")

    # 1. Health
    status, health = _request(base_url, "GET", "/health")
    assert status == 200 and health.get("status") == "ok", f"Health failed: {health}"
    print("[1/7] GET /health -> ok")

    # 2. Seed sample khata
    status, seed_res = _request(base_url, "POST", "/api/demo/seed")
    assert status == 200 and seed_res.get("customers", 0) >= 5, f"Seed failed: {seed_res}"
    print(f"[2/7] POST /api/demo/seed -> customers={seed_res['customers']}")

    # 3. Interpret an udhaar sentence
    status, interp = _request(
        base_url,
        "POST",
        "/api/voice/interpret",
        {
            "text": "Ramesh ko 200 rupaye udhaar",
            "language": "hi-IN",
            "expecting": "command",
        },
    )
    assert status == 200, f"Interpret failed: {interp}"
    assert interp["intent"] == "ADD_CREDIT", f"Unexpected intent: {interp}"
    assert interp["slots"]["amount"] == 200, f"Unexpected amount: {interp}"
    assert interp["customer"]["status"] == "existing", f"Expected existing Ramesh: {interp}"
    ramesh_id = interp["customer"]["id"]
    print(f"[3/7] POST /api/voice/interpret -> ADD_CREDIT for customer_id={ramesh_id} (₹200)")

    # Fetch Ramesh's starting balance before adding the entry
    _, before_cust = _request(base_url, "GET", f"/api/customers/{ramesh_id}")
    start_balance = int(before_cust["balance"])

    # 4. Save confirmed entry (and check idempotent retry)
    req_id = f"smoke-{uuid.uuid4()}"
    entry_payload = {
        "customer_id": ramesh_id,
        "customer_name": "Ramesh",
        "type": "credit",
        "amount": 200,
        "language": "hi-IN",
        "spoken_text": "Ramesh ko 200 rupaye udhaar",
        "client_request_id": req_id,
    }
    status_create, saved = _request(base_url, "POST", "/api/entries", entry_payload)
    assert status_create == 201, f"Expected 201 on create, got {status_create}: {saved}"
    entry_id = saved["entry"]["id"]

    status_dup, _ = _request(base_url, "POST", "/api/entries", entry_payload)
    assert status_dup == 200, f"Expected 200 on duplicate client_request_id, got {status_dup}"
    print(f"[4/7] POST /api/entries -> created entry_id={entry_id} (idempotency verified)")

    # 5. Check balance increased by 200
    _, after_save = _request(base_url, "GET", f"/api/customers/{ramesh_id}")
    assert int(after_save["balance"]) == start_balance + 200, (
        f"Expected balance {start_balance + 200}, got {after_save['balance']}"
    )
    print(f"[5/7] GET /api/customers/{ramesh_id} -> balance {start_balance} -> {after_save['balance']}")

    # 6. Void the entry
    status_void, voided = _request(base_url, "POST", f"/api/entries/{entry_id}/void")
    assert status_void == 200 and voided["entry"]["voided_at"] is not None
    print(f"[6/7] POST /api/entries/{entry_id}/void -> voided_at={voided['entry']['voided_at']}")

    # 7. Check balance restored
    _, after_void = _request(base_url, "GET", f"/api/customers/{ramesh_id}")
    assert int(after_void["balance"]) == start_balance, (
        f"Expected balance restored to {start_balance}, got {after_void['balance']}"
    )
    print(f"[7/7] GET /api/customers/{ramesh_id} -> balance restored to {after_void['balance']}")
    print("Smoke test PASSED.")


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, RuntimeError, urllib.error.URLError, OSError) as err:
        print(f"Smoke test FAILED: {err}", file=sys.stderr)
        sys.exit(1)
