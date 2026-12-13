"""Pydantic request and response schemas with input validation limits (design.md 5 & 10)."""

from typing import Annotated, Any, Literal

from app.languages import validate_khata_language, validate_stt_language
from pydantic import AfterValidator, BaseModel, Field, model_serializer

LanguageCode = Annotated[str, AfterValidator(validate_khata_language)]
SttLanguageCode = Annotated[str, AfterValidator(validate_stt_language)]
EntryType = Literal["credit", "payment"]
ExpectingMode = Literal[
    "command",
    "confirm",
    "slot",
    "slot_type",
    "slot_amount",
    "slot_name",
    "choose",
    "large_confirm",
]
IntentType = Literal[
    "ADD_CREDIT",
    "ADD_PAYMENT",
    "ADD_PENDING",
    "QUERY_BALANCE",
    "QUERY_TODAY",
    "QUERY_TOP_OWED",
    "QUERY_TOTAL_OWED",
    "SHOW_CUSTOMER",
    "UNDO",
    "YES",
    "NO",
    "FILL_SLOT",
    "CORRECT",
    "CHOOSE",
    "CONFIRM_LARGE",
    "SWITCH_LANGUAGE",
    "STOP",
    "BACK",
    "ADD_PROMISE",
    "UPDATE_PROMISE",
    "QUERY_PROMISES",
    "ADD_LOST_SALE",
    "QUERY_LOST_SALES",
    "AUDIT_DELIVERY",
    "QUERY_DELIVERIES",
    "QUERY_ATTENTION",
    "INVENTORY_CREATE",
    "INVENTORY_RECEIVE",
    "INVENTORY_SELL",
    "INVENTORY_QUERY",
    "INVENTORY_LOW_STOCK",
    "UNKNOWN",
]


class PendingSlots(BaseModel):
    """Partly filled entry passed back when expecting is a slot mode."""

    type: EntryType | None = None
    amount: int | None = Field(default=None, ge=1, le=10_000_000)
    name: str | None = Field(default=None, max_length=60)


class VoiceInterpretRequest(BaseModel):
    """Request body for POST /api/voice/interpret."""

    text: str = Field(..., min_length=1, max_length=300)
    alternatives: list[str] = Field(default_factory=list, max_length=10)
    language: LanguageCode = "en-IN"
    languages_to_try: list[LanguageCode] | None = Field(default=None, max_length=4)
    expecting: ExpectingMode = "command"
    pending: PendingSlots | None = None
    gate: Literal["wake_required"] | None = None


class CustomerCandidateOut(BaseModel):
    """Candidate customer returned when status == 'near'."""

    id: int
    display_name: str
    balance: int = 0


class CustomerMatchOut(BaseModel):
    """Matched customer details in voice interpretation response."""

    status: Literal["existing", "near", "new", "none"]
    id: int | None = None
    display_name: str | None = None
    candidates: list[CustomerCandidateOut] = Field(default_factory=list)


class SlotsOut(BaseModel):
    """Extracted slots for an utterance."""

    type: EntryType | None = None
    amount: int | None = None
    name: str | None = None
    index: int | None = None
    language: LanguageCode | None = None

    @model_serializer
    def _serialize(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": self.type,
            "amount": self.amount,
            "name": self.name,
        }
        if self.index is not None:
            out["index"] = self.index
        if self.language is not None:
            out["language"] = self.language
        return out


class VoiceInterpretResponse(BaseModel):
    """Response body for POST /api/voice/interpret."""

    intent: IntentType
    slots: SlotsOut
    missing: list[str]
    customer: CustomerMatchOut
    result: dict[str, Any] | None = None
    confidence: float
    normalized_text: str
    detected_language: LanguageCode = "en-IN"
    wake: bool | None = None
    remaining_text: str | None = None
    has_recognised_word: bool = False
    trailing_confirm: bool = False
    trailing_large_confirm: bool = False
    module_data: dict[str, Any] | None = None


