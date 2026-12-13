# faceattend: build and measurement report

Status on 2026-12-14: the whole system is built and runs end to end on the **dev laptop**. Nothing has
run on the test box (Rocky 9, i7-13700K, RTX 4080 SUPER) yet, and no real camera footage has been
used. So every number below is a dev-laptop number from simulated cameras. The test-box runs that
the targets are defined on are listed under [Limits](#limits).

How to read the numbers:
- **Measured** numbers come from a run whose output is in `bench/results/` or from a gate script; the
  machine is always named.
- **Estimate** marks anything that is not measured. There are few, and each says what it rests on.
- Dev laptop: AMD Ryzen 5 5600H (6 cores / 12 threads), 15.3 GB RAM, NVIDIA GTX 1650 4 GB
  (driver 596.49), Windows 11. Postgres 16 + pgvector from the pgserver wheel, fakeredis, MediaMTX 1.22.1.
- Simulated cameras: `bench/make_clip.py` pastes the same photo of each of 4 people into a 60 s clip
  (8 passes, one person at a time), published through MediaMTX at 1080p main / 720p sub, 10 fps, H.264. People 0 and 1
  are enrolled, 2 and 3 are not. Because a pass shows the very photo that was enrolled, match scores are
  about 0.98. **These runs test the pipeline, speed and load. They say nothing about accuracy.**

## Phases

Each phase as built, with what was measured when it was finished. Gate status per machine is in
[GATES.md](GATES.md).

1. **Foundation.** docker-compose (pgvector/pg16, Redis 7, MediaMTX); Alembic 0001 with the schema,
   an HNSW index on face embeddings, the four change-notification triggers and settings defaults;
   auth (Argon2 hashes, JWT in an HttpOnly cookie, 5 logins/min per IP, admin and viewer roles);
   `create-admin` CLI; React shell. G1 and G2 pass on the laptop's Postgres (pgserver, not Docker).
2. **Face core.** `facecore`: device handling (`--device gpu` exits with code 2 when CUDA cannot run a
   test inference; it never falls back to CPU), SCRFD detectors (det_10g, det_2.5g, det_500m) and YuNet,
   5-point alignment, quality checks (size, detector score, head turn, sharpness), ArcFace embedders
   (w600k_r50, w600k_mbf), a model downloader with sha256 checks, and `selfcheck`. G3, G4 (GTX 1650) and
   G5 pass. Model times are under Results.
3. **Employees and enrollment.** API and pages for list, add, edit, delete, photo checks, a warning when
   the face already belongs to someone else, search by photo, bulk import (CSV + ZIP) with a dry run.
4. **Cameras and live view.** Each camera becomes a MediaMTX path through its control API; test
   connection, snapshot, ROI editor, WebRTC (WHEP) grid behind `/api/media-auth`. The supervisor adds
   and removes camera workers on `cameras_changed` without a restart (G8).
5. **CPU engine.** One process per camera (decode, motion gate, det_500m on the ROI of the 720p
   sub-stream, tracker, crop selection, det_2.5g re-detection on 1080p keyframes for sharper crops)
   and one recogniser process (w600k_r50 sessions, one thread each: the physical cores it may use − 3, at least 2).
   The gallery lives in RAM and follows Postgres LISTEN/NOTIFY (G7). Decision rule, attendance (night
   shifts, late, duplicates within 300 s), unknown-face clusters, overlay and live feed.
6. **GPU engine.** Decoder processes write frames into shared memory (3 slots per camera); one GPU
   process detects (det_10g), tracks and embeds (w600k_r50, batches up to 32) for every camera.
7. **Remaining pages.** Unknown faces (assign, dismiss, new employee), Attendance (edit, CSV export),
   Events, every Settings tab, retention job, notifications (email and webhook, off by default; the
   test buttons were not pressed against any real address).
8. **Benchmark and report.** Simulated cameras, `bench/loadtest.py` (ramp and knee), the gate scripts,
   Playwright flows, `bench/camera_recovery.py`, this report.


## Results

All on the dev laptop, 2026-12-14, unless a line says otherwise.

### Gates

G1, G2, G3, G4 (GTX 1650), G5, G6, G7, G8, G9, G10, G13 and G15 pass on the laptop, with the Windows
equivalents of the commands described in [GATES.md](GATES.md). G12 passes there too, but on short ramps
(below). G11 and G14 cannot run here: G11 needs real clips and a person; G14 needs the production
database, which is only on the server.

### Enrollment and camera changes reach the running engine

| What | Measured | Target | How |
|---|---|---|---|
| New face usable by the engine | max 16 ms over 5 rounds | ≤ 1 s | G7: insert a template, poll the engine's gallery over Redis |
| Removed face gone from the engine | max 17 ms over 5 rounds | ≤ 1 s | G7, same rounds |
| Camera added in the API until live | 8.9 s, same engine pid | ≤ 20 s | G8: sim8 through MediaMTX |

<!-- RECOVERY -->

<!-- MODELS -->

### Memory per process (Windows commit charge)

The first Playwright run crashed camera workers with `cv2.error: Insufficient memory`. Windows had
1.8 GB of commit left out of 25.2 GB: on Windows, numpy's OpenBLAS commits about 350 MB per
process when it starts its thread pool. With `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` and
`MKL_NUM_THREADS=1` set in each package's `__init__` (the engine runs ONNX Runtime, not BLAS, for
the heavy work):

