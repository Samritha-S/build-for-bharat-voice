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


def test_central_stt_routing_sarvam_primary_skips_elevenlabs(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)
    called_urls: list[str] = []

    async def _fake_post(self, url, *, headers=None, data=None, files=None):
        called_urls.append(str(url))
        return httpx.Response(
            200,
            json={
                "request_id": "sarvam-ok-1",
                "transcript": "Ramesh 200 credit",
                "language_code": "en-IN",
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "en-IN", "mode": "transcribe"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["provider"] == "sarvam"
    assert body["model"] == "saaras:v4"
    assert body["fallback_used"] is False
    assert body["fallback_reason"] is None
    assert called_urls == ["https://api.sarvam.ai/speech-to-text"]


def test_central_stt_routing_elevenlabs_fallback_and_unverified_guard(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STT_FALLBACK_ENABLED", "true")
    app = create_app()
    tc = _register(app)
    calls: list[dict] = []

    async def _fallback_post(self, url, *, headers=None, data=None, files=None):
        u = str(url)
        calls.append({"url": u, "headers": dict(headers or {}), "data": dict(data or {})})
        if "sarvam" in u:
            # First call returns empty transcript; later call simulates timeout
            if len([c for c in calls if "sarvam" in c["url"]]) == 1:
                return httpx.Response(200, json={"request_id": "s-empty", "transcript": "", "language_code": "en-IN"})
            if data.get("language_code") == "kn-IN":
                return httpx.Response(200, json={"request_id": "s-kn-empty", "transcript": "", "language_code": "kn-IN"})
            raise httpx.ReadTimeout("Sarvam timeout")
        return httpx.Response(
            200,
            json={
                "transcription_id": "el-fb-1",
                "language_code": "hin" if data.get("language_code") == "hin" else "eng",
                "language_probability": 0.93,
                "text": "Ramesh ko 200 udhaar" if data.get("language_code") == "hin" else "Ramesh 200 credit",
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _fallback_post)

    # 1. Sarvam empty on verified en-IN -> falls back to ElevenLabs Scribe v2
    r_en = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "en-IN", "mode": "transcribe"},
    )
    assert r_en.status_code == 200
    b_en = r_en.json()
    assert b_en["provider"] == "elevenlabs"
    assert b_en["model"] == "scribe_v2"
    assert b_en["fallback_used"] is True
    assert b_en["fallback_reason"] == "sarvam_empty_transcript"
    assert b_en["detected_language"] == "en-IN"
    assert b_en["transcript"] == "Ramesh 200 credit"
    assert calls[-1]["data"]["model_id"] == "scribe_v2"
    assert calls[-1]["data"]["language_code"] == "eng"
    assert calls[-1]["headers"]["xi-api-key"] == "example-eleven-placeholder-key"

    # 2. Sarvam empty on unverified kn-IN -> does NOT call ElevenLabs Scribe
    el_before = len([c for c in calls if "elevenlabs" in c["url"]])
    r_kn = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "kn-IN", "mode": "transcribe"},
    )
    assert r_kn.status_code == 200
    assert r_kn.json()["provider"] == "sarvam"
    assert r_kn.json()["fallback_used"] is False
    assert r_kn.json()["transcript"] == ""
    assert len([c for c in calls if "elevenlabs" in c["url"]]) == el_before

    # 3. Sarvam timeout on verified hi-IN -> falls back to ElevenLabs Scribe v2 and maps 'hin' -> 'hi-IN'
    r_hi = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(), "audio/wav")},
        data={"language": "hi-IN", "mode": "transcribe"},
    )
    assert r_hi.status_code == 200
    b_hi = r_hi.json()
    assert b_hi["provider"] == "elevenlabs"
    assert b_hi["detected_language"] == "hi-IN"
    assert b_hi["fallback_used"] is True
    assert b_hi["fallback_reason"] == "stt_timeout"
    assert b_hi["transcript"] == "Ramesh ko 200 udhaar"


