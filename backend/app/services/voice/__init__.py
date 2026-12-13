"""Modular external speech services (Sarvam AI STT/TTS and optional ElevenLabs TTS)."""

from app.languages import build_language_catalogue
from app.services.voice.provider_config import (
    INDIAN_LANGUAGE_REGISTRY,
    add_shop_vocabulary_term,
    collect_shop_keyterms,
    delete_shop_vocabulary_term,
    get_voice_provider_status,
    list_shop_vocabulary,
)
from app.services.voice.stt import (
    enhance_wav_for_stt,
    transcribe_audio,
    transcribe_audio_with_elevenlabs,
    transcribe_audio_with_sarvam,
    validate_audio_payload,
)
from app.services.voice.tts import (
    open_elevenlabs_stream,
    open_sarvam_tts_stream,
    open_tts_stream,
    resolve_tts_provider_for_language,
)

__all__ = [
    "INDIAN_LANGUAGE_REGISTRY",
    "add_shop_vocabulary_term",
    "build_language_catalogue",
    "collect_shop_keyterms",
    "delete_shop_vocabulary_term",
    "get_voice_provider_status",
    "list_shop_vocabulary",
    "open_elevenlabs_stream",
    "open_sarvam_tts_stream",
    "open_tts_stream",
    "enhance_wav_for_stt",
    "resolve_tts_provider_for_language",
    "transcribe_audio",
    "transcribe_audio_with_elevenlabs",
    "transcribe_audio_with_sarvam",
    "validate_audio_payload",
]
