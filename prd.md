# MUN AI Session Assistant — Prototype PRD v2

> **Project codename:** `mun-assistant`
> **Purpose:** Build a working prototype for a high school MUN delegate in Canada (ECOSOC), optimized for live transcription first and diarized cleanup after the session.
> **Agenda:** Global Unemployment in the Context of Human Labor Replacement by AI
> **Stack:** Python · FastAPI · WebSockets · Mistral Voxtral realtime + offline transcription · Mistral Large · Docker · Traefik · PostgreSQL · Single-file PWA

---

## 1. Goal

Build a **working prototype** that lets a delegate open a phone-friendly PWA, press **Record**, stream audio to a backend, receive near-real-time transcription, and get debate suggestions pushed back over WebSocket.

This is **not** the final production system. The prototype should be reliable enough for live testing in a private school environment, but it should stay simple and fast to implement.

Speaker distinction should be treated as a **post-session enhancement**, not a live requirement.

---

## 2. Prototype Principles

- Keep the system **small, understandable, and shippable**.
- Prefer **one backend service** and **one database service**.
- Use **Traefik** as the reverse proxy so the phone can connect with HTTPS/WSS cleanly using lables when building container.
- Use **PostgreSQL** for durable, concurrent storage.
- Keep the frontend as a **single-file PWA** with no build step.
- Optimize for **working end-to-end** before optimizing for scale.

---

## 3. High-Level Architecture

```text
[Phone Browser - PWA]
      |
      |  HTTPS / WSS
      v
[Traefik Reverse Proxy]
      |
      +--> [FastAPI Backend]
               |
               |-- audio chunks --> [Mistral Voxtral Realtime]
               |-- post-session diarized pass --> [Mistral Voxtral Offline]
               |-- rolling transcript --> [Mistral Large]
               |-- sessions / transcripts / insights --> [PostgreSQL]
               |-- context snapshots --> [PostgreSQL]
               |
               +--> WebSocket push back to phone
[n8n - optional external workflow tool]
      |
      +--> calls backend admin endpoints for context updates and debrief retrieval
```

---

## 4. Repository Structure

```text
mun-assistant/
├── docker-compose.yml
├── .env
├── README.md
│
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py
│   ├── config.py
│   ├── db.py
│   ├── session_context.json
│   │
│   ├── routers/
│   │   ├── ws.py
│   │   └── admin.py
│   │
│   ├── services/
│   │   ├── transcription.py
│   │   ├── analysis.py
│   │   └── session_store.py
│   │
│   └── prompts/
│       └── analysis_system.txt
│
├── frontend/
│   └── index.html
│
└── data/
    └── postgres/
```

---

## 5. Environment Variables

Create a `.env` file at the project root using `.env.example` as the template.

```env
MISTRAL_API_KEY=your_mistral_api_key_here
MISTRAL_VOXTRAL_REALTIME_MODEL=voxtral-mini-transcribe-realtime-2602
MISTRAL_VOXTRAL_OFFLINE_MODEL=voxtral-mini-latest
MISTRAL_ANALYSIS_MODEL=mistral-large-latest

ANALYSIS_INTERVAL_SECONDS=12
CHUNK_DURATION_MS=3000
MAX_ROLLING_TRANSCRIPT_WORDS=400

BACKEND_HOST=0.0.0.0
BACKEND_PORT=8000

POSTGRES_DB=mun_assistant
POSTGRES_USER=mun_assistant
POSTGRES_PASSWORD=mun_assistant_password
POSTGRES_HOST=postgres
POSTGRES_PORT=5432

CORS_ORIGINS=*
TRAEFIK_DOMAIN=mun.localhost
```

Notes:
- Realtime transcription should use the documented realtime model.
- Speaker diarization should be done in a separate offline transcription pass after recording ends.

---

## 6. Backend Responsibilities

The backend is responsible for:

- accepting WebSocket connections from the phone PWA,
- receiving audio chunks,
- forwarding audio to Mistral Voxtral realtime transcription for immediate text,
- optionally running a second offline transcription pass with diarization when the session ends,
- keeping a rolling transcript buffer,
- periodically calling Mistral Large for structured debate analysis,
- storing sessions, transcript chunks, and insights in PostgreSQL,
- serving admin endpoints for context management and session retrieval,
- serving the PWA at `/`.

---

