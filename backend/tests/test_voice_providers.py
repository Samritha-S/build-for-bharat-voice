"""Unit and integration tests for Sarvam Saaras v4 STT and ElevenLabs streaming TTS."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import httpx
import pytest
from app.db import init_db
from app.main import create_app
from app.security import api_rate_limiter, login_rate_limiter
from app.services.voice.stt import clear_stt_idempotency_cache
from fastapi.testclient import TestClient


def _sample_cred() -> str:
    return "ExamplePass!Voice99"


def _make_wav_bytes(duration_seconds: float = 0.5, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x01\x00" * n_frames)
    return buf.getvalue()


@pytest.fixture()
def voice_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    clear_stt_idempotency_cache()
    db_file = str(tmp_path / "voice_prov.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SARVAM_API_KEY", "example-sarvam-placeholder-key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "example-eleven-placeholder-key")
    monkeypatch.setenv("ELEVENLABS_VOICE_EN", "voice-en-example")
    monkeypatch.setenv("ELEVENLABS_VOICE_HI", "voice-hi-example")
    monkeypatch.setenv("ELEVENLABS_VOICE_TA", "voice-ta-example")
    monkeypatch.setenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2")
    init_db(db_file)
    return db_file


def _register(app) -> TestClient:
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/register",
        json={"shop_name": "Kaveri Mart", "username": "kaveri_owner", "password": _sample_cred()},
    )
    assert res.status_code == 201
    tc.headers["X-CSRF-Token"] = res.json()["csrf_token"]
    return tc


def test_voice_providers_status_never_leaks_secrets(voice_env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app()
    anon = TestClient(app)
    assert anon.get("/api/voice/providers").status_code == 401

    tc = _register(app)
    res = tc.get("/api/voice/providers")
    assert res.status_code == 200
    body = res.json()["providers"]
    assert body["stt_provider"] == "sarvam"
    assert body["stt_model"] == "saaras:v4"
    assert body["stt_configured"] is True
    assert body["tts_provider"] == "sarvam"
    assert body["tts_configured"] is True
    assert "placeholder" not in json.dumps(body)

    monkeypatch.setenv("TTS_PROVIDER", "elevenlabs")
    res_el = tc.get("/api/voice/providers")
    assert res_el.status_code == 200
    assert res_el.json()["providers"]["tts_provider"] == "elevenlabs"


def test_sarvam_stt_validation_keyterms_and_idempotency(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)

    # Seed customer + entry (₹950 balance must NEVER be sent in STT keyterms)
    cust_res = tc.post(
        "/api/entries",
        json={"customer_name": "Mohan Traders", "type": "credit", "amount": 950},
    )
    assert cust_res.status_code == 201

    # Reject empty audio
    empty_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("empty.wav", b"tiny", "audio/wav")},
        data={"language": "en-IN"},
    )
    assert empty_res.status_code == 400
    assert empty_res.json()["error"]["code"] == "empty_audio"

    # Reject > 30s WAV audio
    long_wav = _make_wav_bytes(duration_seconds=31.2, sample_rate=8000)
    long_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("long.wav", long_wav, "audio/wav")},
        data={"language": "en-IN"},
    )
    assert long_res.status_code == 400
    assert long_res.json()["error"]["code"] == "audio_too_long"

    # Reject unsupported MIME
    bad_mime = tc.post(
        "/api/voice/transcribe",
        files={"file": ("bad.txt", b"a" * 300, "text/plain")},
        data={"language": "en-IN"},
    )
    assert bad_mime.status_code == 400
    assert bad_mime.json()["error"]["code"] == "invalid_audio_type"

    captured_calls: list[dict] = []

    async def _fake_post(self, url, *, headers=None, data=None, files=None):
        captured_calls.append({"url": str(url), "headers": dict(headers or {}), "data": dict(data or {})})
        return httpx.Response(
            200,
            json={
                "request_id": "req-sarvam-1",
                "transcript": "Mohan Traders 200 credit",
                "language_code": "en-IN",
                "language_probability": 0.96,
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)

    wav_ok = _make_wav_bytes(duration_seconds=1.2)
    r1 = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", wav_ok, "audio/wav")},
        data={"language": "en-IN", "mode": "codemix", "client_request_id": "idem-stt-1"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["transcript"] == "Mohan Traders 200 credit"
    assert b1["model"] == "saaras:v4"
    assert b1["mode"] == "codemix"
    assert b1["provider_status"] == "ok"
    assert b1["deduplicated"] is False

    # Verify Sarvam contract and zero balance leakage in keyterms
    assert len(captured_calls) == 1
    sent = captured_calls[0]
    assert sent["url"] == "https://api.sarvam.ai/speech-to-text"
    assert sent["headers"]["api-subscription-key"] == "example-sarvam-placeholder-key"
    assert sent["data"]["model"] == "saaras:v4"
    assert sent["data"]["mode"] == "codemix"
    assert "Mohan Traders" in sent["data"]["keyterms"]
    assert "950" not in sent["data"]["keyterms"]

    # Duplicate submission returns cached result without calling Sarvam a second time
    r2 = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", wav_ok, "audio/wav")},
        data={"language": "en-IN", "mode": "codemix", "client_request_id": "idem-stt-1"},
    )
    assert r2.status_code == 200
    assert r2.json()["deduplicated"] is True
    assert len(captured_calls) == 1


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [(401, "stt_auth_failed"), (403, "stt_auth_failed"), (429, "stt_rate_limited"), (502, "stt_unavailable")],
)
def test_sarvam_stt_error_mapping(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_code: str,
) -> None:
    app = create_app()
    tc = _register(app)

    async def _err_post(self, url, *, headers=None, data=None, files=None):
        return httpx.Response(status_code, json={"error": "upstream"})

    monkeypatch.setattr(httpx.AsyncClient, "post", _err_post)
    res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "hi-IN"},
    )
    assert res.json()["error"]["code"] == expected_code


def test_elevenlabs_tts_streaming_per_language_and_non_destructive_fallback(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)

    seen_requests: list[dict] = []

    class _FakeStreamResp:
        def __init__(self, status: int, chunks: list[bytes]) -> None:
            self.status_code = status
            self._chunks = chunks

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size: int = 4096):
            for c in self._chunks:
                yield c

    def _fake_stream(self, method, url, *, params=None, headers=None, json=None):
        seen_requests.append({"url": str(url), "headers": dict(headers or {}), "json": dict(json or {})})
        return _FakeStreamResp(200, [b"ID3", b"\x00\x01MP3BYTES"])

    monkeypatch.setattr(httpx.AsyncClient, "stream", _fake_stream)

    tts_ta = tc.post(
        "/api/voice/speak",
        json={"text": "சேமிக்கப்பட்டது. அடுத்து?", "language": "ta-IN", "context": "confirmation", "provider": "elevenlabs"},
    )
    assert tts_ta.status_code == 200
    assert tts_ta.headers["content-type"].startswith("audio/mpeg")
    assert tts_ta.content == b"ID3\x00\x01MP3BYTES"
    assert "voice-ta-example" in seen_requests[0]["url"]
    assert seen_requests[0]["headers"]["xi-api-key"] == "example-eleven-placeholder-key"
    assert seen_requests[0]["json"]["model_id"] == "eleven_multilingual_v2"

    # Saved business transaction remains intact even if ElevenLabs subsequently fails
    entry = tc.post(
        "/api/entries",
        json={"customer_name": "Sundar", "type": "credit", "amount": 400},
    )
    assert entry.status_code == 201

    def _fail_stream(self, method, url, *, params=None, headers=None, json=None):
        return _FakeStreamResp(429, [])

    monkeypatch.setattr(httpx.AsyncClient, "stream", _fail_stream)
    tts_fail = tc.post(
        "/api/voice/speak",
        json={"text": "Saved.", "language": "en-IN", "provider": "elevenlabs"},
    )
    assert tts_fail.status_code == 429
    assert tts_fail.json()["error"]["code"] == "tts_rate_limited"

    # Transaction persisted safely regardless of TTS failure
    custs = tc.get("/api/customers").json()["customers"]
    assert any(c["display_name"] == "Sundar" and c["balance"] == 400 for c in custs)


def test_sarvam_stt_parse_error_empty_transcript_and_diagnostics(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)
    wav = _make_wav_bytes(duration_seconds=0.8)

    # 1. Missing 'transcript' field raises explicit 502 stt_parse_error
    async def _bad_shape_post(self, url, *, headers=None, data=None, files=None):
        return httpx.Response(200, json={"request_id": "req-bad-shape"})

    monkeypatch.setattr(httpx.AsyncClient, "post", _bad_shape_post)
    bad_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", wav, "audio/wav")},
        data={"language": "en-IN", "mode": "codemix"},
    )
    assert bad_res.status_code == 502
    assert bad_res.json()["error"]["code"] == "stt_parse_error"

    # 2. Genuine empty transcript reports provider_status="empty_transcript" and accepts diagnostics
    async def _empty_tx_post(self, url, *, headers=None, data=None, files=None):
        return httpx.Response(
            200,
            json={"request_id": "req-empty", "transcript": "", "language_code": "en-IN"},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _empty_tx_post)
    empty_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", wav, "audio/wav")},
        data={
            "language": "en-IN",
            "mode": "codemix",
            "audio_diagnostics": json.dumps({"avgRms": 0.01, "peakAmplitude": 0.03, "silenceRatio": 0.72}),
        },
    )
    assert empty_res.status_code == 200
    assert empty_res.json()["transcript"] == ""
    assert empty_res.json()["provider_status"] == "empty_transcript"

