"""Route handler for POST /api/voice/interpret."""

import json
import logging
import sqlite3
from typing import Any

from app.config import get_max_voice_audio_bytes
from app.db import get_db
from app.errors import AppError
from app.languages import build_language_catalogue, get_nlu_supported_codes
from app.nlu.business_parser import parse_business_utterance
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
    CreateVocabularyTermRequest,
    CustomerCandidateOut,
    CustomerMatchOut,
    SlotsOut,
    VoiceInterpretRequest,
    VoiceInterpretResponse,
    VoiceSpeakRequest,
    VoiceTranscribeResponse,
)
from app.security import (
    AuthContext,
    api_rate_limiter,
    require_auth,
    require_csrf,
    require_write_access,
)
from app.services.customers import list_customer_candidates
from app.services.deliveries import list_deliveries
from app.services.intelligence import get_business_overview
from app.services.inventory import (
    convert_to_base_quantity,
    list_inventory,
    normalize_unit,
    resolve_inventory_item,
)
from app.services.ledger import (
    get_customer_balance,
    get_customer_last_entry_at,
    get_customer_ledger,
    get_latest_active_entry,
    get_today_summary,
    list_customers_with_balances,
)
from app.services.lost_sales import get_lost_sales_intelligence
from app.services.promises import find_matching_open_commitments, list_commitments
from app.services.voice import (
    add_shop_vocabulary_term,
    collect_shop_keyterms,
    delete_shop_vocabulary_term,
    get_voice_provider_status,
    list_shop_vocabulary,
    open_tts_stream,
    transcribe_audio,
)
from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

logger = logging.getLogger("voice-khata")
router = APIRouter(prefix="/api/voice", tags=["voice"])
public_languages_router = APIRouter(tags=["languages"])


@public_languages_router.get("/api/languages")
def get_languages_catalogue() -> dict[str, Any]:
    """Return the safe, secret-free enabled language and capability catalogue."""
    return {
        "languages": build_language_catalogue(),
        "providers": get_voice_provider_status(),
    }


