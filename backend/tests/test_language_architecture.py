"""Comprehensive tests for the extensible 23-language capability architecture."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import httpx
import pytest
from app.db import init_db
from app.languages import (
    LANGUAGE_REGISTRY,
    get_all_registered_codes,
    get_language_entry,
    get_nlu_supported_codes,
    get_phase1_codes,
    get_stt_supported_codes,
    get_ui_enabled_codes,
    normalize_language_code,
    resolve_provider_language_code,
)
from app.main import create_app
from app.security import api_rate_limiter, login_rate_limiter
from app.services.voice.stt import clear_stt_idempotency_cache
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
LOCALES_DIR = ROOT_DIR / "frontend" / "public" / "locales"
LEXICON_DIR = ROOT_DIR / "backend" / "app" / "nlu" / "lexicon"
FRONTEND_REGISTRY_JS = ROOT_DIR / "frontend" / "public" / "js" / "language-registry.js"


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
def arch_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    login_rate_limiter.reset()
    api_rate_limiter.reset()
    clear_stt_idempotency_cache()
    db_file = str(tmp_path / "arch.db")
    monkeypatch.setenv("DB_PATH", db_file)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SARVAM_API_KEY", "test-sarvam-secret-value")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-secret-value")
    monkeypatch.setenv("ELEVENLABS_VOICE_EN", "el-en-voice")
    init_db(db_file)
    return db_file


def _register_client(app) -> TestClient:
    tc = TestClient(app, base_url="http://testserver")
    res = tc.post(
        "/api/auth/register",
        json={"shop_name": "Bharat Stores", "username": "arch_owner", "password": "StrongPassword!123"},
    )
    assert res.status_code == 201
    tc.headers["X-CSRF-Token"] = res.json()["csrf_token"]
    return tc


def test_registry_has_11_phase1_and_12_phase2_languages() -> None:
    phase1 = get_phase1_codes()
    all_codes = get_all_registered_codes()
    assert len(phase1) == 11
    assert len(all_codes) == 23

    expected_phase1 = {
        "en-IN", "hi-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN",
        "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN",
    }
    assert set(phase1) == expected_phase1
    assert set(get_ui_enabled_codes()) == expected_phase1
    assert set(get_nlu_supported_codes()) == expected_phase1
    assert set(all_codes) == set(get_stt_supported_codes())

    for code in phase1:
        entry = get_language_entry(code)
        assert entry is not None
        assert entry.locale_file
        stem = Path(entry.locale_file.split("?")[0]).stem
        assert (LOCALES_DIR / f"{stem}.json").is_file()
        assert entry.lexicon_file and (LEXICON_DIR / entry.lexicon_file).is_file()
        assert entry.tts_default_speaker

    expected_phase2 = {
        "as-IN", "ur-IN", "ne-IN", "kok-IN", "ks-IN", "sd-IN",
        "sa-IN", "sat-IN", "mni-IN", "brx-IN", "mai-IN", "doi-IN",
    }
    phase2 = [e for e in LANGUAGE_REGISTRY if e.phase == 2]
    assert {e.code for e in phase2} == expected_phase2
    for e in phase2:
        assert e.capabilities["ui"] == "unsupported"
        assert e.capabilities["nlu"] == "unsupported"
        assert e.capabilities["tts"] == "unsupported"
        assert e.capabilities["offline_stt"] == "unsupported"
        assert e.capabilities["stt"] == "candidate"
        assert e.verification_status == "candidate"


def test_odia_endpoint_mappings_and_alias_normalization() -> None:
    assert normalize_language_code("od-IN") == "od-IN"
    assert normalize_language_code("or-IN") == "od-IN"
    assert normalize_language_code("or") == "od-IN"
    assert resolve_provider_language_code("od-IN", provider="sarvam", endpoint="rest") == "od-IN"
    assert resolve_provider_language_code("od-IN", provider="sarvam", endpoint="realtime") == "or-IN"
    assert resolve_provider_language_code("od-IN", provider="browser") == "or-IN"
    assert get_language_entry("od-IN").html_lang == "or"


def test_frontend_registry_mirrors_all_23_backend_codes() -> None:
    js_src = FRONTEND_REGISTRY_JS.read_text(encoding="utf-8")
    for entry in LANGUAGE_REGISTRY:
        assert f'code: "{entry.code}"' in js_src
        assert entry.native_name in js_src


def test_public_languages_catalogue_is_complete_and_secret_free(arch_env: str) -> None:
    app = create_app()
    tc = TestClient(app, base_url="http://testserver")
    res = tc.get("/api/languages")
    assert res.status_code == 200
    body = res.json()
    dumped = json.dumps(body)
    assert "test-sarvam-secret-value" not in dumped
    assert "test-eleven-secret-value" not in dumped

    langs = {item["code"]: item for item in body["languages"]}
    assert len(langs) == 23
    assert set(langs["kn-IN"]["capabilities"].keys()) == {"ui", "stt", "tts", "nlu", "offline_stt"}
    assert langs["kn-IN"]["ui_ready"] is True
    assert langs["as-IN"]["ui_ready"] is False
    assert langs["ur-IN"]["direction"] == "rtl"


def test_schema_validation_allows_11_and_rejects_invalid_or_phase2(arch_env: str) -> None:
    app = create_app()
    tc = _register_client(app)

    for code in get_phase1_codes():
        res = tc.post(
            "/api/voice/interpret",
            json={"text": "Ramesh 200 udhaar", "language": code, "languages_to_try": [code]},
        )
        assert res.status_code == 200, f"Interpret failed for {code}: {res.text}"

    # Invalid codes rejected cleanly with 400 / invalid_language
    bad = tc.post("/api/voice/interpret", json={"text": "hello", "language": "xx-ZZ"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_language"

    # Phase 2 candidate codes cannot yet execute KHATA NLU transactions or TTS
    phase2_bad = tc.post("/api/voice/interpret", json={"text": "hello", "language": "as-IN"})
    assert phase2_bad.status_code == 400

    # Multi-language simultaneous candidates remain capped at 4 even with 11 KHATA languages
    too_many = tc.post(
        "/api/voice/interpret",
        json={
            "text": "Ramesh 200 credit",
            "language": "en-IN",
            "languages_to_try": ["en-IN", "hi-IN", "ta-IN", "bn-IN", "gu-IN"],
        },
    )
    assert too_many.status_code == 400

    # Speak rejects Phase 2 or unsupported TTS languages
    bad_speak = tc.post("/api/voice/speak", json={"text": "hello", "language": "ur-IN"})
    assert bad_speak.status_code in (400, 422)


def test_sarvam_stt_supports_all_11_codes_odia_normalization_and_codemix(
    arch_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register_client(app)
    captured: list[dict] = []

    async def _fake_post(self, url, *, headers=None, data=None, files=None):
        sent_lang = (data or {}).get("language_code")
        captured.append(dict(data or {}))
        returned_lang = "or-IN" if sent_lang == "od-IN" else ("bn-IN" if sent_lang == "unknown" else sent_lang)
        return httpx.Response(
            200,
            json={
                "request_id": f"req-{len(captured)}",
                "transcript": "Ramesh 250 credit",
                "language_code": returned_lang,
                "language_probability": 0.94,
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    wav = _make_wav_bytes(0.8)

    for code in get_phase1_codes():
        res = tc.post(
            "/api/voice/transcribe",
            files={"file": ("cmd.wav", wav, "audio/wav")},
            data={"language": code, "mode": "codemix"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["detected_language"] == code
        assert body["model"] == "saaras:v4"
        assert body["provider"] == "sarvam"

    # Auto-detect ("unknown") maps correctly
    auto_res = tc.post(
        "/api/voice/transcribe",
        files={"file": ("cmd.wav", wav, "audio/wav")},
        data={"language": "unknown", "mode": "transcribe"},
    )
    assert auto_res.status_code == 200
    assert auto_res.json()["detected_language"] == "bn-IN"

    # REST endpoint received od-IN for Odia
    assert any(c.get("language_code") == "od-IN" for c in captured)


def test_sarvam_bulbul_v4_flash_tts_for_all_11_and_optional_elevenlabs(
    arch_env: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    tc = _register_client(app)
    seen_sarvam: list[dict] = []
    speakers_seen: set[str] = set()

    class _FakeStreamResp:
        def __init__(self, status: int, chunks: list[bytes], content_type: str = "audio/wav") -> None:
            self.status_code = status
            self._chunks = chunks
            self.headers = {"content-type": content_type}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_bytes(self, chunk_size: int = 4096):
            for c in self._chunks:
                yield c

    def _fake_stream(self, method, url, *, params=None, headers=None, json=None):
        seen_sarvam.append({"url": str(url), "headers": dict(headers or {}), "json": dict(json or {})})
        return _FakeStreamResp(200, [b"RIFF", b"\x00\x00WAVEfmt "], "audio/wav")

    monkeypatch.setattr(httpx.AsyncClient, "stream", _fake_stream)

    for code in get_phase1_codes():
        res = tc.post("/api/voice/speak", json={"text": "Test", "language": code})
        assert res.status_code == 200, f"Sarvam TTS failed for {code}: {res.text}"
        assert res.headers.get("x-voice-provider") == "sarvam"
        assert res.headers.get("x-voice-model") == "bulbul:v4-flash"
        spk = res.headers.get("x-voice-speaker")
        assert spk
        speakers_seen.add(spk)

    # Configured per-language & compatible speakers rather than one hardcoded voice
    assert len(speakers_seen) >= 9
    assert all(call["json"].get("target_language_code") in set(get_phase1_codes()) for call in seen_sarvam)

    # Optional ElevenLabs succeeds for configured language and rejects unconfigured ones
    el_ok = tc.post("/api/voice/speak", json={"text": "Saved", "language": "en-IN", "provider": "elevenlabs"})
    assert el_ok.status_code == 200
    assert el_ok.headers.get("x-voice-provider") == "elevenlabs"

    el_unconf = tc.post("/api/voice/speak", json={"text": "Saved", "language": "kn-IN", "provider": "elevenlabs"})
    assert el_unconf.status_code == 400
    assert el_unconf.json()["error"]["code"] == "tts_language_unsupported"
