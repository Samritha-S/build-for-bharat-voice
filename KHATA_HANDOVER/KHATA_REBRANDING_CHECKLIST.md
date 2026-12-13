# KHATA Rebranding Checklist (`Voice Khata` / `Voice Katha` -> `KHATA`)

The repository currently uses **"Voice Khata"** (and occasional **"Voice Katha"** in specs/pitch docs) across `85` ASCII lines plus Hindi (`वॉइस खाता`) and Tamil (`வாய்ஸ் கணக்கு`) translations.

> **IMPORTANT ARCHITECTURAL RULE:** Do **NOT** rename internal `localStorage` keys, IndexedDB database names, or Python/FastAPI identifiers blindly without a data-migration script, or existing browser drafts and cached sessions will be orphaned.

---

## 1. Customer-Facing UI & Branding (Safe & Recommended to Rebrand)

| File | Current String / Usage | Action |
|---|---|---|
| `frontend/public/index.html` (3 lines) | `<title>`, meta tags, initial splash/fallback brand title | Update to `KHATA` |
| `frontend/public/locales/en.json` | `"app_title": "Voice Khata"`, taglines & subtitles | Update to `"KHATA"` / updated tagline |
| `frontend/public/locales/hi.json` | `"app_title": "वॉइस खाता"` and localized mentions | Update to `"खाता"` or `"KHATA (खाता)"` |
| `frontend/public/locales/ta.json` | `"app_title": "வாய்ஸ் கணக்கு"` and localized mentions | Update to `"கணக்கு"` or `"KHATA"` |
| `frontend/public/manifest.webmanifest` | `"name": "Voice Khata"`, `"short_name"` | Update PWA app name & short name |
| `frontend/public/img/icon.svg` | Inline SVG `<title>` / metadata label if present | Update title metadata |

---

## 2. Backend Strings, Security Copy & Cookie Labels

| File | Current String / Usage | Action |
|---|---|---|
| `backend/app/main.py` | FastAPI `title="Voice Khata"` metadata | Safe to update to `"KHATA"` |
| `backend/app/routes/auth.py` | Response/default shop/error strings referencing Voice Khata | Update display messages |
| `backend/app/routes/voice.py` | Voice prompt/meta labels if referencing Voice Khata | Update display strings |
| `backend/app/security.py` | Helper comments / cookie name `__Host-vk_session` (`vk_` prefix) | Update comments; **keep `vk_session` cookie name or handle dual-cookie rotation** |
| `backend/app/services/voice/{stt,tts}.py` | User-Agent / comments | Update safely |

---

## 3. Storage & Persistence Identifiers (DO NOT Rename Without Migration!)

| File | Identifier | Risk if Renamed Blindly |
|---|---|---|
| `frontend/public/js/i18n.js:12` | `voice_khata_lang` (or `localStorage` locale key) | Users reset to default English on upgrade unless migrated |
| `frontend/public/js/state.js:166-173` | `voice_khata_*` `localStorage` UI state keys | Active device settings / Data Saver toggles reset unless read fallback exists |
| `frontend/public/js/offline-db.js` | IndexedDB database name / schema key | **HIGH RISK:** Renaming wipes/orphans queued offline drafts & audio blobs! Implement fallback/migration if renaming |
| `frontend/public/js/sw.js` | Cache Storage prefix | Safe if old cache prefix is cleaned in `activate` event |
| `backend/app/config.py` / `api/index.py` | Default `khata.db` (`data/khata.db`, `/tmp/khata.db`) | Already named `khata.db`; keep as-is |

---

## 4. Docs, Packaging Metadata & Dev Configs (Low Risk / Housekeeping)

| File | Current Occurrences | Notes |
|---|---|---|
| `README.md` | Multiple references to `Voice Khata` | Update documentation header & instructions |
| `HACKATHON_*.md` | Architecture & hackathon reports | Historical snapshots or archive |
| `docs/Voice_Khata_Pitch_Deck.html` | `18` lines (`Voice Khata`) | Rename file/content when refreshing deck |
| `specs/*.md` | `Voice Khata` / `Voice Katha` specifications | Historical design specs |
| `package.json` & `package-lock.json` | `"name": "voice-khata"` | Safe to update npm package name |
| `.env.example` & `scripts/smoke_test.py` | Comments / CLI help banner | Safe to update text |
| `.vercel/project.json` | Linked Vercel project slug (`build-for-bharat-voice` / `voice-khata`) | Do not hand-edit; re-link via `vercel link` only if intentionally changing Vercel project |
| `backend/tests/test_api.py`, `test_security.py` | Assertions checking title/app strings | Update tests simultaneously if FastAPI title or UI strings change |
