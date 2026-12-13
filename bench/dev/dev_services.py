"""Local stand-ins for Postgres+pgvector and Redis on a dev machine WITHOUT Docker (e.g. Windows).

The real deployment uses docker-compose.yml. This script is only for development laptops:

    python bench/dev/dev_services.py postgres     # Postgres 16 + pgvector from the pgserver wheel
    python bench/dev/dev_services.py redis        # fakeredis TCP server (blocks; run in its own shell)
    python bench/dev/dev_services.py stop

Postgres is copied out of the pgserver wheel into ~/.faceattend-dev/pg (a short path: Postgres on
Windows fails under MAX_PATH-length install dirs) and listens on 127.0.0.1:$POSTGRES_PORT
(default 5433) with the user/password/db from .env.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home() / ".faceattend-dev"
PG_HOME = HOME / "pg"
PG_DATA = HOME / "pgdata"
EXE = ".exe" if os.name == "nt" else ""


def _env() -> dict[str, str]:
    env: dict[str, str] = {}
    for p in (Path(".env"), Path(__file__).resolve().parents[2] / ".env"):
        if p.is_file():
            for line in p.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip())
    env.update({k: v for k, v in os.environ.items() if k.startswith(("POSTGRES_", "REDIS_"))})
    return env


def _bin(name: str) -> str:
    return str(PG_HOME / "bin" / f"{name}{EXE}")


def ensure_pg_install() -> None:
    if not (PG_HOME / "bin" / f"postgres{EXE}").is_file():
        import pgserver  # noqa: F401  (pip install -r requirements-dev.txt)

        src = Path(sys.modules["pgserver"].__file__).parent / "pginstall"
        print(f"copying Postgres from {src} to {PG_HOME}")
        HOME.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, PG_HOME)
    ensure_timezones()


def ensure_timezones() -> None:
    """The pgserver build ships without share/postgresql/timezone, so 'Asia/Kolkata' is unknown to
    SQL. Python's tzdata package has the same compiled (TZif) files: copy them in."""
    dst = PG_HOME / "share" / "postgresql" / "timezone"
    if (dst / "Asia" / "Kolkata").is_file():
        return
    import tzdata

    src = Path(tzdata.__file__).parent / "zoneinfo"
    shutil.copytree(src, dst, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__init__.py", "__pycache__", "*.pyc"))
    print(f"installed time zone data into {dst}")


def postgres() -> None:
    env = _env()
    port = env.get("POSTGRES_PORT", "5433")
    user = env.get("POSTGRES_USER", "faceattend")
    pw = env.get("POSTGRES_PASSWORD", "faceattend")
    db = env.get("POSTGRES_DB", "faceattend")
    ensure_pg_install()
    if not (PG_DATA / "PG_VERSION").is_file():
        pwfile = HOME / "pw.tmp"
        pwfile.write_text(pw)
        try:
            subprocess.run([_bin("initdb"), "-D", str(PG_DATA), "-U", user, "--auth=scram-sha-256",
                            f"--pwfile={pwfile}", "--encoding=UTF8", "--locale=C"], check=True)
        finally:
            pwfile.unlink(missing_ok=True)
    st = subprocess.run([_bin("pg_ctl"), "-D", str(PG_DATA), "status"], capture_output=True)
    if st.returncode != 0:
        log = HOME / "postgres.log"
        subprocess.run([_bin("pg_ctl"), "-D", str(PG_DATA), "-l", str(log), "-w", "start",
                        "-o", f"-p {port} -h 127.0.0.1"], check=True)
    os.environ["PGPASSWORD"] = pw
    for _ in range(30):
        if subprocess.run([_bin("pg_isready"), "-h", "127.0.0.1", "-p", port]).returncode == 0:
            break
        time.sleep(0.5)
    exists = subprocess.run([_bin("psql"), "-h", "127.0.0.1", "-p", port, "-U", user, "-d", "postgres",
                             "-tAc", f"select 1 from pg_database where datname='{db}'"],
                            capture_output=True, text=True).stdout.strip()
    if exists != "1":
        subprocess.run([_bin("createdb"), "-h", "127.0.0.1", "-p", port, "-U", user, db], check=True)
    print(f"POSTGRES_READY postgresql+psycopg://{user}:***@127.0.0.1:{port}/{db}")


def redis() -> None:
    from fakeredis import TcpFakeServer
    from fakeredis._clients._tcp_server import HAS_FCNTL, TCPFakeRequestHandler

    class Handler(TCPFakeRequestHandler):
        # fakeredis makes client sockets non-blocking with fcntl, which Windows lacks; its handler then
        # blocks in readline() and pub/sub messages reach a subscriber only when it sends a command.
        def setup(self) -> None:
            super().setup()
            if not HAS_FCNTL:
                self.connection.setblocking(False)

    port = int(_env().get("REDIS_PORT", "6379"))
    server = TcpFakeServer(("127.0.0.1", port), server_type="redis")
    server.RequestHandlerClass = Handler
    print(f"REDIS_READY redis://127.0.0.1:{port}/0 (fakeredis)", flush=True)
    server.serve_forever()


def stop() -> None:
    if (PG_DATA / "PG_VERSION").is_file():
        subprocess.run([_bin("pg_ctl"), "-D", str(PG_DATA), "-m", "fast", "stop"])


def psql(args: list[str]) -> None:
    env = _env()
    os.environ["PGPASSWORD"] = env.get("POSTGRES_PASSWORD", "faceattend")
    subprocess.run([_bin("psql"), "-h", "127.0.0.1", "-p", env.get("POSTGRES_PORT", "5433"),
                    "-U", env.get("POSTGRES_USER", "faceattend"),
                    "-d", env.get("POSTGRES_DB", "faceattend"), *args])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "postgres"
    {"postgres": postgres, "redis": redis, "stop": stop}.get(cmd, lambda: psql(sys.argv[2:]))()