## 7. FastAPI Application Layout

### 7.1 `main.py`

Responsibilities:

- create the FastAPI app,
- add CORS middleware,
- include routers:
  - `/ws` for the live socket,
  - `/admin` for context and session management,
- serve `frontend/index.html` at `/`,
- initialize the database on startup.

---

## 8. WebSocket Design

### 8.1 Endpoint

**Endpoint:** `GET /ws/stream`

One WebSocket connection represents one live session.

### 8.2 Lifecycle

1. The browser opens the WebSocket.
2. The backend creates a `session_id` and loads the current session context.
3. The browser sends audio blobs as binary frames.
4. The browser may also send JSON control messages.
5. The backend transcribes audio, stores transcript chunks, and sends transcript text back to the browser.
6. Every analysis interval, the backend sends the rolling transcript to the analysis model.
7. Structured insights are pushed back to the browser.
8. When the session ends, the backend closes the session and stores the full transcript.

### 8.3 Client Message Types

The browser may send:

- **Binary audio frames**: `audio/webm;codecs=opus`
- **Text frames**:
  - `{"type": "context_update", "data": {...}}`
  - `{"type": "stop"}`

The backend may transcode browser audio into PCM 16-bit mono at 16 kHz before sending it to the realtime transcription model.

### 8.4 Server Message Types

The backend may send:

- `{"type": "transcript", "text": "..."}`
- `{"type": "insight", ...}`
- `{"type": "error", "message": "..."}`

### 8.5 Important Implementation Rule

The WebSocket handler must stay responsive.

Do **not** block the socket while waiting on transcription or analysis. Use async tasks or background workers inside the process so audio reception and model calls do not freeze each other.

For the prototype, a simple in-process async task model is fine.
Do not require live speaker labels in the realtime loop.

---

## 9. Transcription Service

### 9.1 `services/transcription.py`

**Function:** `async def stream_audio_chunk(chunk: bytes, session_id: str) -> str`

Responsibilities:

- accept a WebM/Opus audio chunk,
- transcode to PCM 16-bit mono at 16 kHz if needed,
- call Mistral Voxtral realtime transcription for the live stream,
- return transcript text for the chunk,
- fail gracefully and return an empty string on error.

### 9.2 Notes

- Use the official `mistralai` Python SDK.
- If the SDK supports true streaming, use it.
- If it only supports chunk-based transcription, that is acceptable for the prototype.
- Keep the function isolated so it can be replaced later if the transcription provider changes.

### 9.3 Post-Session Diarized Transcription

Add a second function for cleanup after recording ends:

**Function:** `async def finalize_diarized_transcript(session_id: str) -> dict`

Responsibilities:

- load the saved audio or accumulated session audio,
- call the offline transcription model with `diarize=true`,
- store the speaker-labeled transcript,
- return a structured diarized transcript payload.

---

## 10. Analysis Service

### 10.1 `services/analysis.py`

**Function:** `async def analyze_transcript(rolling_transcript: str, session_context: dict) -> dict`

Responsibilities:

- load the system prompt template,
- insert session context into the prompt,
- call Mistral Large,
- require a strict JSON response,
- parse and return the structured insight payload.

### 10.2 Insight Schema

The model must return JSON like this:

```json
{
  "speaker_position": "one sentence inferring this delegate's country/bloc stance",
  "speaker_key_claim": "the single most important claim they just made",
  "speaker_tone": "e.g. confrontational / collaborative / evasive / fact-heavy",
  "canada_responses": ["response option 1", "response option 2", "response option 3"],
  "clauses_to_cite": ["any UN resolution, clause, or document Canada should reference"],
  "pressure_points": ["weaknesses or contradictions Canada can press on"]
}
```

### 10.3 Prompt Template File

`prompts/analysis_system.txt` should describe:

- the agenda,
- Canada’s position,
- known bloc positions,
- key arguments,
- any extra context,
- the strict JSON output requirement.

---

## 11. Database Design

Use PostgreSQL for all persistent session data.

### 11.1 Database Tables

```sql
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    full_transcript TEXT DEFAULT '',
    diarized_transcript JSONB DEFAULT '{}'::jsonb,
    session_context JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS transcript_chunks (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    received_at TIMESTAMPTZ NOT NULL,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS insights (
    id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    generated_at TIMESTAMPTZ NOT NULL,
    insight_json JSONB NOT NULL
);
```