def resolve_spoken_customer(
    conn: sqlite3.Connection,
    name_str: str | None,
    confidence: float,
    *,
    shop_id: int,
    leftover_tokens: tuple[str, ...] = (),
    candidates: list[CustomerCandidate] | None = None,
) -> tuple[NameMatchResult, str | None, float]:
    """Anchor on any leftover token or adjacent pair matching a known customer."""
    cust_candidates = (
        candidates
        if candidates is not None
        else list_customer_candidates(conn, shop_id=shop_id)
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


@router.get("/providers")
def get_voice_providers(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """Return server-side STT/TTS provider availability without exposing credentials."""
    del auth
    return {
        "providers": get_voice_provider_status(),
        "languages": build_language_catalogue(),
    }


@router.get("/vocabulary")
def get_vocabulary(auth: AuthContext = Depends(require_auth)) -> dict[str, Any]:
    """List shop-specific vocabulary terms and supported/planned Indian languages."""
    with get_db() as conn:
        terms = list_shop_vocabulary(conn, auth.shop_id)
    return {"terms": terms, "languages": build_language_catalogue()}


@router.post("/vocabulary")
def post_vocabulary(
    payload: CreateVocabularyTermRequest,
    auth: AuthContext = Depends(require_write_access),
) -> JSONResponse:
    """Add a shop-specific product, brand, supplier, unit, or accounting term."""
    with get_db() as conn:
        try:
            item, created = add_shop_vocabulary_term(
                conn,
                shop_id=auth.shop_id,
                term=payload.term,
                category=payload.category,
                language=payload.language,
            )
        except ValueError as exc:
            raise AppError(status_code=400, code="invalid_vocabulary_term", message=str(exc)) from exc
    return JSONResponse(status_code=201 if created else 200, content={"term": item})


@router.delete("/vocabulary/{term_id}")
def delete_vocabulary(
    term_id: int,
    auth: AuthContext = Depends(require_write_access),
) -> dict[str, Any]:
    """Delete a custom vocabulary term from the authenticated shop."""
    with get_db() as conn:
        deleted = delete_shop_vocabulary_term(conn, shop_id=auth.shop_id, term_id=term_id)
        if not deleted:
            raise AppError(
                status_code=404,
                code="vocabulary_not_found",
                message=f"Vocabulary term {term_id} not found.",
            )
    return {"deleted": True, "id": term_id}


@router.post("/transcribe", response_model=VoiceTranscribeResponse)
async def post_transcribe_voice(
    file: UploadFile = File(...),
    language: str = Form(default="en-IN"),
    mode: str | None = Form(default=None),
    duration_seconds: float | None = Form(default=None),
    client_request_id: str | None = Form(default=None),
    audio_diagnostics: str | None = Form(default=None),
    auth: AuthContext = Depends(require_csrf),
) -> VoiceTranscribeResponse:
    """Upload a short voice recording to Sarvam Saaras v4 STT on the authenticated user's behalf."""
    allowed, retry_after = api_rate_limiter.check_and_record(
        f"voice-stt:shop:{auth.shop_id}", limit=60, window_seconds=60
    )
    if not allowed:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Rate limit exceeded. Try again in {retry_after} seconds.",
        )

    max_bytes = get_max_voice_audio_bytes()
    try:
        audio_bytes = await file.read(max_bytes + 1)
    finally:
        await file.close()

    with get_db() as conn:
        keyterms = collect_shop_keyterms(conn, auth.shop_id)

    parsed_diag: dict[str, Any] | None = None
    if audio_diagnostics and len(audio_diagnostics) <= 1024:
        try:
            raw_d = json.loads(audio_diagnostics)
            if isinstance(raw_d, dict):
                allowed_diag_keys = (
                    "avgRms",
                    "peakAmplitude",
                    "silenceRatio",
                    "clippingRatio",
                    "snrEstimateDb",
                    "sampleRate",
                )
                parsed_diag = {
                    k: float(raw_d[k])
                    for k in allowed_diag_keys
                    if isinstance(raw_d.get(k), (int, float))
                }
        except ValueError:
            parsed_diag = None

    result = await transcribe_audio(
        audio_bytes=audio_bytes,
        content_type=file.content_type,
        filename=file.filename,
        language=language,
        mode=mode,
        keyterms=keyterms,
        shop_id=auth.shop_id,
        client_request_id=client_request_id,
        reported_duration=duration_seconds,
        audio_diagnostics=parsed_diag,
    )
    return VoiceTranscribeResponse(**result)


@router.post("/speak")
async def post_speak_voice(
    payload: VoiceSpeakRequest,
    auth: AuthContext = Depends(require_csrf),
) -> StreamingResponse:
    """Stream synthesized confirmation audio via configured TTS provider (Sarvam or ElevenLabs)."""
    allowed, retry_after = api_rate_limiter.check_and_record(
        f"voice-tts:shop:{auth.shop_id}", limit=90, window_seconds=60
    )
    if not allowed:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Rate limit exceeded. Try again in {retry_after} seconds.",
        )

    audio_stream, meta = await open_tts_stream(
        text=payload.text,
        language=payload.language,
        context=payload.context,
        shop_id=auth.shop_id,
        provider=payload.provider,
        speaker=payload.speaker,
    )
    return StreamingResponse(
        audio_stream,
        media_type=str(meta.get("media_type") or "audio/mpeg"),
        headers={
            "Cache-Control": "no-store",
            "X-Voice-Provider": str(meta.get("provider") or ""),
            "X-Voice-Model": str(meta.get("model_id") or ""),
            "X-Voice-Speaker": str(meta.get("speaker") or ""),
        },
    )


