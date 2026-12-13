# faceattend: face recognition attendance (R&D)

Recognises employees walking past existing CCTV cameras and records attendance. One engine reads
every camera through a MediaMTX relay, finds and tracks faces, and matches them against the
enrolled faces it holds in memory. It runs in one of two profiles: **CPU** (no GPU needed) or
**GPU** (NVIDIA, CUDA 12). A React dashboard shows the live cameras with labels, the recognition
feed, attendance, unknown faces and settings.

This is a research build. It never touches the production Visitor-app, its database or its
cameras' settings: cameras are read through the relay only. Notifications are off until an admin
turns them on.

- What is measured, and what is not yet: [REPORT.md](REPORT.md)
- Acceptance gates and where each one has run: [GATES.md](GATES.md)
- Build log and next steps: [PROGRESS.md](PROGRESS.md)

## Layout

    backend/app        FastAPI: auth, employees + enrollment, cameras, attendance, events, unknowns, settings, /ws/live
    backend/facecore   detection (SCRFD / YuNet), alignment, quality checks, ArcFace embeddings, model downloader, selfcheck
    backend/engine     supervisor, camera workers (CPU) or decoders + GPU process, tracker, scheduler, gallery, decision, attendance
    backend/migrations Alembic (schema, HNSW index, change-notification triggers, default settings)
    frontend           Vite + React dashboard, Playwright flows in frontend/e2e
    bench              simulated cameras, load ramp, gate scripts, results
    data               face photos, crops, snapshots (git-ignored)

## Setup on the test box (Rocky 9, RTX 4080 SUPER)

Needs Docker with compose, Python 3.12, Node 20+, and an NVIDIA driver that supports CUDA 12 (the
CUDA runtime and cuDNN come from pip wheels). Port 8080 is taken there, so the API uses 8091.

    git clone https://github.com/kazuma761/face-recognition-fumo faceattend   # next to extracted/
    cd faceattend
    sha256sum ../extracted/Visitor-app/office.db > bench/gates/prod_db.sha256  # G14, before anything else

    cp .env.example .env        # then fill in fresh secrets: see the comments in the file
    docker compose up -d        # postgres + pgvector, redis, mediamtx

    python3.12 -m venv venv-cpu && venv-cpu/bin/pip install -r requirements-cpu.txt -r requirements-dev.txt
    python3.12 -m venv venv-gpu && venv-gpu/bin/pip install -r requirements-gpu.txt
    # never install onnxruntime and onnxruntime-gpu into the same venv

    venv-cpu/bin/python -m facecore.models download   # into ~/.insightface/models; skips what is there
    venv-cpu/bin/python -m facecore.models verify     # sha256 against the manifest
    venv-gpu/bin/python -m facecore.selfcheck --device gpu   # PROVIDERS=CUDAExecutionProvider SELFCHECK_OK

    venv-cpu/bin/alembic -c backend/alembic.ini upgrade head
    venv-cpu/bin/python -m app.cli create-admin --email admin@local   # prompts for the password

    (cd backend && ../venv-cpu/bin/uvicorn app.main:app --host 127.0.0.1 --port 8091)   # API: always venv-cpu
    (cd backend && ../venv-cpu/bin/python -m engine --device cpu)                       # CPU engine
    (cd backend && ../venv-gpu/bin/python -m engine --device gpu)                       # or GPU, never both
    cd frontend && npm ci && npm run dev                                                # dashboard on :5173

The models are not in git. `python -m facecore.models download` fetches any that are missing
(detectors and recognisers from the InsightFace buffalo packs, and YuNet) and checks their hashes, so a fresh box only needs
that one command. `FACE_MODELS_DIR` moves them elsewhere.

Only one engine runs at a time: a second one exits with code 3 and prints `ENGINE_ALREADY_RUNNING`.
Choosing GPU on a box where CUDA cannot run exits with code 2; it never falls back to the CPU quietly.

Cameras are added in the dashboard (Cameras > Add camera) with their RTSP URLs. The URLs are stored
encrypted; the engine reads each camera through MediaMTX, and browsers watch through MediaMTX
WebRTC after the API checks their session. Never put a camera URL with its password in a file
that goes to git.

## Development on Windows (no Docker)

The dev laptop ran everything without Docker; [PROGRESS.md](PROGRESS.md) has the details.

- Venvs at short paths (Windows MAX_PATH): `%USERPROFILE%\.faceattend-dev\venv-cpu` and `venv-gpu`.
- Postgres 16 + pgvector: `python bench/dev/dev_services.py postgres` (pgserver wheel, 127.0.0.1:5433).
- Redis: `python bench/dev/dev_services.py redis` (fakeredis on 6379, patched so pub/sub works on Windows).
- MediaMTX: the Windows binary, `mediamtx.exe mediamtx.yml` from the repo root.
- GPU venv: keep `nvidia-cudnn-cu12==9.10.2.21` (the pin in requirements-gpu.txt); cuDNN 9.29 fails on the GTX 1650.

## Simulated cameras and tests

    python bench/make_clip.py                      # once: bench/clips/sim_main.mp4 + sim_sub.mp4 + sim_truth.json
    python bench/sim_cameras.py --count 2          # publishes sim1, sim2 (and _sub) to MediaMTX in a loop
    ADMIN_PASSWORD=... python bench/dev/seed_sim.py --email admin@local --password-env ADMIN_PASSWORD \
        --enroll 0,1 --cameras 2                   # enrols SIM0, SIM1; adds cameras for sim1, sim2
    python bench/eval_sim.py --since <iso time>    # scores the events against the clip

    cd backend && ../venv-cpu/bin/python -m pytest -q tests                 # G6

    # G9: stack running (API, engine, MediaMTX, Redis, Postgres); an admin for the tests in .env:
    #   E2E_EMAIL=...  E2E_PASSWORD=...   (create it with app.cli create-admin)
    cd frontend && npx playwright install chromium && npx playwright test
    # on Windows the tests use the installed Edge; PW_CHANNEL=chrome or chromium picks another

    python bench/gates/enroll_latency.py   # G7
    python bench/gates/camera_live.py      # G8
    python bench/gates/single_engine.py    # G10

## Load ramp

    venv-cpu/bin/python bench/loadtest.py --profile cpu      # N = 1,2,4,5,6,8 cameras, 10 min each
    venv-gpu/bin/python bench/loadtest.py --profile gpu
    venv-cpu/bin/python bench/loadtest.py --profile cpu --steps 5 --cores 0-3 --tag cores4

The ramp starts its own engine (stop any other first), publishes the simulated clip as many
cameras, and finds the knee: the first N where the queue keeps growing, time to first ID breaks
its target, or a camera drops frames. Results go to `bench/results/`.
