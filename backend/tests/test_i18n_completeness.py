"""Automated localisation completeness and parity tests across all UI-enabled languages."""

import json
import re
from pathlib import Path

from app.languages import get_language_entry, get_ui_enabled_codes

ROOT_DIR = Path(__file__).resolve().parents[2]
LOCALES_DIR = ROOT_DIR / "frontend" / "public" / "locales"
FRONTEND_JS_DIR = ROOT_DIR / "frontend" / "public" / "js"
INDEX_HTML = ROOT_DIR / "frontend" / "public" / "index.html"

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
STATIC_T_CALL_RE = re.compile(r"""\bt\(\s*["']([a-zA-Z0-9_]+)["']""")
NAV_KEY_ATTR_RE = re.compile(r"""data-nav-key=["']([a-zA-Z0-9_]+)["']""")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

SCRIPT_RANGES = {
    "hi": (0x0900, 0x097F, "Devanagari"),
    "mr": (0x0900, 0x097F, "Devanagari"),
    "bn": (0x0980, 0x09FF, "Bengali"),
    "pa": (0x0A00, 0x0A7F, "Gurmukhi"),
    "gu": (0x0A80, 0x0AFF, "Gujarati"),
    "od": (0x0B00, 0x0B7F, "Odia"),
    "ta": (0x0B80, 0x0BFF, "Tamil"),
    "te": (0x0C00, 0x0C7F, "Telugu"),
    "kn": (0x0C80, 0x0CFF, "Kannada"),
    "ml": (0x0D00, 0x0D7F, "Malayalam"),
}


def _ui_locale_stems() -> list[str]:
    stems: list[str] = []
    for code in get_ui_enabled_codes():
        entry = get_language_entry(code)
        assert entry is not None and entry.locale_file
        stems.append(Path(entry.locale_file).stem)
    return stems

# Keys selected dynamically via template or lookup maps in frontend JS
DYNAMIC_KEY_PREFIXES = (
    "status_",
    "cat_",
    "event_",
    "reason_",
    "offline_status_",
    "lang_name_",
    "nav_",
    "notif_",
    "voice_attr_",
    "role_",
    "audit_action_",
    "audit_mod_",
    "due_cond_",
    "unit_",
    "desc_",
    "stepup_method_",
    "sync_status_",
    "vocab_cat_",
    "lang_support_",
    "lang_status_",
)
KNOWN_DYNAMIC_KEYS = {
    "mic_blocked",
    "no_speech",
    "network_error",
    "language_not_supported",
    "voice_recognition_failed",
    "server_unreachable",
    "invalid_amount",
    "invalid_name",
    "validation_error",
    "customer_not_found",
    "auth_invalid_credentials",
    "auth_username_taken",
    "auth_weak_password",
    "auth_rate_limited",
    "auth_session_expired",
    "voice_mode_local",
    "voice_mode_online",
    "voice_mode_offline_typed",
    "voice_ready_online",
    "voice_offline_ready",
    "voice_offline_pack_missing",
    "voice_offline_only_not_installed",
    "voice_offline_unsupported",
    "offline_install_success",
    "offline_install_failed",
    "offline_locale_downloaded_msg",
    "shop_mode_on",
    "shop_mode_off",
    "auto_lang_on",
    "auto_lang_off",
    "quick_save_on",
    "quick_save_off",
    "offline_only_on",
    "offline_only_off",
    "spoken_credit",
    "spoken_payment",
    "udhaar",
    "jama",
    "confirm_spoken",
    "corrected_spoken",
    "quick_save_spoken",
    "example_1",
    "example_2",
    "choose_customer_first",
    "no_voice_installed",
    "col_date",
    "col_details",
    "col_udhaar",
    "col_jama",
    "col_baaki",
    "auth_show_password",
    "auth_hide_password",
    "auth_show_password_aria",
    "auth_hide_password_aria",
    "auth_register_failed",
    "example_3",
    "err_owner_only",
    "err_step_up_required",
    "err_insufficient_permissions",
    "err_step_up_failed",
    "err_step_up_cancelled",
    "err_invalid_pin",
    "err_history_immutable",
    "err_consent_required",
    "err_inconsistent_voice_samples",
    "err_stt_not_configured",
    "err_stt_auth_failed",
    "err_stt_rate_limited",
    "err_stt_timeout",
    "err_stt_unavailable",
    "err_empty_audio",
    "err_audio_too_faint",
    "err_audio_too_long",
    "err_audio_too_large",
    "err_invalid_audio_type",
    "err_stt_empty_transcript",
    "err_stt_parse_failed",
    "err_tts_not_configured",
    "err_tts_unavailable",
    "err_tts_language_unsupported",
    "err_invalid_stt_mode",
    "voice_mode_sarvam",
    "voice_mode_sarvam_codemix",
    "stt_mode_transcribe",
    "stt_mode_codemix",
    "err_sync_conflict",
    "err_invalid_vocabulary_term",
    "err_vocabulary_not_found",
    "err_storage_quota",
    "err_local_save_failed",
    "offline_saved_on_device",
    "offline_voice_saved_notice",
    "voice_offline_record_ready",
    "voice_mode_offline_audio",
    "data_saver_on",
    "data_saver_off",
    "auto_speak_on",
    "auto_speak_off",
    "storage_persisted_yes",
    "storage_persisted_no",
    "sync_drawer_review_btn",
    "sync_drawer_btn",
    "local_pin_change_btn",
    "local_pin_set_btn",
}