class VoiceTranscribeResponse(BaseModel):
    """Response body for POST /api/voice/transcribe."""

    transcript: str
    detected_language: SttLanguageCode
    language_confidence: float | None = None
    request_id: str = ""
    provider_status: str = "ok"
    provider: str = "sarvam"
    mode: str = "transcribe"
    model: str = "saaras:v4"
    latency_ms: int = 0
    deduplicated: bool = False
    fallback_used: bool = False
    fallback_reason: str | None = None


class VoiceSpeakRequest(BaseModel):
    """Request body for POST /api/voice/speak."""

    text: str = Field(..., min_length=1, max_length=400)
    language: LanguageCode = "en-IN"
    context: Literal["confirmation", "answer", "prompt", "greeting", "alert"] = "confirmation"
    provider: Literal["auto", "sarvam", "elevenlabs"] = "auto"
    speaker: str | None = Field(default=None, max_length=64)


InputSource = Literal["voice", "typed", "manual"]
VoiceAttributionState = Literal[
    "owner_voice_likely",
    "different_speaker_detected",
    "unable_to_determine",
    "voice_id_unavailable",
]


class CreateEntryRequest(BaseModel):
    """Request body for POST /api/entries."""

    customer_id: int | None = Field(default=None, ge=1)
    customer_name: str | None = Field(default=None, max_length=60)
    type: EntryType
    amount: int = Field(..., ge=1, le=10_000_000)
    language: LanguageCode = "en-IN"
    spoken_text: str | None = Field(default=None, max_length=300)
    item_note: str | None = Field(default=None, max_length=200)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: InputSource = "manual"
    voice_attribution: VoiceAttributionState = "voice_id_unavailable"
    expected_customer_balance: int | None = None
    force_resolve_conflict: bool = False


class CorrectEntryRequest(BaseModel):
    """Request body for POST /api/entries/{id}/correct."""

    amount: int = Field(..., ge=1, le=10_000_000)
    type: EntryType | None = None
    item_note: str | None = Field(default=None, max_length=200)
    reason: str = Field(..., min_length=3, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: InputSource = "manual"


class VoidEntryRequest(BaseModel):
    """Optional reason body for POST /api/entries/{id}/void."""

    reason: str | None = Field(default=None, max_length=300)


class TodaySummaryResponse(BaseModel):
    """Response body for GET /api/summary/today."""

    credit_total: int
    payment_total: int
    entries: int


CommitmentType = Literal[
    "product_delivery",
    "damaged_replacement",
    "missing_replacement",
    "monetary_adjustment",
    "refund",
    "outstanding_payment",
    "customer_repayment",
    "product_return",
    "other",
]

CommitmentStatus = Literal[
    "pending",
    "partially_fulfilled",
    "fulfilled",
    "overdue",
    "cancelled",
    "disputed",
]

PartyKind = Literal["supplier", "customer", "other"]

MissedSaleReason = Literal[
    "out_of_stock",
    "not_stocked",
    "brand_unavailable",
    "quantity_unavailable",
    "supplier_unavailable",
    "price_rejection",
    "other",
]


class CreateCommitmentRequest(BaseModel):
    """Request body for POST /api/promises."""

    party_name: str = Field(..., min_length=1, max_length=80)
    party_kind: PartyKind = "supplier"
    commitment_type: CommitmentType = "product_delivery"
    description: str = Field(..., min_length=1, max_length=300)
    item_name: str | None = Field(default=None, max_length=100)
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=30)
    amount: int | None = Field(default=None, ge=1, le=10_000_000)
    due_date: str | None = Field(default=None, max_length=20)
    due_condition: str | None = Field(default=None, max_length=100)
    source_delivery_id: int | None = Field(default=None, ge=1)
    source_delivery_item_id: int | None = Field(default=None, ge=1)
    original_transcript: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: InputSource = "manual"
    voice_attribution: VoiceAttributionState = "voice_id_unavailable"
    expected_customer_balance: int | None = None
    force_resolve_conflict: bool = False


