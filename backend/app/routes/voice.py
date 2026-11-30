"""Route handler for POST /api/voice/interpret."""

import logging
import sqlite3
from typing import Any

from app.db import get_db
from app.nlu.names import (
    CustomerCandidate,
    NameMatchResult,
    anchor_known_customer,
)
from app.nlu.normalize import normalize_text
from app.nlu.parser import (
    extract_wake_word,
    has_recognised_vocabulary,
    parse_utterance_multilang,
)
from app.schemas import (
    CustomerCandidateOut,
    CustomerMatchOut,
    SlotsOut,
    VoiceInterpretRequest,
    VoiceInterpretResponse,
)
from app.services.customers import list_customer_candidates
from app.services.ledger import (
    get_customer_balance,
    get_customer_last_entry_at,
    get_customer_ledger,
    get_latest_active_entry,
    get_today_summary,
    list_customers_with_balances,
)
from fastapi import APIRouter

logger = logging.getLogger("voice-khata")
router = APIRouter(prefix="/api/voice", tags=["voice"])


def resolve_spoken_customer(
    conn: sqlite3.Connection,
    name_str: str | None,
    confidence: float,
    *,
    leftover_tokens: tuple[str, ...] = (),
    candidates: list[CustomerCandidate] | None = None,
) -> tuple[NameMatchResult, str | None, float]:
    """Anchor on any leftover token or adjacent pair matching a known customer (STEP 2).

    - If a single token or adjacent pair exactly matches one known customer's phonetic key,
      uses that customer and sets `name_str` to the matched span, discarding all other
      leftover unknown tokens.
    - If several customers match, keeps `'near'` and lists them.
    - Only if nothing matches a known customer's exact phonetic key, falls back to joining
      the leftovers as a new/near name.
    """
    cust_candidates = (
        candidates if candidates is not None else list_customer_candidates(conn)
    )
    if not name_str and not leftover_tokens:
        return NameMatchResult(status="none"), None, confidence

    match, anchored_name = anchor_known_customer(
        list(leftover_tokens), name_str, cust_candidates
    )
    tokens_count = len(leftover_tokens) if leftover_tokens else len((name_str or "").split())
    if (
        match.status == "existing"
        and anchored_name
        and tokens_count >= 2
        and len(anchored_name.split()) < tokens_count
    ):
        confidence = round(max(0.0, confidence - 0.1), 2)
    return match, anchored_name, confidence