@pytest.mark.parametrize(
    ("language", "mode", "sarvam_lang", "transcript"),
    [
        ("en-IN", "transcribe", "en-IN", "Ramesh two hundred credit."),
        ("hi-IN", "transcribe", "hi-IN", "Ramesh ko do sau rupaye udhaar."),
        ("unknown", "codemix", "en-IN", "Ramesh 200 credit."),
        ("hi-IN", "codemix", "hi-IN", "Ramesh ko do sau credit."),
    ],
)
def test_end_to_end_voice_transcribe_to_interpret_without_mutation(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    mode: str,
    sarvam_lang: str,
    transcript: str,
) -> None:
    app = create_app()
    tc = _register(app)

    # Ensure shop starts with zero customers/entries
    assert tc.get("/api/customers").json()["customers"] == []

    async def _fake_post(self, url, *, headers=None, data=None, files=None):
        return httpx.Response(
            200,
            json={
                "request_id": "e2e-stt",
                "transcript": transcript,
                "language_code": sarvam_lang,
                "language_probability": 0.97,
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)

    stt_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(duration_seconds=1.1, sample_rate=16000), "audio/wav")},
        data={"language": language, "mode": mode},
    )
    assert stt_res.status_code == 200
    stt_body = stt_res.json()
    assert stt_body["transcript"] == transcript

    interp_lang = stt_body["detected_language"] if stt_body["detected_language"] != "unknown" else "en-IN"
    interp_res = tc.post(
        "/api/voice/interpret",
        json={
            "text": stt_body["transcript"],
            "language": interp_lang,
            "languages_to_try": [interp_lang, "en-IN", "hi-IN"],
            "expecting": "command",
        },
    )
    assert interp_res.status_code == 200
    interp_body = interp_res.json()
    assert interp_body["intent"] == "ADD_CREDIT"
    assert interp_body["slots"]["type"] == "credit"
    assert interp_body["slots"]["amount"] == 200
    assert interp_body["slots"]["name"] == "Ramesh"

    # Interpreting voice must never auto-create ledger records
    assert tc.get("/api/customers").json()["customers"] == []


def test_tts_provider_independent_of_stt_and_checks_voice_configuration(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)

    # Default stabilisation mode uses Sarvam only and keeps ElevenLabs fallback inactive unless opted in
    default_status = tc.get("/api/voice/providers").json()["providers"]
    assert default_status["stt_provider"] == "sarvam"
    assert default_status["stt_fallback_configured"] is False
    assert default_status["tts_provider"] == "sarvam"

    monkeypatch.setenv("STT_FALLBACK_ENABLED", "true")
    status_body = tc.get("/api/voice/providers").json()["providers"]
    assert status_body["stt_provider"] == "sarvam"
    assert status_body["stt_fallback_provider"] == "elevenlabs"
    assert status_body["stt_fallback_configured"] is True
    assert set(status_body["stt_fallback_supported_languages"]) == {
        "en-IN", "hi-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"
    }

    # Unconfigured ElevenLabs voice for Kannada (kn-IN) must return 400 rather than forcing a Hindi/English voice
    bad_el = tc.post(
        "/api/voice/speak",
        json={"text": "ಉಳಿಸಲಾಗಿದೆ.", "language": "kn-IN", "provider": "elevenlabs"},
    )
    assert bad_el.status_code == 400
    assert bad_el.json()["error"]["code"] == "tts_language_unsupported"