class FulfilCommitmentRequest(BaseModel):
    """Request body for POST /api/promises/{id}/fulfil."""

    fulfilled_quantity_delta: float | None = Field(default=None, gt=0)
    fulfilled_amount_delta: int | None = Field(default=None, ge=1, le=10_000_000)
    mark_fulfilled: bool = False
    new_status: CommitmentStatus | None = None
    note: str | None = Field(default=None, max_length=300)
    transcript: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)
    expected_updated_at: str | None = Field(default=None, max_length=40)
    force_resolve_conflict: bool = False
    source: InputSource = "manual"
    voice_attribution: VoiceAttributionState = "voice_id_unavailable"


class CreateVocabularyTermRequest(BaseModel):
    """Request body for POST /api/voice/vocabulary."""

    term: str = Field(..., min_length=1, max_length=80)
    category: Literal["product", "brand", "supplier", "unit", "accounting"] = "product"
    language: LanguageCode = "en-IN"


class CreateMissedDemandRequest(BaseModel):
    """Request body for POST /api/lost-sales."""

    product_name: str = Field(..., min_length=1, max_length=100)
    customer_count: int | None = Field(default=None, ge=1, le=10_000)
    requested_quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=30)
    reason: MissedSaleReason = "out_of_stock"
    notes: str | None = Field(default=None, max_length=300)
    original_transcript: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: InputSource = "manual"
    voice_attribution: VoiceAttributionState = "voice_id_unavailable"
    expected_customer_balance: int | None = None
    force_resolve_conflict: bool = False


class UpdateMissedDemandReasonRequest(BaseModel):
    """Request body for PATCH /api/lost-sales/{id}/reason."""

    reason: MissedSaleReason
    notes: str | None = Field(default=None, max_length=300)
    source: InputSource = "manual"


class DeliveryItemInput(BaseModel):
    """Line item for POST /api/deliveries."""

    product_name: str = Field(..., min_length=1, max_length=100)
    expected_quantity: float = Field(..., ge=0)
    received_quantity: float = Field(..., ge=0)
    damaged_quantity: float = Field(default=0, ge=0)
    unit: str | None = Field(default=None, max_length=30)
    discrepancy_notes: str | None = Field(default=None, max_length=200)


class CreateDeliveryRequest(BaseModel):
    """Request body for POST /api/deliveries."""

    supplier_name: str = Field(..., min_length=1, max_length=80)
    delivery_reference: str | None = Field(default=None, max_length=60)
    delivery_date: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=300)
    items: list[DeliveryItemInput] = Field(..., min_length=1, max_length=50)
    original_transcript: str | None = Field(default=None, max_length=500)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: InputSource = "manual"
    voice_attribution: VoiceAttributionState = "voice_id_unavailable"
    expected_customer_balance: int | None = None
    force_resolve_conflict: bool = False


class CreateDeliveryCommitmentsRequest(BaseModel):
    """Request body for POST /api/deliveries/{id}/commitments."""

    item_ids: list[int] | None = None
    due_condition: str = Field(default="next delivery", max_length=100)


class ApproveDeliveryRequest(BaseModel):
    """Request body for POST /api/deliveries/{id}/approve."""

    notes: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)


class RegisterRequest(BaseModel):
    """Request body for POST /api/auth/register."""

    shop_name: str = Field(..., min_length=1, max_length=80)
    username: str = Field(..., min_length=3, max_length=60)
    password: str = Field(..., min_length=1, max_length=128)


class LoginRequest(BaseModel):
    """Request body for POST /api/auth/login."""

    username: str = Field(..., min_length=1, max_length=60)
    password: str = Field(..., min_length=1, max_length=128)


class StepUpVerifyRequest(BaseModel):
    """Request body for POST /api/security/step-up."""

    method: Literal["password", "pin", "passkey"]
    secret: str | None = Field(default=None, max_length=128)
    credential_id: str | None = Field(default=None, max_length=300)
    client_data_b64: str | None = Field(default=None, max_length=2000)
    authenticator_data_b64: str | None = Field(default=None, max_length=2000)
    signature_b64: str | None = Field(default=None, max_length=2000)


class PasskeyChallengeRequest(BaseModel):
    """Request body for POST /api/security/passkeys/challenge."""

    purpose: Literal["register", "authenticate"]