def _load_catalog(code: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{code}.json"
    assert path.is_file(), f"Missing locale file: {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data, f"Empty locale catalog: {code}"
    for key, val in data.items():
        assert isinstance(key, str) and key
        assert isinstance(val, str) and val.strip(), f"Empty value for {code}.{key}"
    return data


def test_locale_key_parity():
    en = _load_catalog("en")
    stems = _ui_locale_stems()
    assert len(stems) >= 11

    for stem in stems:
        if stem == "en":
            continue
        catalog = _load_catalog(stem)
        assert set(en.keys()) == set(catalog.keys()), (
            f"{stem.upper()} key mismatch: missing={set(en) - set(catalog)}, extra={set(catalog) - set(en)}"
        )


def test_locale_placeholder_parity():
    en = _load_catalog("en")
    catalogs = {stem: _load_catalog(stem) for stem in _ui_locale_stems() if stem != "en"}

    for key, en_val in en.items():
        en_ph = set(PLACEHOLDER_RE.findall(en_val))
        for stem, catalog in catalogs.items():
            loc_ph = set(PLACEHOLDER_RE.findall(catalog[key]))
            assert en_ph == loc_ph, f"Placeholder mismatch in {stem}.{key}: {en_ph} != {loc_ph}"


def test_all_non_english_locales_use_native_script_without_english_leakage():
    en = _load_catalog("en")
    for stem in _ui_locale_stems():
        if stem == "en":
            continue
        lo, hi, script_name = SCRIPT_RANGES[stem]
        catalog = _load_catalog(stem)
        for key in en:
            lit = PLACEHOLDER_RE.sub("", catalog[key])
            if any(ch.isalpha() for ch in lit):
                assert any(lo <= ord(ch) <= hi for ch in lit), (
                    f"{stem}.{key} lacks {script_name} script (possible untranslated string): {catalog[key]!r}"
                )
                assert not re.search(r"[A-Za-z]", lit), (
                    f"{stem}.{key} has stray ASCII English letters: {catalog[key]!r}"
                )
            for ch in lit:
                cp = ord(ch)
                if 0x0900 <= cp <= 0x0D7F and not (lo <= cp <= hi) and cp not in (0x0964, 0x0965):
                    raise AssertionError(
                        f"{stem}.{key} contains cross-script character {ch!r} ({hex(cp)}): {catalog[key]!r}"
                    )


def test_all_frontend_t_keys_exist_and_no_unused_keys():
    en = _load_catalog("en")
    catalogs = {stem: _load_catalog(stem) for stem in _ui_locale_stems() if stem != "en"}

    referenced_keys: set[str] = set()
    for js_file in FRONTEND_JS_DIR.rglob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        referenced_keys.update(STATIC_T_CALL_RE.findall(src))

    if INDEX_HTML.is_file():
        html = INDEX_HTML.read_text(encoding="utf-8")
        referenced_keys.update(NAV_KEY_ATTR_RE.findall(html))

    # Map API error keys mapped in api.js ERROR_CODE_TO_KEY
    referenced_keys.update(KNOWN_DYNAMIC_KEYS)

    missing_in_en = referenced_keys - set(en.keys())
    assert not missing_in_en, f"Frontend references keys missing in en.json: {missing_in_en}"
    for stem, catalog in catalogs.items():
        missing = referenced_keys - set(catalog.keys())
        assert not missing, f"Frontend references keys missing in {stem}.json: {missing}"

    # Ensure every key in en.json is accounted for (statically or via dynamic groups)
    unused = [
        k
        for k in en.keys()
        if k not in referenced_keys
        and not k.startswith(DYNAMIC_KEY_PREFIXES)
    ]
    assert not unused, f"Unused translation keys in en.json: {unused}"