def _make_padded_faint_wav(sample_rate: int = 16000) -> bytes:
    import math
    import struct

    lead = [0] * int(sample_rate * 1.8)
    tone = [int(0.03 * 32767 * math.sin(2 * math.pi * 440.0 * i / sample_rate)) for i in range(int(sample_rate * 0.6))]
    trail = [0] * int(sample_rate * 1.8)
    samples = lead + tone + trail
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def test_enhance_wav_for_stt_and_sarvam_enhanced_retry(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.voice.stt import enhance_wav_for_stt

    padded_wav = _make_padded_faint_wav()
    enhanced_pack = enhance_wav_for_stt(padded_wav)
    assert enhanced_pack is not None
    enh_wav, metrics = enhanced_pack
    assert metrics["enh_dur"] < metrics["orig_dur"]
    assert metrics["enh_rms"] > metrics["orig_rms"]
    assert metrics["enh_silence"] < metrics["orig_silence"]
    assert len(enh_wav) > 44

    app = create_app()
    tc = _register(app)
    seen: list[str] = []

    async def _retry_post(self, url, *, headers=None, data=None, files=None):
        seen.append(str(url))
        # First Sarvam call gets raw padded WAV -> empty transcript; second Sarvam call gets enhanced.wav -> success
        if len(seen) == 1:
            return httpx.Response(200, json={"request_id": "s-raw", "transcript": "", "language_code": "unknown"})
        return httpx.Response(
            200,
            json={"request_id": "s-enh", "transcript": "Ramesh 200 credit.", "language_code": "en-IN"},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _retry_post)
    res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("raw.wav", padded_wav, "audio/wav")},
        data={"language": "unknown", "mode": "transcribe"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["provider"] == "sarvam"
    assert body["fallback_used"] is False
    assert body["fallback_reason"] == "sarvam_enhanced_retry"
    assert body["transcript"] == "Ramesh 200 credit."
    assert len(seen) == 2


def test_elevenlabs_scribe_suppresses_audio_event_tags(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STT_FALLBACK_ENABLED", "true")
    app = create_app()
    tc = _register(app)
    captured_el_data: list[dict] = []

    async def _tag_post(self, url, *, headers=None, data=None, files=None):
        u = str(url)
        if "sarvam" in u:
            return httpx.Response(200, json={"request_id": "s-e", "transcript": "", "language_code": "en-IN"})
        captured_el_data.append(dict(data or {}))
        return httpx.Response(
            200,
            json={
                "transcription_id": "el-tag",
                "language_code": "eng",
                "language_probability": 0.4,
                "text": "(background noise)",
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _tag_post)
    res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", _make_wav_bytes(duration_seconds=1.0), "audio/wav")},
        data={"language": "en-IN", "mode": "transcribe"},
    )
    assert res.status_code == 200
    assert captured_el_data and captured_el_data[0].get("tag_audio_events") == "false"
    assert res.json()["transcript"] == ""
    assert res.json()["provider_status"] == "empty_transcript"


def test_sarvam_empty_tts_stream_rejected_and_falls_back_to_elevenlabs(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register(app)

    class _StreamCM:
        def __init__(self, status_code: int, body: bytes, content_type: str = "audio/mpeg"):
            self._resp = httpx.Response(status_code, content=body, headers={"Content-Type": content_type})
            self._body = body

        async def __aenter__(self):
            class _R:
                def __init__(self, status_code: int, body: bytes, ct: str):
                    self.status_code = status_code
                    self.headers = {"content-type": ct}
                    self._body = body

                async def aiter_bytes(self, chunk_size: int = 4096):
                    if self._body:
                        yield self._body

                async def aread(self):
                    return self._body

            return _R(self._resp.status_code, self._body, self._resp.headers["content-type"])

        async def __aexit__(self, exc_type, exc, tb):
            return False

    def _mock_stream(self, method, url, **kwargs):
        if "sarvam" in str(url):
            return _StreamCM(200, b"")  # Empty stream bug!
        return _StreamCM(200, b"ID3-EL-MP3-OK")

    monkeypatch.setattr(httpx.AsyncClient, "stream", _mock_stream)

    # Explicit sarvam must reject 0-byte audio with 502 instead of HTTP 200
    r_sarvam = tc.post(
        "/api/voice/speak",
        json={"text": "Ramesh owes 200 rupees.", "language": "en-IN", "provider": "sarvam"},
    )
    assert r_sarvam.status_code == 502
    assert r_sarvam.json()["error"]["code"] == "tts_unavailable"

    # Default sarvam mode must reject 0-byte audio with 502 without failing over to ElevenLabs
    r_default = tc.post(
        "/api/voice/speak",
        json={"text": "Ramesh owes 200 rupees.", "language": "en-IN", "provider": "auto"},
    )
    assert r_default.status_code == 502

    # When TTS_PROVIDER=auto is explicitly opted in, auto mode falls back to ElevenLabs
    monkeypatch.setenv("TTS_PROVIDER", "auto")
    r_auto = tc.post(
        "/api/voice/speak",
        json={"text": "Ramesh owes 200 rupees.", "language": "en-IN", "provider": "auto"},
    )
    assert r_auto.status_code == 200
    assert r_auto.headers.get("X-Voice-Provider") == "elevenlabs"
    assert r_auto.content == b"ID3-EL-MP3-OK"


def test_sarvam_empty_transcript_retries_unknown_codemix_before_elevenlabs(
    voice_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import math
    import struct

    app = create_app()
    tc = _register(app)
    calls: list[dict] = []

    buf = io.BytesIO()
    sr = 16000
    samples = [int(0.45 * 32767 * math.sin(2 * math.pi * 440.0 * i / sr)) for i in range(int(sr * 1.2))]
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    loud_wav = buf.getvalue()

    async def _post(self, url, *, headers=None, data=None, files=None):
        calls.append({"url": str(url), "data": dict(data or {})})
        if len(calls) == 1:
            return httpx.Response(200, json={"request_id": "s-1", "transcript": "", "language_code": "en-IN"})
        return httpx.Response(
            200,
            json={"request_id": "s-2", "transcript": "Ramesh 200 credit.", "language_code": "en-IN"},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _post)
    res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", loud_wav, "audio/wav")},
        data={"language": "en-IN", "mode": "transcribe"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["transcript"] == "Ramesh 200 credit."
    assert body["provider"] == "sarvam"
    assert body["fallback_used"] is False
    assert body["fallback_reason"] == "sarvam_codemix_retry"
    assert len(calls) == 2
    assert calls[1]["data"]["language_code"] == "unknown"
    assert calls[1]["data"]["mode"] == "codemix"

