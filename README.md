# Build for Bharat — Voice-First Web App Skeleton

Minimal, zero-secret voice-first web application using the browser Web Speech API (`SpeechRecognition` + `speechSynthesis`), a FastAPI backend, and Nginx.

## Quick Start

```bash
cp .env.example .env   # optional — works without .env or any API keys
docker compose up --build
```

Open **http://localhost:3000** in your browser.

> **Port 3000 busy?** Override the host port with `APP_PORT=3100 docker compose up --build` (or `$env:APP_PORT=3100; docker compose up --build` in PowerShell) and open `http://localhost:3100`.

> **Mic & Browser Note:** Use **Google Chrome** (or a Chromium-based browser) and open the app via **`http://localhost:3000`** (not a LAN IP over HTTP), as browsers require a secure context (`localhost` or HTTPS) for microphone access and Web Speech API support.

## Project Structure

- `frontend/` — Static HTML/CSS/JS voice UI served by Nginx (proxies `/api/` and `/health` to the backend)
- `backend/` — FastAPI service exposing `GET /health` and `POST /api/process`
- `docker-compose.yml` — Orchestrates both services with healthchecks on `http://localhost:3000`
