"""Pydantic request and response schemas with input validation limits (design.md 5 & 10)."""

from typing import Any, Literal

from pydantic import BaseModel, Field

LanguageCode = Literal["en-IN", "hi-IN", "ta-IN"]
EntryType = Literal["credit", "payment"]
ExpectingMode = Literal["command", "confirm", "slot"]
IntentType = Literal[
    "ADD_CREDIT",
    "ADD_PAYMENT",
    "ADD_PENDING",
    "QUERY_BALANCE",
    "QUERY_TODAY",
    "UNDO",
    "YES",
    "NO",
    "FILL_SLOT",
    "UNKNOWN",
]


class PendingSlots(BaseModel):
    """Partly filled entry passed back when expecting == 'slot'."""

    type: EntryType | None = None
    amount: int | None = Field(default=None, ge=1, le=10_000_000)
    name: str | None = Field(default=None, max_length=60)


class VoiceInterpretRequest(BaseModel):
    """Request body for POST /api/voice/interpret."""

    text: str = Field(..., min_length=1, max_length=300)
    alternatives: list[str] = Field(default_factory=list, max_length=10)
    language: LanguageCode = "en-IN"
    expecting: ExpectingMode = "command"
    pending: PendingSlots | None = None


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


class VoiceInterpretResponse(BaseModel):
    """Response body for POST /api/voice/interpret."""

    intent: IntentType
    slots: SlotsOut
    missing: list[str]
    customer: CustomerMatchOut
    result: dict[str, Any] | None = None
    confidence: float
    normalized_text: str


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
