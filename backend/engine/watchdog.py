"""Child processes stop when the supervisor is gone.

On Windows, killing the supervisor (TerminateProcess) does not stop its spawned children, and on
Linux a SIGKILL does not either; without this they would keep decoding and holding memory.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import threading

log = logging.getLogger("engine.watchdog")


def watch_parent(stop_evt, grace_s: float = 5.0, every_s: float = 1.0) -> None:
    parent = mp.parent_process()
    if parent is None:
        return

    def run() -> None:
        while True:
            parent.join(every_s)
            if not parent.is_alive():
                log.warning("supervisor (pid %s) is gone; stopping pid %s", parent.pid, os.getpid())
                try:
                    stop_evt.set()
                except Exception:
                    pass
                threading.Event().wait(grace_s)
                os._exit(0)

    threading.Thread(target=run, daemon=True, name="parent-watchdog").start()