| Process | Before (MB) | After (MB) |
|---|---|---|
| camera worker (each) | 930 | 130 |
| recogniser | 773 | 248 |
| engine supervisor | 791 | 84 |
| API | 994 | 94 |
| `import numpy` alone | 373 | 20 |

Not measured on Linux; the setting applies there too.

## Load ramp

`bench/loadtest.py` starts its own engine and publishes the simulated clip as N cameras. Each step
runs for a fixed time after a warm-up and samples, every 2 s, the engine status and the CPU and
memory of the engine's process tree. The publishers are not counted: they remux and need about
0.01 cores each. Events are matched to the clip's known passes. The knee is the smallest N
where the queue keeps growing for 60 s, p95 time to first ID breaks its target, a camera drops
over 5% of frames, or a camera is not live.

**These are laptop runs at 3 minutes per step; the build prompt asks for 10 on the test box.** Time to
first ID is `decided_at − first_seen_at` for passes by enrolled people that were identified
correctly. Passes by people who are not enrolled are decided 'unknown' only once the embedding
cap is reached (5 on CPU), so their decision time is listed apart.

<!-- RAMP_TABLES -->

## CPU vs GPU

<!-- CPUGPU -->

## Targets

<!-- TARGETS -->

## Limits

What these results do not show, and what is still to run.

**Needs the test box (Rocky 9, i7-13700K, RTX 4080 SUPER).** Every target in the build prompt is defined
there. Still to run there:
- full ramps for both profiles, 10 minutes per step (the laptop ran 3);
- N = 5 pinned to 4 and to 8 cores with `taskset -c`, publishers on other cores or another machine;
- G4 on the 4080;
- a 24 h run for RAM growth;
- G14: record `prod_db.sha256` from the real `office.db` first, then check it at the end.

The i7-13700K has 8 P-cores + 8 E-cores (24 threads) against the laptop's 6 cores, and the 4080
SUPER is several times faster than the GTX 1650. The laptop's knee is therefore a lower bound for
the box, not a prediction of it.

**Needs real footage and a person.** Pass recall vs ground truth, false matches with 1,000 employees +
5,000 distractor faces, and every accuracy number need the recorded clips (at least 3 × 10 min, main
and sub, including a shift change), the offline buffalo_l ground truth in `bench/gt/`, and a person to
review it and create `bench/gt/REVIEWED` (G11). None of that exists yet.

**The simulated clip is easy.**
- Each pass pastes the enrolled photo itself, so scores are about 0.98 and one embedding decides.
  Real passes should score lower. Below 0.60 the rule needs 2 or more agreeing embeddings, so
  expect more embeddings per pass (an expectation, not measured).
- Only one face is on screen at a time per camera. `shift_change` makes every camera show a face
  at the same moment, but it is still one face per camera, not a crowd.
- Real passes, with more faces, blur and lower scores, will cost more CPU per pass than these
  runs show.

**Dev-laptop stand-ins.**
- Postgres comes from the pgserver wheel (no pgcrypto; the migration tolerates that).
- Redis is fakeredis on TCP. Pub/sub had to be patched for Windows; real Redis is not affected.
- MediaMTX runs as the Windows binary; Playwright drove the installed Edge.
- On Windows, killing a process does not kill its children. The engine's children now watch the
  supervisor, notice at once when it is gone, and exit within 5 s (`engine/watchdog.py`). The same holds
  on Linux after a SIGKILL of the supervisor alone; a systemd unit stops the whole group.

**Not built yet, or not measured.**
- `fp16` in the GPU profile is an untested switch.
- Notifications were tested only up to the point of sending. No email or webhook went anywhere.
- RAM over 24 h was not measured. The ramp records engine memory per step, which covers minutes
  only.
