# Build progress

Spec: "Face recognition attendance system: build prompt" (PDF, Dec 14 2026).
The project lives at the repo root (clone it as `faceattend/`, next to `extracted/`).

## Done
- [x] Repo layout, requirements (base / cpu / gpu / dev), .env.example, .gitignore, .gitattributes
- [x] docker-compose.yml (pgvector/pgvector:pg16, redis:7, bluenviron/mediamtx), mediamtx.yml
- [x] Alembic migration 0001: full schema, HNSW indexes, 4 notify triggers, settings defaults (G1, G2 pass locally)
- [x] facecore: device.py (CPU/GPU, exit code 2, no silent fallback), detect.py (SCRFD via insightface `session=` or vendored, YuNet), align.py, quality.py, embed.py, analyze.py, models.py (downloader), selfcheck.py (G3 passes locally)

## Next
- Phase 1 rest: auth, create-admin CLI, FastAPI app, React shell
- Phase 3+: employees/enrollment API, cameras + MediaMTX, engine, dashboard pages, tests

## Dev setup on this Windows laptop (no Docker)
- Paths: the session folder is very long, so Windows hits MAX_PATH loading DLLs. The venvs live at
  `%USERPROFILE%\.faceattend-dev\venv-cpu` and `venv-gpu` (short paths).
- Postgres 16 + pgvector: `python bench/dev/dev_services.py postgres` (copies the pgserver wheel's Postgres to
  `%USERPROFILE%\.faceattend-dev\pg`, listens on 127.0.0.1:5433). pgcrypto is not in that bundle; the migration tolerates it.
- Redis: `python bench/dev/dev_services.py redis` (fakeredis TCP server on 6379).
- Models: `python -m facecore.models download` -> `%USERPROFILE%\.insightface\models\<pack>\` (also on the 4080 box).

## Measured on the dev laptop (Ryzen 5 5600H, CPU EP, ORT default threads, 1280x886 sample)
det_10g 96 ms, det_2.5g 34 ms, det_500m 15 ms, YuNet 17 ms (all at 640); w600k_r50 43 ms/face, w600k_mbf 6.5 ms/face.

## Known issues / notes
- insightface 0.7.3 has no Windows wheel; facecore uses a vendored copy of SCRFD/ArcFace pre/post-processing there
  (same ONNX files). On Linux requirements install insightface and facecore uses its classes with `session=`.
