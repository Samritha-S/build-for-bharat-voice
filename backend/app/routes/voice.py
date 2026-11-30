"""Route handler for POST /api/voice/interpret."""

import logging
from typing import Any

from app.db import get_db
from app.nlu.parser import parse_utterance
from app.schemas import (
    CustomerCandidateOut,
    CustomerMatchOut,
    SlotsOut,
    VoiceInterpretRequest,
    VoiceInterpretResponse,
)
from app.services.customers import match_spoken_customer
from app.services.ledger import (
    get_customer_balance,
    get_customer_last_entry_at,
    get_latest_active_entry,
    get_today_summary,
)
from fastapi import APIRouter

logger = logging.getLogger("voice-khata")
router = APIRouter(prefix="/api/voice", tags=["voice"])


@router.post("/interpret", response_model=VoiceInterpretResponse)
def interpret_voice(payload: VoiceInterpretRequest) -> VoiceInterpretResponse:
    """Interpret spoken text (and alternatives) into an intent, slots, and customer match."""
    pending_dict = payload.pending.model_dump() if payload.pending else None
    valid_alts = [a[:300] for a in payload.alternatives if a and a.strip()]

    parsed = parse_utterance(
        text=payload.text,
        language=payload.language,
        expecting=payload.expecting,
        alternatives=valid_alts,
        pending=pending_dict,
    )

    logger.info(
        "Interpreted utterance: text=%r intent=%s confidence=%.2f",
        parsed.normalized_text,
        parsed.intent,
        parsed.confidence,
    )

    spoken_name = parsed.slots.get("name")
    name_str = str(spoken_name) if spoken_name is not None else None
    amount_val = parsed.slots.get("amount")
    amount_int = int(amount_val) if amount_val is not None else None
    type_val = parsed.slots.get("type")
    type_str = str(type_val) if type_val in ("credit", "payment") else None

    with get_db() as conn:
        match = match_spoken_customer(conn, name_str)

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
        if parsed.intent == "QUERY_BALANCE":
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
        elif parsed.intent == "QUERY_TODAY":
            result = get_today_summary(conn)
        elif parsed.intent == "UNDO":
            result = {"entry": get_latest_active_entry(conn)}

    return VoiceInterpretResponse(
        intent=parsed.intent,  # type: ignore[arg-type]
        slots=SlotsOut(type=type_str, amount=amount_int, name=name_str),  # type: ignore[arg-type]
        missing=parsed.missing,
        customer=customer_out,
        result=result,
        confidence=parsed.confidence,
        normalized_text=parsed.normalized_text,
    )
