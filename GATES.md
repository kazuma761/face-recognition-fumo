# Gates: face recognition attendance system (R&D)
OWNS: faceattend/**
Scope: Postgres + pgvector store, face enrollment, recognition engine with separate CPU and GPU profiles, MediaMTX camera relay, React dashboard, benchmarks and report. Production Visitor-app is never modified.

Every CHECK runs from the repo root (the build prompt's `faceattend/`). The helper scripts in
`bench/gates/` print exactly the EXPECT token on success; their measurements go to stderr.
G11 is done by a person, not the build.

- [ ] G1: Postgres has pgvector
  CHECK: docker compose exec -T postgres psql -U faceattend -d faceattend -tAc "select case when exists(select 1 from pg_extension where extname='vector') then 'PGVECTOR_OK' end"
  EXPECT: PGVECTOR_OK
- [ ] G2: Change-notification triggers exist
  CHECK: docker compose exec -T postgres psql -U faceattend -d faceattend -tAc "select case when count(*)=4 then 'TRIGGERS_OK' end from pg_trigger where tgname in ('face_templates_notify','employees_status_notify','cameras_notify','settings_notify')"
  EXPECT: TRIGGERS_OK
- [ ] G3: Face core runs on CPU only
  CHECK: venv-cpu/bin/python -m facecore.selfcheck --device cpu
  EXPECT: PROVIDERS=CPUExecutionProvider SELFCHECK_OK
- [ ] G4: Face core runs on GPU
  CHECK: venv-gpu/bin/python -m facecore.selfcheck --device gpu
  EXPECT: PROVIDERS=CUDAExecutionProvider SELFCHECK_OK
- [ ] G5: GPU mode refuses to fall back to CPU silently
  CHECK: bash -c "CUDA_VISIBLE_DEVICES= venv-gpu/bin/python -m facecore.selfcheck --device gpu; echo EXIT=$?"
  EXPECT: EXIT=2
- [ ] G6: Unit and integration tests pass
  CHECK: bash -c "cd backend && ../venv-cpu/bin/python -m pytest -q tests && echo TESTS_OK"
  EXPECT: TESTS_OK
- [ ] G7: A new face reaches the running engine within 1 s, and a removed one leaves within 1 s
  CHECK: venv-cpu/bin/python bench/gates/enroll_latency.py
  EXPECT: ENROLL_PROPAGATION_OK
- [ ] G8: A camera added in the API is live in the engine within 20 s, with no restart
  CHECK: venv-cpu/bin/python bench/gates/camera_live.py
  EXPECT: CAMERA_LIVE_OK
- [ ] G9: End-to-end dashboard flows pass
  CHECK: bash -c "cd frontend && npx playwright test && echo E2E_OK"
  EXPECT: E2E_OK
- [ ] G10: Only one engine can run at a time
  CHECK: venv-cpu/bin/python bench/gates/single_engine.py
  EXPECT: SINGLE_ENGINE_OK
- [ ] G11: Ground truth reviewed by a person
  CHECK: bash -c "test -f bench/gt/REVIEWED && echo GT_OK"
  EXPECT: GT_OK
- [ ] G12: Load ramp done for both profiles, knee found for each
  CHECK: python3 -c "import json;r=json.load(open('bench/results/summary.json'));assert all(d in r and 'knee' in r[d] and 'targets' in r[d] for d in ('cpu','gpu'));print('BENCH_OK')"
  EXPECT: BENCH_OK
- [ ] G13: Report has every required section
  CHECK: python3 -c "t=open('REPORT.md').read();[t.index(h) for h in ('## Results','## Load ramp','## CPU vs GPU','## Targets','## Limits')];print('REPORT_OK')"
  EXPECT: REPORT_OK
- [ ] G14: Production database untouched
  CHECK: bash -c "sha256sum -c bench/gates/prod_db.sha256 >/dev/null && echo PROD_UNTOUCHED"
  EXPECT: PROD_UNTOUCHED
- [ ] G15: No camera passwords committed
  CHECK: bash -c "git grep -nE 'rtsp://[^@ :/]+:[^@ ]+@' -- . ':!*.example'; test $? -eq 1 && echo NO_SECRETS"
  EXPECT: NO_SECRETS

## Status

The boxes above are ticked only on the test box (Rocky Linux, RTX 4080 SUPER). What has been run
so far was run on the dev laptop (Windows 11, 6-core / 12-thread CPU, 16 GB, GTX 1650), with the
Windows equivalents of the commands: `venv-cpu/Scripts/python.exe` for `venv-cpu/bin/python`, and
Postgres from `bench/dev/dev_services.py` (no Docker there), so G1/G2 used its `psql` instead of
`docker compose exec`.

| Gate | Dev laptop, 2026-12-14 | Still needed on the test box |
|------|------------------------|------------------------------|
| G1 | PGVECTOR_OK | run as written (Docker) |
| G2 | TRIGGERS_OK | run as written |
| G3 | PROVIDERS=CPUExecutionProvider SELFCHECK_OK | run as written |
| G4 | PROVIDERS=CUDAExecutionProvider SELFCHECK_OK (GTX 1650) | run on the RTX 4080 SUPER |
| G5 | EXIT=2 (`CUDA_VISIBLE_DEVICES=-1` under Git Bash) | run as written |
| G6 | TESTS_OK (48 tests) | run as written |
| G7 | ENROLL_PROPAGATION_OK: add max 16 ms, remove max 17 ms | run as written |
| G8 | CAMERA_LIVE_OK: live after 8.9 s, same engine pid | run as written |
| G9 | E2E_OK (3 flows, installed Edge) | `npx playwright install chromium` first |
| G10 | SINGLE_ENGINE_OK | run as written |
| G11 | not done: needs real clips and a person to review `bench/gt` | record clips, build ground truth, **a person reviews** |
| G12 | see REPORT.md: short ramps (3 min per step) on the laptop | full ramp, 10 min per step, both profiles |
| G13 | REPORT_OK | update REPORT.md with the test box numbers |
| G14 | cannot run: the production database is not on this laptop | record the hash in Phase 1 (below), then check |
| G15 | NO_SECRETS | run as written |

G14: before anything else on the test box, record the hash of the production database the
build must never touch:

    sha256sum ../extracted/Visitor-app/office.db > bench/gates/prod_db.sha256

Nothing in this repo opens that file.

G15's pattern is written here as `[^@ :/]` rather than the build prompt's `[^:/@ ]`. Both match
the same URLs, but the prompt's spelling matches its own text, so G15 would fail on this file.
