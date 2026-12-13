#!/usr/bin/env bash
# Simulated cameras with ffmpeg (Rocky box): loop-publish the test clips into MediaMTX as
# sim<i> / sim<i>_sub with stream copy. Usage: bench/sim_cameras.sh 5
# Same as bench/sim_cameras.py (PyAV, works on any OS). Needs ENGINE_MEDIA_TOKEN in .env.
set -euo pipefail
N=${1:-4}
STAGGER=${STAGGER:-7}
cd "$(dirname "$0")/.."
TOKEN=$(grep -E '^ENGINE_MEDIA_TOKEN=' .env | cut -d= -f2-)
AUTH="engine:${TOKEN}"
RTSP=${MEDIAMTX_RTSP:-rtsp://127.0.0.1:8554}
HOST=${RTSP#rtsp://}
[ -f bench/clips/sim_main.mp4 ] || python bench/make_clip.py
pids=()
for i in $(seq 1 "$N"); do
  for s in "" "_sub"; do
    clip=bench/clips/sim_main.mp4; [ -n "$s" ] && clip=bench/clips/sim_sub.mp4
    ( sleep $(( (i - 1) * STAGGER )); exec ffmpeg -hide_banner -loglevel error -re -stream_loop -1 -i "$clip" \
        -c copy -f rtsp -rtsp_transport tcp "rtsp://${AUTH}@${HOST}/sim${i}${s}" ) &
    pids+=($!)
  done
done
echo "publishing $N simulated cameras (sim1..sim$N); Ctrl-C to stop"
trap 'kill ${pids[*]} 2>/dev/null' INT TERM
wait
