"""Tamper-evident append-only audit log, hash chain verification, and signed checkpoints."""

import hashlib
import hmac
import json
import sqlite3
from typing import Any

from app.config import get_audit_signing_secret
from app.security import utc_iso

_AUDIT_HONEST_NOTE = (
    "Hash-chained events and HMAC-signed checkpoints detect unauthorized database edits, "
    "but cannot prevent a host administrator with direct filesystem/key access from rewriting both database and keys."
)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _compute_event_hash(
    *,
    shop_id: int,
    seq: int,
    actor_user_id: int | None,
    actor_username: str,
    actor_role: str,
    action_type: str,
    module: str,
    record_id: str | None,
    previous_value_json: str | None,
    new_value_json: str | None,
    reason: str | None,
    source: str,
    auth_context_json: str | None,
    client_request_id: str | None,
    created_at: str,
    prev_hash: str,
) -> str:
    payload = _canonical_json(
        {
            "shop_id": shop_id,
            "seq": seq,
            "actor_user_id": actor_user_id,
            "actor_username": actor_username,
            "actor_role": actor_role,
            "action_type": action_type,
            "module": module,
            "record_id": record_id,
            "previous_value_json": previous_value_json,
            "new_value_json": new_value_json,
            "reason": reason,
            "source": source,
            "auth_context_json": auth_context_json,
            "client_request_id": client_request_id,
            "created_at": created_at,
            "prev_hash": prev_hash,
        }
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sign_checkpoint_payload(*, shop_id: int, through_seq: int, head_hash: str, created_at: str) -> str:
    msg = _canonical_json(
        {
            "shop_id": shop_id,
            "through_seq": through_seq,
            "head_hash": head_hash,
            "created_at": created_at,
        }
    ).encode("utf-8")
    return hmac.new(get_audit_signing_secret(), msg, hashlib.sha256).hexdigest()


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any) -> Any:
        if raw is None:
            return None
        try:
            return json.loads(str(raw))
        except ValueError:
            return raw

    return {
        "id": int(row["id"]),
        "shop_id": int(row["shop_id"]),
        "seq": int(row["seq"]),
        "actor_user_id": int(row["actor_user_id"]) if row["actor_user_id"] is not None else None,
        "actor_username": str(row["actor_username"]),
        "actor_role": str(row["actor_role"]),
        "action_type": str(row["action_type"]),
        "module": str(row["module"]),
        "record_id": row["record_id"],
        "previous_value": _loads(row["previous_value_json"]),
        "new_value": _loads(row["new_value_json"]),
        "reason": row["reason"],
        "source": str(row["source"]),
        "auth_context": _loads(row["auth_context_json"]),
        "client_request_id": row["client_request_id"],
        "created_at": str(row["created_at"]),
        "prev_hash": str(row["prev_hash"]),
        "event_hash": str(row["event_hash"]),
    }


def append_audit_event(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    actor_user_id: int | None,
    actor_username: str,
    actor_role: str,
    action_type: str,
    module: str,
    record_id: str | int | None = None,
    previous_value: Any = None,
    new_value: Any = None,
    reason: str | None = None,
    source: str = "manual",
    auth_context: dict[str, Any] | None = None,
    client_request_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Append an immutable hash-chained audit event scoped to `shop_id`."""
    tail = conn.execute(
        "SELECT seq, event_hash FROM audit_events WHERE shop_id = ? ORDER BY seq DESC LIMIT 1",
        (shop_id,),
    ).fetchone()
    next_seq = (int(tail["seq"]) + 1) if tail is not None else 1
    prev_hash = str(tail["event_hash"]) if tail is not None else "GENESIS"

    ts = created_at or utc_iso()
    rec_id_str = str(record_id) if record_id is not None else None
    prev_json = _canonical_json(previous_value) if previous_value is not None else None
    new_json = _canonical_json(new_value) if new_value is not None else None
    auth_json = _canonical_json(auth_context) if auth_context is not None else None
    norm_source = source if source in {"voice", "typed", "manual"} else "manual"

    ev_hash = _compute_event_hash(
        shop_id=shop_id,
        seq=next_seq,
        actor_user_id=actor_user_id,
        actor_username=actor_username or "",
        actor_role=actor_role or "owner",
        action_type=action_type,
        module=module,
        record_id=rec_id_str,
        previous_value_json=prev_json,
        new_value_json=new_json,
        reason=reason,
        source=norm_source,
        auth_context_json=auth_json,
        client_request_id=client_request_id,
        created_at=ts,
        prev_hash=prev_hash,
    )

    cur = conn.execute(
        """
        INSERT INTO audit_events (
            shop_id, seq, actor_user_id, actor_username, actor_role,
            action_type, module, record_id, previous_value_json, new_value_json,
            reason, source, auth_context_json, client_request_id, created_at,
            prev_hash, event_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shop_id,
            next_seq,
            actor_user_id,
            actor_username or "",
            actor_role or "owner",
            action_type,
            module,
            rec_id_str,
            prev_json,
            new_json,
            reason,
            norm_source,
            auth_json,
            client_request_id,
            ts,
            prev_hash,
            ev_hash,
        ),
    )
    row = conn.execute(
        "SELECT * FROM audit_events WHERE id = ?",
        (int(cur.lastrowid),),
    ).fetchone()
    return _row_to_event(row)