### 11.2 Why PostgreSQL

PostgreSQL is the right choice even for the prototype because it gives:

- safer concurrent writes,
- better long-term data handling,
- easier querying for session review,
- JSON support for context snapshots.

### 11.3 `services/session_store.py`

Implement functions for:

- `init_db()`
- `create_session(session_id, session_context)`
- `end_session(session_id, full_transcript)`
- `save_chunk(session_id, text)`
- `save_insight(session_id, insight_json)`
- `get_session_list()`
- `get_session_detail(session_id)`
- `get_latest_context()`
- `update_context(...)`

### 11.4 Context Storage Rule

The current session context should be stored in PostgreSQL, not only in a JSON file.

The JSON file may still exist as a seed or export file, but the database should be the live source of truth for the prototype.

---

## 12. Session Context Model

The session context is the debate knowledge base used for analysis.

### 12.1 Suggested Keys

- `canada_position`: string
- `bloc_positions`: dict of `{country_or_bloc: position_string}`
- `key_arguments`: list of strings
- `additional_context`: string

### 12.2 Example JSON

```json
{
  "canada_position": "Canada supports managed technological transition with strong social safety nets, advocates for international AI governance frameworks, and emphasises reskilling and lifelong learning programs funded by a proposed Digital Dividend Tax on AI-benefiting corporations.",
  "key_arguments": [
    "AI-driven unemployment disproportionately affects developing nations with manufacturing-heavy economies",
    "Canada's own FUTURES Act provides a legislative model for other nations",
    "Universal Basic Income pilots in Canada show measurable poverty reduction outcomes",
    "International cooperation via a proposed UN AI Transition Fund is essential"
  ],
  "bloc_positions": {},
  "additional_context": ""
}
```

### 12.3 Live Updates

The delegate or n8n may update bloc positions during the session.

The backend should merge live updates into the current session context and save them so subsequent analysis uses the latest state.

---

## 13. Admin API

The admin API is intended for private use during the prototype.

### 13.1 Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/admin/context` | Return the current session context |
| POST | `/admin/context` | Replace the current context |
| PATCH | `/admin/context/bloc` | Add or update one bloc position |
| GET | `/admin/sessions` | List all sessions |
| GET | `/admin/sessions/{id}` | Return full session detail |

### 13.2 Prototype Security

For the prototype, these endpoints may remain simple, but they should still sit behind Traefik and ideally be protected by one of:

- a shared API key,
- basic auth at the proxy layer,
- private network access only.

Do not expose the admin API publicly without protection.

---

## 14. Frontend — Single File PWA

### 14.1 Design

The frontend should be a single `index.html` file with:

- dark-mode interface,
- thumb-friendly controls,
- live session timer,
- large Record / Stop control,
- current insight card at the top,
- live transcript below,
- collapsed history of past insights.

### 14.2 Behaviour

On page load:

- connect to the backend WebSocket,
- show connection state,
- allow microphone permission request.

On Record:

- use `navigator.mediaDevices.getUserMedia({ audio: true })`,
- create a `MediaRecorder` with `audio/webm;codecs=opus`,
- send chunks every `CHUNK_DURATION_MS` milliseconds.

On incoming WebSocket messages:

- append transcript text to the live transcript view,
- render insight cards when received,
- display errors in a visible toast or alert area.

### 14.3 PWA Requirements

Include an inline manifest in the HTML so the page can be installed on a phone.

The prototype should remain a **no-build-step** application.

---

## 15. Traefik Setup

Traefik should be used as the reverse proxy in front of the backend.

### 15.1 Responsibilities

- terminate HTTPS,
- support WSS for the WebSocket route,
- route traffic to the FastAPI backend,
- optionally protect `/admin` with middleware,
- keep the backend off the public network.

### 15.2 Routing

The backend should be reachable through Traefik at:

- `/` for the PWA,
- `/ws` for streaming,
- `/admin` for admin APIs.

### 15.3 Prototype Traefik Approach

For the prototype, use whichever Traefik certificate approach is easiest for the test environment:

- local development certificates,
- self-signed certificates,
- or a private hostname with trusted TLS if available.

The key requirement is that the phone browser must connect over HTTPS/WSS.

---

## 16. Docker Setup

### 16.1 Services

The prototype compose stack should include:

