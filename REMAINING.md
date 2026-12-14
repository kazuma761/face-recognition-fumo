# What is left

State on 2026-12-14. Everything built so far is on `main`. The system works end to end on the dev
laptop with the CPU engine. The items below are still open.

## On the dev laptop

1. **GPU engine: the newest camera never goes live.** In the GPU ramp on the GTX 1650
   (`bench/results/ramp_gpu.json`), from 2 cameras on, the most recently added camera never
   reported `live`, so the knee is recorded as 2. From 6 cameras on, cameras also dropped 19–40% of
   frames, and recall fell to 0.75–0.87. Time to first ID itself was fast (p95 0.14–0.23 s). The
   cause is not known yet. Look first at:
   - the decoder process of the last camera (`run_decoder` in `backend/engine/gpu_infer.py`),
     especially whether the GPU process attaches to its shared-memory ring;
   - the per-camera dropped-frame accounting added in `gpu_infer.py` and `supervisor.py`. It had
     never run live before this ramp.

   After the fix, re-run: `venv-gpu python bench/loadtest.py --profile gpu --minutes 3`.
2. **Camera recovery test.** `bench/camera_recovery.py` is written but has not been run. Start a CPU
   engine first. The target is live again ≤ 15 s after the camera returns. The spec's reconnect backoff
   (1, 2, 5, then 10 s) plus MediaMTX's own 5 s retry may miss that after long outages. If so, report
   it as a finding and keep the backoff as the spec gives it.
3. **Model timings.** Run `python -m facecore.selfcheck --device cpu` and `--device gpu`, and save the
   output as `bench/results/selfcheck_cpu.txt` and `selfcheck_gpu.txt`.
4. **Finish REPORT.md.** Five placeholders (`<!-- ... -->`) are still empty:
   - RECOVERY: from item 2.
   - MODELS: from item 3.
   - RAMP_TABLES: paste the output of `python bench/report_tables.py`.
   - CPUGPU.
   - TARGETS.

   Every number must be measured or marked as an estimate.
5. **Re-check after the last engine changes.** Re-run these after the core-count and GPU
   dropped-frame changes:
   - `cd backend && python -m pytest -q tests` (G6);
   - the Playwright flows (G9);
   - G13 and G15.

   Then start the normal CPU engine again; the load ramps left it stopped.

## Only on the test box (Rocky 9, i7-13700K, RTX 4080 SUPER) or with a person

- **G14:** before anything else there, run
  `sha256sum ../extracted/Visitor-app/office.db > bench/gates/prod_db.sha256`. Check it at the end.
- **G4** on the RTX 4080 SUPER.
- **Full load ramps** for both profiles at 10 min per step. Then run N = 5 pinned to 4 and to 8 cores
  with `taskset -c`, with the publishers on other cores. The laptop ran 3 min per step.
- **G11:** record at least 3 clips of 10 min from the real cameras, main and sub, including a shift
  change. Build the buffalo_l ground truth in `bench/gt/`. A person reviews it and creates
  `bench/gt/REVIEWED`.
- **Accuracy:** pass recall against the reviewed ground truth (target ≥ 95% CPU, ≥ 97% GPU). False
  matches with 1,000 employees plus 5,000 distractor faces (target 0).
- **24 h run** for RAM growth (target < 5%).

## Laptop results so far (3 min per step, simulated clip; not accuracy results)

| Run | Result |
|---|---|
| CPU, 5 cameras, staggered | p95 time to first ID 0.49 s (target 2 s), engine 1.39 cores (target 3), recall 1.0, 0 false accepts |
| CPU, 5 cameras, shift change | p95 0.50 s (target 5 s), 1.58 cores |
| CPU, 5 cameras on 4 / 8 logical CPUs | p95 0.42 s / 0.44 s, 1.16 / 1.32 cores |
| CPU knee | 12 cameras (a camera dropped 8% of frames); 10 cameras still passed |
| GPU (GTX 1650) knee | 2 cameras, from the bug in item 1, not real capacity |
| Face added / removed until the engine has it (G7) | 16 ms / 17 ms (target 1 s) |
| Camera added until live (G8) | 8.9 s (target 20 s) |

Gates that pass on the laptop: G1–G10, G13, G15. G12 passes only on paper until the GPU bug is fixed.
