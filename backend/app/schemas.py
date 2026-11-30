"""Pydantic request and response schemas with input validation limits (design.md 5 & 10)."""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_serializer

LanguageCode = Literal["en-IN", "hi-IN", "ta-IN"]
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
    languages_to_try: list[LanguageCode] | None = Field(default=None, max_length=3)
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


class CreateEntryRequest(BaseModel):
    """Request body for POST /api/entries."""

    customer_id: int | None = Field(default=None, ge=1)
    customer_name: str | None = Field(default=None, max_length=60)
    type: EntryType
    amount: int = Field(..., ge=1, le=10_000_000)
    language: LanguageCode = "en-IN"
    spoken_text: str | None = Field(default=None, max_length=300)
    client_request_id: str | None = Field(default=None, max_length=100)


class TodaySummaryResponse(BaseModel):
    """Response body for GET /api/summary/today."""

    credit_total: int
    payment_total: int
    entries: int