- `traefik`
- `backend`
- `postgres`

### 16.2 `backend/Dockerfile`

```dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 16.3 `docker-compose.yml`

Use Docker Compose with:

- backend and postgres on an internal network,
- Traefik exposed on ports 80 and 443,
- persistent PostgreSQL storage under `./data/postgres`.

The backend should not need to publish port 8000 to the host.

---

## 17. Requirements

```text
fastapi>=0.111.0
uvicorn[standard]>=0.30.0
mistralai>=1.0.0
asyncpg>=0.29.0
python-dotenv>=1.0.0
websockets>=12.0
```

Optional:

- `sqlalchemy>=2.0` only if the implementation agent prefers it for async database access.

For the prototype, `asyncpg` is enough and keeps the stack lighter.

---

## 18. Data Flow

```text
1. Browser opens HTTPS page through Traefik.
2. Browser connects to WSS /ws/stream.
3. Backend creates session record and loads current context.
4. User presses Record.
5. MediaRecorder sends 3-second WebM/Opus chunks.
6. Backend transcodes each chunk to PCM 16-bit mono at 16 kHz if needed.
7. Backend forwards each chunk to realtime transcription.
8. Transcript text is appended to rolling context and stored in PostgreSQL.
9. Backend sends transcript updates to the browser.
10. Every analysis interval, backend sends rolling transcript and context to Mistral Large.
11. Structured insight JSON is returned, stored, and pushed to the browser.
12. User presses Stop.
13. Backend finalizes the session and stores the full transcript.
14. Backend runs an offline diarized transcription pass and stores speaker-labeled output.
```

---

## 19. Session Context Example

A starter `session_context.json` file should live in the repo as a seed example.

It should not be the main source of truth once the app is running.

Example:

```json
{
  "canada_position": "Canada supports managed technological transition with strong social safety nets, advocates for international AI governance frameworks, and emphasises reskilling and lifelong learning programs funded by a proposed Digital Dividend Tax on AI-benefiting corporations.",
  "key_arguments": [
    "AI-driven unemployment disproportionately affects developing nations with manufacturing-heavy economies",
    "Canada's own FUTURES Act provides a legislative model for other nations",
    "Universal Basic Income pilots in Canada show measurable poverty reduction outcomes",
    "International cooperation via a proposed UN AI Transition Fund is essential"
  ],
  "bloc_positions": {},
  "additional_context": ""
}
```

---

## 20. n8n Integration

n8n is optional and external to the prototype repo.

Expected uses:

- preload or update context before a session,
- patch bloc positions during a session,
- fetch sessions after debate for debriefing,
- feed transcripts and insights into a post-session summary workflow.

The backend admin API should be enough for n8n to integrate cleanly.

---

## 21. Testing Checklist

Before live use, verify:

- container stack starts cleanly,
- Traefik serves the PWA over HTTPS,
- the phone can grant microphone access,
- WebSocket connects successfully,
- audio chunks are received by the backend,
- transcript text appears within a few seconds,
- insight cards appear during sustained speech,
- diarized transcript is generated after the session ends,
- Stop ends the session cleanly,
- PostgreSQL stores sessions, transcript chunks, and insights,
- admin endpoints return correct data,
- the app survives at least 30 minutes of recording without crashing.

---

## 22. Build Order for the Implementation Agent

Follow this order:

1. scaffold the repo structure and empty files,
2. create `.env.example` and `config.py`,
3. implement PostgreSQL connection helpers in `db.py`,
4. implement `session_store.py`,
5. implement `transcription.py`,
6. write `prompts/analysis_system.txt`,
7. implement `analysis.py`,
8. implement `routers/admin.py`,
9. implement `routers/ws.py`,
10. implement `main.py`,
11. build `frontend/index.html`,
12. add `Traefik` configuration,
13. add `Dockerfile` and `docker-compose.yml`,
14. seed `session_context.json`,
15. run end-to-end tests.

---

## 23. Scope Boundary

This prototype should be focused on:

- a reliable live session loop,
- usable mobile UI,
- basic admin controls,
- persistent session storage,
- easy local or private deployment.

It should **not** try to solve every future production concern yet.

Future production upgrades can add:

- stronger authentication,
- separate worker processes,
- rate limiting,
- queue-based processing,
- richer analytics,
- multi-user support.

---

*End of PRD v2.*