def create_signed_checkpoint(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    actor_user_id: int | None,
) -> dict[str, Any]:
    """Create an HMAC-SHA256 signed checkpoint covering the current audit chain head."""
    tail = conn.execute(
        "SELECT seq, event_hash FROM audit_events WHERE shop_id = ? ORDER BY seq DESC LIMIT 1",
        (shop_id,),
    ).fetchone()
    through_seq = int(tail["seq"]) if tail is not None else 0
    head_hash = str(tail["event_hash"]) if tail is not None else "GENESIS"
    ts = utc_iso()
    sig = _sign_checkpoint_payload(
        shop_id=shop_id,
        through_seq=through_seq,
        head_hash=head_hash,
        created_at=ts,
    )
    cur = conn.execute(
        """
        INSERT INTO audit_checkpoints (
            shop_id, through_seq, head_hash, signature, created_by_user_id, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (shop_id, through_seq, head_hash, sig, actor_user_id, ts),
    )
    return {
        "id": int(cur.lastrowid),
        "shop_id": shop_id,
        "through_seq": through_seq,
        "head_hash": head_hash,
        "signature": sig,
        "created_at": ts,
    }


def verify_audit_chain(conn: sqlite3.Connection, *, shop_id: int) -> dict[str, Any]:
    """Verify hash-chain continuity and latest signed checkpoint for `shop_id`."""
    rows = conn.execute(
        "SELECT * FROM audit_events WHERE shop_id = ? ORDER BY seq ASC",
        (shop_id,),
    ).fetchall()

    expected_prev = "GENESIS"
    expected_seq = 1
    broken_at_seq: int | None = None
    verified_through_seq = 0
    head_hash = "GENESIS"

    for row in rows:
        seq = int(row["seq"])
        if seq != expected_seq or str(row["prev_hash"]) != expected_prev:
            broken_at_seq = seq
            break
        recomputed = _compute_event_hash(
            shop_id=int(row["shop_id"]),
            seq=seq,
            actor_user_id=int(row["actor_user_id"]) if row["actor_user_id"] is not None else None,
            actor_username=str(row["actor_username"]),
            actor_role=str(row["actor_role"]),
            action_type=str(row["action_type"]),
            module=str(row["module"]),
            record_id=row["record_id"],
            previous_value_json=row["previous_value_json"],
            new_value_json=row["new_value_json"],
            reason=row["reason"],
            source=str(row["source"]),
            auth_context_json=row["auth_context_json"],
            client_request_id=row["client_request_id"],
            created_at=str(row["created_at"]),
            prev_hash=str(row["prev_hash"]),
        )
        if not hmac.compare_digest(recomputed, str(row["event_hash"])):
            broken_at_seq = seq
            break
        verified_through_seq = seq
        expected_prev = recomputed
        head_hash = recomputed
        expected_seq += 1

    chain_valid = broken_at_seq is None

    ckpt_row = conn.execute(
        "SELECT * FROM audit_checkpoints WHERE shop_id = ? ORDER BY id DESC LIMIT 1",
        (shop_id,),
    ).fetchone()
    latest_checkpoint: dict[str, Any] | None = None
    checkpoint_valid = True
    if ckpt_row is not None:
        c_seq = int(ckpt_row["through_seq"])
        c_hash = str(ckpt_row["head_hash"])
        c_ts = str(ckpt_row["created_at"])
        expected_sig = _sign_checkpoint_payload(
            shop_id=shop_id,
            through_seq=c_seq,
            head_hash=c_hash,
            created_at=c_ts,
        )
        sig_ok = hmac.compare_digest(expected_sig, str(ckpt_row["signature"]))
        link_ok = True
        if c_seq > 0:
            ev_at_seq = conn.execute(
                "SELECT event_hash FROM audit_events WHERE shop_id = ? AND seq = ?",
                (shop_id, c_seq),
            ).fetchone()
            link_ok = ev_at_seq is not None and hmac.compare_digest(
                str(ev_at_seq["event_hash"]), c_hash
            )
        checkpoint_valid = bool(sig_ok and link_ok)
        latest_checkpoint = {
            "id": int(ckpt_row["id"]),
            "through_seq": c_seq,
            "head_hash": c_hash,
            "created_at": c_ts,
            "valid": checkpoint_valid,
        }

    return {
        "valid": bool(chain_valid and checkpoint_valid),
        "chain_valid": chain_valid,
        "checkpoint_valid": checkpoint_valid,
        "total_events": len(rows),
        "verified_through_seq": verified_through_seq,
        "broken_at_seq": broken_at_seq,
        "head_hash": head_hash,
        "latest_checkpoint": latest_checkpoint,
        "scope_note": _AUDIT_HONEST_NOTE,
    }


def list_audit_events(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    module: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List append-only audit events for `shop_id` newest-first."""
    if module and module != "all":
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE shop_id = ? AND module = ? ORDER BY seq DESC LIMIT ?",
            (shop_id, module, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM audit_events WHERE shop_id = ? ORDER BY seq DESC LIMIT ?",
            (shop_id, limit),
        ).fetchall()
    return {
        "events": [_row_to_event(r) for r in rows],
        "total": len(rows),
    }


def add_security_notification(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    category: str,
    title_key: str,
    params: dict[str, Any] | None = None,
    actor_username: str = "",
) -> dict[str, Any]:
    """Persist an owner-facing security notification scoped to `shop_id`."""
    ts = utc_iso()
    params_str = _canonical_json(params or {})
    cur = conn.execute(
        """
        INSERT INTO security_notifications (
            shop_id, category, title_key, params_json, actor_username, is_read, created_at
        )
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (shop_id, category, title_key, params_str, actor_username, ts),
    )
    return {
        "id": int(cur.lastrowid),
        "category": category,
        "title_key": title_key,
        "params": params or {},
        "actor_username": actor_username,
        "is_read": False,
        "created_at": ts,
    }


def list_security_notifications(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    limit: int = 30,
) -> dict[str, Any]:
    """List recent security notifications and unread count for `shop_id`."""
    rows = conn.execute(
        "SELECT * FROM security_notifications WHERE shop_id = ? ORDER BY id DESC LIMIT ?",
        (shop_id, limit),
    ).fetchall()
    unread_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM security_notifications WHERE shop_id = ? AND is_read = 0",
        (shop_id,),
    ).fetchone()
    items = []
    for r in rows:
        try:
            params = json.loads(str(r["params_json"]))
        except ValueError:
            params = {}
        items.append(
            {
                "id": int(r["id"]),
                "category": str(r["category"]),
                "title_key": str(r["title_key"]),
                "params": params,
                "actor_username": str(r["actor_username"]),
                "is_read": bool(r["is_read"]),
                "created_at": str(r["created_at"]),
            }
        )
    return {
        "notifications": items,
        "unread_count": int(unread_row["cnt"]) if unread_row else 0,
    }


def mark_notification_read(
    conn: sqlite3.Connection,
    *,
    shop_id: int,
    notification_id: int,
) -> bool:
    """Mark a single notification in `shop_id` as read."""
    cur = conn.execute(
        "UPDATE security_notifications SET is_read = 1 WHERE id = ? AND shop_id = ?",
        (notification_id, shop_id),
    )
    return cur.rowcount > 0


def count_unread_notifications(conn: sqlite3.Connection, shop_id: int) -> int:
    """Return unread security notification count for `shop_id`."""
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM security_notifications WHERE shop_id = ? AND is_read = 0",
        (shop_id,),
    ).fetchone()
    return int(row["cnt"]) if row else 0