@router.post("/interpret", response_model=VoiceInterpretResponse)
def interpret_voice(payload: VoiceInterpretRequest) -> VoiceInterpretResponse:
    """Interpret spoken text (and alternatives) into an intent, slots, and customer match."""
    pending_dict = payload.pending.model_dump() if payload.pending else None
    valid_alts = [a[:300] for a in payload.alternatives if a and a.strip()]

    effective_text = payload.text
    effective_alts = valid_alts
    wake_flag: bool | None = None
    remaining_out: str | None = None

    if payload.gate == "wake_required":
        all_inputs = [payload.text, *valid_alts]
        stripped_matches: list[str] = []
        any_wake = False
        for candidate_str in all_inputs:
            matched, rem = extract_wake_word(candidate_str)
            if matched:
                any_wake = True
                stripped_matches.append(rem)

        if not any_wake:
            return VoiceInterpretResponse(
                intent="UNKNOWN",
                slots=SlotsOut(),
                missing=[],
                customer=CustomerMatchOut(status="none"),
                result=None,
                confidence=0.0,
                normalized_text=normalize_text(payload.text),
                detected_language=payload.language,
                wake=False,
                remaining_text="",
                has_recognised_word=False,
            )

        wake_flag = True
        non_empty_rem = [r for r in stripped_matches if r]
        if not non_empty_rem:
            return VoiceInterpretResponse(
                intent="UNKNOWN",
                slots=SlotsOut(),
                missing=[],
                customer=CustomerMatchOut(status="none"),
                result=None,
                confidence=1.0,
                normalized_text=normalize_text(payload.text),
                detected_language=payload.language,
                wake=True,
                remaining_text="",
                has_recognised_word=False,
            )

        effective_text = non_empty_rem[0]
        effective_alts = non_empty_rem[1:]
        remaining_out = effective_text

    with get_db() as conn:
        cust_candidates = list_customer_candidates(conn)
        known_keys = {c.phonetic_key for c in cust_candidates if c.phonetic_key}

        parsed, detected_lang = parse_utterance_multilang(
            text=effective_text,
            language=payload.language,
            languages_to_try=(
                list(payload.languages_to_try) if payload.languages_to_try else None
            ),
            expecting=payload.expecting,
            alternatives=effective_alts,
            pending=pending_dict,
            known_customer_keys=known_keys,
        )

        intent = parsed.intent
        missing = list(parsed.missing)
        spoken_name = parsed.slots.get("name")
        name_str = str(spoken_name) if spoken_name is not None else None
        amount_val = parsed.slots.get("amount")
        amount_int = int(amount_val) if amount_val is not None else None
        type_val = parsed.slots.get("type")
        type_str = str(type_val) if type_val in ("credit", "payment") else None
        index_val = parsed.slots.get("index")
        index_int = int(index_val) if index_val is not None else None
        lang_val = parsed.slots.get("language")
        lang_str = str(lang_val) if lang_val in ("en-IN", "hi-IN", "ta-IN") else None
        confidence = parsed.confidence

        if (
            intent == "UNKNOWN"
            and payload.expecting == "command"
            and (parsed.candidate_name or parsed.leftover_tokens)
        ):
            cand_match, resolved_name, cand_conf = resolve_spoken_customer(
                conn,
                parsed.candidate_name,
                0.65,
                leftover_tokens=parsed.leftover_tokens,
                candidates=cust_candidates,
            )
            if cand_match.status in ("existing", "near"):
                intent = "ADD_PENDING"
                match = cand_match
                name_str = resolved_name
                missing = ["type", "amount"]
                confidence = cand_conf
            else:
                match = NameMatchResult(status="none")
                name_str = None
                confidence = 0.0
        else:
            match, name_str, confidence = resolve_spoken_customer(
                conn,
                name_str,
                confidence,
                leftover_tokens=parsed.leftover_tokens if name_str else (),
                candidates=cust_candidates,
            )

        logger.info(
            "Interpreted utterance: text=%r intent=%s confidence=%.2f",
            parsed.normalized_text,
            intent,
            confidence,
        )

        candidates_out = [
            CustomerCandidateOut(
                id=c.customer_id,
                display_name=c.display_name,
                balance=get_customer_balance(conn, c.customer_id),
            )
            for c in match.candidates
        ]

        customer_out = CustomerMatchOut(
            status=match.status,  # type: ignore[arg-type]
            id=match.customer_id,
            display_name=match.display_name or (name_str if match.status == "new" else None),
            candidates=candidates_out,
        )

        result: dict[str, Any] | None = None
        if intent == "QUERY_BALANCE":
            if match.status == "existing" and match.customer_id is not None:
                result = {
                    "customer_id": match.customer_id,
                    "display_name": match.display_name,
                    "balance": get_customer_balance(conn, match.customer_id),
                    "last_entry_at": get_customer_last_entry_at(conn, match.customer_id),
                }
            elif candidates_out:
                result = {
                    "candidates": [c.model_dump() for c in candidates_out],
                }
        elif intent == "SHOW_CUSTOMER":
            if match.status == "existing" and match.customer_id is not None:
                detail = get_customer_ledger(conn, match.customer_id)
                if detail is not None:
                    entries_list = detail.get("entries", [])
                    result = {
                        "customer_id": detail["id"],
                        "display_name": detail["display_name"],
                        "balance": detail["balance"],
                        "entries": entries_list,
                        "last_entries": list(reversed(entries_list[-3:])),
                    }
            elif candidates_out:
                result = {
                    "candidates": [c.model_dump() for c in candidates_out],
                }
        elif intent == "QUERY_TOP_OWED":
            listing = list_customers_with_balances(conn)
            top_three = [c for c in listing["customers"] if c["balance"] > 0][:3]
            result = {
                "customers": [
                    {
                        "id": c["id"],
                        "display_name": c["display_name"],
                        "balance": c["balance"],
                    }
                    for c in top_three
                ]
            }
        elif intent == "QUERY_TOTAL_OWED":
            listing = list_customers_with_balances(conn)
            result = {
                "total_baaki": listing["total_baaki"],
                "customers": len(listing["customers"]),
            }
        elif intent == "QUERY_TODAY":
            result = get_today_summary(conn)
        elif intent == "UNDO":
            result = {"entry": get_latest_active_entry(conn)}

        recognised_vocab = (
            intent != "UNKNOWN"
            or match.status in ("existing", "near")
            or has_recognised_vocabulary(effective_text, detected_lang)
            or has_recognised_vocabulary(effective_text, payload.language)
            or any(has_recognised_vocabulary(a, detected_lang) for a in effective_alts)
        )

    return VoiceInterpretResponse(
        intent=intent,  # type: ignore[arg-type]
        slots=SlotsOut(
            type=type_str,  # type: ignore[arg-type]
            amount=amount_int,
            name=name_str,
            index=index_int,
            language=lang_str,  # type: ignore[arg-type]
        ),
        missing=missing,
        customer=customer_out,
        result=result,
        confidence=confidence,
        normalized_text=parsed.normalized_text,
        detected_language=detected_lang,  # type: ignore[arg-type]
        wake=wake_flag,
        remaining_text=remaining_out,
        has_recognised_word=recognised_vocab,
        trailing_confirm=parsed.trailing_confirm,
        trailing_large_confirm=parsed.trailing_large_confirm,
    )
