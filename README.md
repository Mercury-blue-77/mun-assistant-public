# MUN AI Session Assistant

Prototype implementation of a phone-friendly MUN debate assistant with a Dockerized frontend, API backend, and PostgreSQL.

## Repository Layout

- `backend/` FastAPI application and Python tooling
- `frontend/` static HTML app served by nginx
- `compose.yml` shared service definitions
- `compose.dev.yml` local-only ports, bind mounts, and reload-friendly settings
- `compose.prod.yml` VPS-only Traefik labels and network attachment
- `.env.example` environment template for local and production configuration

## Architecture

- The frontend and backend are separate containers.
- The frontend reads API and WebSocket endpoints from runtime environment variables in `config.js`.
- The backend exposes its internal container port normally and does not know about Traefik.
- Traefik labels exist only in `compose.prod.yml`.
- Local development uses `127.0.0.1` port bindings only and does not require TLS.

## Local Development

1. Copy `.env.example` to `.env`.
2. Fill in `MISTRAL_API_KEY`.
3. Keep the local defaults:
   `FRONTEND_API_BASE_URL=http://127.0.0.1:8000`
   `FRONTEND_WS_BASE_URL=ws://127.0.0.1:8000`
   `CORS_ORIGINS=http://localhost:8080,http://127.0.0.1:8080`
4. Start the local stack:

```bash
docker compose -f compose.yml -f compose.dev.yml up --build
```

5. Open `http://localhost:8080`.
6. Reach the backend directly at `http://localhost:8000`.

## Production on the VPS

Traefik is treated as existing infrastructure on the server. This project only joins the external `traefik` Docker network and provides labels in the production override.

1. Set production values in `.env` on the VPS:
   `FRONTEND_API_BASE_URL=https://<your-frontend-domain>/api`
   `FRONTEND_WS_BASE_URL=wss://<your-frontend-domain>/api`
   `CORS_ORIGINS=https://<your-frontend-domain>`
   `TRAEFIK_FRONTEND_HOST=<your-frontend-domain>`
   `TRAEFIK_API_PREFIX=/api`
   `TRAEFIK_CERT_RESOLVER=mytlschallenge`
2. Deploy with:

```bash
docker compose -f compose.yml -f compose.prod.yml up -d --build
```

3. Traefik terminates HTTPS and routes traffic to the internal frontend and backend container ports.
4. The backend is exposed behind the same public host under the `/api` prefix, and Traefik strips that prefix before forwarding to FastAPI.

## Git Workflow

The VPS copy should become a Git checkout instead of a manually copied directory.

1. Create a feature branch locally.
2. Run validation locally.
3. Commit every change.
4. Push the branch and merge approved changes to the main deployment branch.
5. On the VPS, fetch and check out a known commit before restarting containers.

Example deploy sequence on the VPS:

```bash
git fetch origin
git checkout <approved-commit-sha>
docker compose -f compose.yml -f compose.prod.yml up -d --build
```

Rollback is the same process with the previous known-good commit SHA.

## Validation Before Deploy

Backend checks:

```bash
python -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt
python -m ruff format --check backend
python -m ruff check backend
python -m mypy backend
```

Compose and image validation:

```bash
docker compose -f compose.yml -f compose.dev.yml config
docker compose -f compose.yml -f compose.prod.yml config
docker compose -f compose.yml -f compose.dev.yml build
```

Basic smoke test:

```bash
docker compose -f compose.yml -f compose.dev.yml up -d --build
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8080/
docker compose -f compose.yml -f compose.dev.yml down
```

## Current Remote State

As of April 11, 2026, the VPS directory at `/home/michael/sandbox/mun-assistant` is not a Git repository yet and still uses the old single `docker-compose.yml` workflow. Convert that directory to a real clone from `https://github.com/Mercury-blue-77/mun-assistant.git` before treating Git as the deployment source of truth.

## Notes

- The backend uses `ffmpeg` to transcode incoming audio before sending it to the realtime transcription API.
- If `ADMIN_API_KEY` is set, send it as `x-api-key` to `/admin/*`.
- Local development no longer assumes the frontend and backend share one origin.