@router.post("/interpret", response_model=VoiceInterpretResponse)
def interpret_voice(
    payload: VoiceInterpretRequest,
    auth: AuthContext = Depends(require_csrf),
) -> VoiceInterpretResponse:
    """Interpret spoken text into an intent, slots, and shop-scoped match."""
    allowed, retry_after = api_rate_limiter.check_and_record(
        f"voice:shop:{auth.shop_id}", limit=120, window_seconds=60
    )
    if not allowed:
        raise AppError(
            status_code=429,
            code="rate_limited",
            message=f"Rate limit exceeded. Try again in {retry_after} seconds.",
        )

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
        if payload.expecting == "command":
            biz = parse_business_utterance(effective_text, language=payload.language)
            if biz is None:
                for alt in effective_alts:
                    biz = parse_business_utterance(alt, language=payload.language)
                    if biz is not None:
                        break
            if biz is not None:
                biz_result: dict[str, Any] | None = None
                if biz.intent == "QUERY_PROMISES":
                    pdata = list_commitments(
                        conn,
                        shop_id=auth.shop_id,
                        status=biz.data.get("status") or "open",
                        party_name=biz.data.get("party_name"),
                    )
                    biz_result = {
                        "commitments": pdata["commitments"][:10],
                        "counts": pdata["counts"],
                        "party_name": biz.data.get("party_name"),
                    }
                elif biz.intent == "UPDATE_PROMISE":
                    matches = find_matching_open_commitments(
                        conn,
                        shop_id=auth.shop_id,
                        party_name=biz.data.get("party_name"),
                        item_name=biz.data.get("item_name"),
                    )
                    biz_result = {"matches": matches}
                elif biz.intent == "QUERY_LOST_SALES":
                    biz_result = get_lost_sales_intelligence(
                        conn,
                        shop_id=auth.shop_id,
                        period=biz.data.get("period") or "30d",
                    )
                elif biz.intent == "QUERY_DELIVERIES":
                    ddata = list_deliveries(conn, shop_id=auth.shop_id, limit=10)
                    biz_result = {
                        "deliveries": ddata["deliveries"],
                        "discrepancy_count": ddata["discrepancy_count"],
                    }
                elif biz.intent == "QUERY_ATTENTION":
                    biz_result = get_business_overview(conn, shop_id=auth.shop_id)
                elif biz.intent == "INVENTORY_CREATE":
                    b = biz.data.get("brand")
                    p = biz.data.get("product_name") or ""
                    label = " ".join(part for part in (b, p) if part).strip()
                    pkg = biz.data.get("package_size")
                    unit = str(biz.data.get("base_unit") or "packet")
                    init_q = float(biz.data.get("initial_quantity") or 0.0)
                    unit_pl = f"{unit}s" if init_q != 1 and not unit.endswith("s") else unit
                    pkg_part = f", {pkg} {unit}s" if pkg else f", {unit}s"
                    biz.data["parchi_summary"] = (
                        f"{label}{pkg_part}, {init_q:g} {unit_pl} in stock. Should I save this?"
                    )
                elif biz.intent in {"INVENTORY_RECEIVE", "INVENTORY_SELL"}:
                    q_item = str(biz.data.get("item_query") or "").strip()
                    if not q_item:
                        all_inv = list_inventory(conn, shop_id=auth.shop_id).get("items", [])
                        if all_inv:
                            match_status = "ambiguous"
                            matched_item = None
                            cands = all_inv[:5]
                        else:
                            match_status = "none"
                            matched_item = None
                            cands = []
                    else:
                        match_status, matched_item, cands = resolve_inventory_item(
                            conn, auth.shop_id, q_item
                        )
                    biz.data["item_status"] = match_status
                    if match_status == "none":
                        biz.missing = ["item_not_found"]
                    elif match_status == "ambiguous":
                        biz.missing = ["item_disambiguation"]
                        biz.data["candidates"] = [
                            {
                                "id": c["id"],
                                "product_name": c["product_name"],
                                "brand": c["brand"],
                                "variant": c["variant"],
                                "current_quantity": c["current_quantity"],
                                "unit": c["unit"],
                            }
                            for c in cands
                        ]
                    elif matched_item is not None:
                        biz.data["item_id"] = matched_item["id"]
                        biz.data["matched_item"] = {
                            "id": matched_item["id"],
                            "product_name": matched_item["product_name"],
                            "brand": matched_item["brand"],
                            "variant": matched_item["variant"],
                            "base_unit": matched_item["base_unit"],
                            "current_quantity": matched_item["current_quantity"],
                            "unit": matched_item["unit"],
                        }
                        qty = float(biz.data.get("quantity") or 0.0)
                        req_unit = biz.data.get("unit") or matched_item["base_unit"]
                        exp_conv = biz.data.get("conversion_factor")
                        base_qty, factor, needs_conv = convert_to_base_quantity(
                            matched_item,
                            qty,
                            req_unit,
                            explicit_conversion=float(exp_conv) if exp_conv else None,
                        )
                        if needs_conv:
                            biz.missing = ["conversion_factor"]
                            biz.data["needs_conversion"] = True
                            biz.data["requested_unit"] = normalize_unit(req_unit)
                            biz.data["base_unit"] = matched_item["base_unit"]
                        else:
                            biz.data["needs_conversion"] = False
                            biz.data["converted_quantity"] = base_qty
                            biz.data["conversion_applied"] = factor
                            biz.data["base_unit"] = matched_item["base_unit"]
                            curr = float(matched_item["current_quantity"])
                            proj = (
                                round(curr + base_qty, 3)
                                if biz.intent == "INVENTORY_RECEIVE"
                                else round(curr - base_qty, 3)
                            )
                            biz.data["projected_quantity"] = proj
                elif biz.intent == "INVENTORY_QUERY":
                    q_item = str(biz.data.get("item_query") or "")
                    match_status, matched_item, cands = resolve_inventory_item(
                        conn, auth.shop_id, q_item
                    )
                    if match_status == "ambiguous":
                        biz.missing = ["item_disambiguation"]
                    elif match_status == "none":
                        biz.missing = ["item_not_found"]
                    biz_result = {
                        "status": match_status,
                        "item": matched_item,
                        "candidates": cands,
                        "item_query": q_item,
                    }
                elif biz.intent == "INVENTORY_LOW_STOCK":
                    biz_result = list_inventory(conn, shop_id=auth.shop_id, low_stock_only=True)

                logger.info(
                    "Interpreted utterance: shop_id=%s intent=%s confidence=%.2f text_len=%d",
                    auth.shop_id,
                    biz.intent,
                    biz.confidence,
                    len(effective_text),
                )

                return VoiceInterpretResponse(
                    intent=biz.intent,  # type: ignore[arg-type]
                    slots=SlotsOut(),
                    missing=biz.missing,
                    customer=CustomerMatchOut(status="none"),
                    result=biz_result,
                    confidence=biz.confidence,
                    normalized_text=normalize_text(effective_text),
                    detected_language=payload.language,
                    wake=wake_flag,
                    remaining_text=remaining_out,
                    has_recognised_word=True,
                    module_data=biz.data,
                )

        cust_candidates = list_customer_candidates(conn, shop_id=auth.shop_id)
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
        nlu_codes = set(get_nlu_supported_codes())
        lang_str = str(lang_val) if lang_val in nlu_codes else None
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
                shop_id=auth.shop_id,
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
                shop_id=auth.shop_id,
                leftover_tokens=parsed.leftover_tokens if name_str else (),
                candidates=cust_candidates,
            )

        logger.info(
            "Interpreted utterance: shop_id=%s intent=%s confidence=%.2f text_len=%d",
            auth.shop_id,
            intent,
            confidence,
            len(parsed.normalized_text),
        )

        candidates_out = [
            CustomerCandidateOut(
                id=c.customer_id,
                display_name=c.display_name,
                balance=get_customer_balance(conn, c.customer_id, shop_id=auth.shop_id),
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
                    "balance": get_customer_balance(
                        conn, match.customer_id, shop_id=auth.shop_id
                    ),
                    "last_entry_at": get_customer_last_entry_at(
                        conn, match.customer_id, shop_id=auth.shop_id
                    ),
                }
            elif candidates_out:
                result = {
                    "candidates": [c.model_dump() for c in candidates_out],
                }
        elif intent == "SHOW_CUSTOMER":
            if match.status == "existing" and match.customer_id is not None:
                detail = get_customer_ledger(
                    conn, match.customer_id, shop_id=auth.shop_id
                )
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
            listing = list_customers_with_balances(conn, shop_id=auth.shop_id)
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
            listing = list_customers_with_balances(conn, shop_id=auth.shop_id)
            result = {
                "total_baaki": listing["total_baaki"],
                "customers": len(listing["customers"]),
            }
        elif intent == "QUERY_TODAY":
            result = get_today_summary(conn, shop_id=auth.shop_id)
        elif intent == "UNDO":
            result = {"entry": get_latest_active_entry(conn, shop_id=auth.shop_id)}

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