class RegisterPasskeyRequest(BaseModel):
    """Request body for POST /api/security/passkeys/register."""

    credential_id: str = Field(..., min_length=4, max_length=300)
    client_data_b64: str = Field(..., min_length=4, max_length=2000)
    public_key_spki_b64: str = Field(..., min_length=10, max_length=1000)
    label: str = Field(default="Owner Device", min_length=1, max_length=60)


class UpdateSecuritySettingsRequest(BaseModel):
    """Request body for PATCH /api/security/settings."""

    owner_lock_enabled: bool | None = None
    require_staff_approval: bool | None = None
    step_up_ttl_seconds: int | None = Field(default=None, ge=60, le=3600)
    owner_pin: str | None = Field(default=None, max_length=12)
    clear_owner_pin: bool = False


class CreateStaffRequest(BaseModel):
    """Request body for POST /api/security/staff."""

    username: str = Field(..., min_length=3, max_length=60)
    password: str = Field(..., min_length=1, max_length=128)
    role: Literal["staff", "readonly"] = "staff"


class UpdateStaffRequest(BaseModel):
    """Request body for PATCH /api/security/staff/{user_id}."""

    role: Literal["staff", "readonly"] | None = None
    is_active: bool | None = None


class DecideApprovalRequest(BaseModel):
    """Request body for POST /api/security/approvals/{module}/{record_id}."""

    decision: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=300)


class VoiceIdEnrolRequest(BaseModel):
    """Request body for POST /api/security/voice-id/enrol."""

    samples: list[list[float]] = Field(..., min_length=3, max_length=5)
    consent_accepted: bool
    consent_version: str = Field(default="khata-voice-id-v1", max_length=40)


class VoiceIdMatchRequest(BaseModel):
    """Request body for POST /api/security/voice-id/match."""

    sample: list[float] | None = Field(default=None)
    duration_ms: int | None = Field(default=None, ge=0, le=60000)
    snr_db: float | None = Field(default=None, ge=-20, le=100)


InventoryMovementType = Literal[
    "initial_stock",
    "stock_received",
    "stock_sold",
    "damaged_goods",
    "missing_goods",
    "adjustment",
    "correction",
]


class CreateInventoryItemRequest(BaseModel):
    """Request body for POST /api/inventory/items."""

    product_name: str = Field(..., min_length=1, max_length=100)
    brand: str | None = Field(default=None, max_length=80)
    variant: str | None = Field(default=None, max_length=80)
    package_size: str | None = Field(default=None, max_length=60)
    base_unit: str = Field(default="packet", min_length=1, max_length=30)
    purchase_unit: str | None = Field(default=None, max_length=30)
    conversion_factor: float | None = Field(default=None, gt=0, le=100_000)
    initial_quantity: float = Field(default=0.0, ge=0, le=1_000_000)
    low_stock_threshold: float | None = Field(default=None, ge=0, le=1_000_000)
    aliases: list[str] = Field(default_factory=list, max_length=12)
    original_transcript: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)
    source: Literal["voice", "typed", "delivery", "adjustment", "system"] = "voice"


class CreateStockMovementRequest(BaseModel):
    """Request body for POST /api/inventory/movements."""

    item_id: int = Field(..., ge=1)
    movement_type: InventoryMovementType
    quantity: float = Field(..., ge=0, le=1_000_000)
    unit: str | None = Field(default=None, max_length=30)
    conversion_factor: float | None = Field(default=None, gt=0, le=100_000)
    save_conversion: bool = True
    source: Literal["voice", "typed", "delivery", "adjustment", "system"] = "voice"
    confirmation_status: Literal["confirmed", "pending", "cancelled"] = "confirmed"
    note: str | None = Field(default=None, max_length=200)
    original_transcript: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)


class UpdateInventoryThresholdRequest(BaseModel):
    """Request body for PATCH /api/inventory/{item_id}/threshold."""

    low_stock_threshold: float | None = Field(default=None, ge=0, le=1_000_000)
