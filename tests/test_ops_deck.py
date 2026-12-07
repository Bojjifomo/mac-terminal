"""Unit and HTTP integration tests for Mac Mini 1-Tap Ops Deck."""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ops_deck
import server


def _init_git_repo_with_remote(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    work = tmp_path / "demo-svc"
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@local"], cwd=str(work), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(work), check=True)
    (work / "README.md").write_text("v1\n")
    subprocess.run(["git", "add", "README.md"], cwd=str(work), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(work), check=True)
    subprocess.run(["git", "push", "-u", "origin", "HEAD"], cwd=str(work), check=True, capture_output=True)
    return bare, work


def test_ops_deck_status_pull_logs_and_wal_backup(tmp_path: Path, monkeypatch):
    bare, repo = _init_git_repo_with_remote(tmp_path)

    # Create a real WAL SQLite DB & log file inside the service repo
    data_dir = repo / "data"
    data_dir.mkdir()
    db_file = data_dir / "saku.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE tx (id INT PRIMARY KEY, amount INT);")
    conn.execute("INSERT INTO tx VALUES (1, 55000);")
    conn.commit()
    conn.close()

    log_file = data_dir / "saku.log"
    log_file.write_text("line1 info\nline2 warn\nline3 error sample\n")

    # Open a dummy local TCP socket to verify port probe
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    open_port = sock.getsockname()[1]

    cfg_file = tmp_path / "ops_services.json"
    cfg_file.write_text(json.dumps([
        {
            "id": "demo-svc",
            "name": "Demo Service",
            "domain": "Finance",
            "path": str(repo),
            "port": open_port,
            "log_rel_paths": ["data/saku.log"],
            "db_rel_paths": ["data/saku.db"],
        }
    ]))
    backup_root = tmp_path / "backups"
    monkeypatch.setenv("MAC_OPS_CONFIG", str(cfg_file))
    monkeypatch.setenv("MAC_OPS_BACKUP_DIR", str(backup_root))

    try:
        # 1. Status check
        st = ops_deck.get_status()
        assert st["ok"] is True
        assert st["summary"]["online"] == 1
        svc = st["services"][0]
        assert svc["state"] == "online"
        assert svc["port_open"] is True
        assert svc["git"]["is_git"] is True
        assert svc["git"]["dirty"] is False

        # 2. Push a new commit to bare remote via a second clone, then test pull_service
        pusher = tmp_path / "pusher"
        subprocess.run(["git", "clone", str(bare), str(pusher)], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@local"], cwd=str(pusher), check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(pusher), check=True)
        (pusher / "README.md").write_text("v2\n")
        subprocess.run(["git", "commit", "-am", "v2"], cwd=str(pusher), check=True)
        subprocess.run(["git", "push"], cwd=str(pusher), check=True, capture_output=True)

        pulled = ops_deck.pull_service("demo-svc")
        assert pulled["ok"] is True
        assert pulled["updated"] is True
        assert (repo / "README.md").read_text().strip() == "v2"

        # 3. Tail logs & Copy-for-AI diagnostic bundle
        logs = ops_deck.tail_logs("demo-svc", lines=10)
        assert logs["ok"] is True
        assert logs["line_count"] == 3
        assert "Mac Mini Diagnostic Bundle: Demo Service" in logs["ai_bundle"]
        assert "line3 error sample" in logs["ai_bundle"]

        # 4. WAL-safe SQLite hot backup
        bk = ops_deck.backup_databases()
        assert bk["ok"] is True
        assert bk["count"] == 1
        bk_path = Path(bk["backed_up"][0]["backup"])
        assert bk_path.is_file()
        vconn = sqlite3.connect(str(bk_path))
        assert vconn.execute("SELECT amount FROM tx WHERE id=1").fetchone()[0] == 55000
        vconn.close()
    finally:
        sock.close()


def test_ops_http_routes_require_token(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "ops_services.json"
    cfg_file.write_text(json.dumps([{"id": "missing-svc", "name": "Missing", "path": str(tmp_path / "nope")}]))
    monkeypatch.setenv("MAC_OPS_CONFIG", str(cfg_file))

    server.Handler.token = "secret-ops-tok"
    server.Handler.name = "Test Mac"
    httpd = server.Server(("127.0.0.1", 0), server.Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # Static /ops page loads
        with urllib.request.urlopen(f"{base}/ops", timeout=5) as r:
            html = r.read().decode("utf-8")
            assert "Mac Mini Ops Deck" in html

        # Unauthorized API call returns 401
        try:
            urllib.request.urlopen(f"{base}/api/ops/status", timeout=5)
            assert False, "Expected HTTP 401 without token"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        # Authorized status call returns 200
        with urllib.request.urlopen(f"{base}/api/ops/status?token=secret-ops-tok", timeout=5) as r:
            st = json.load(r)
            assert st["ok"] is True
            assert st["services"][0]["id"] == "missing-svc"

        # Authorized logs call returns 200
        with urllib.request.urlopen(f"{base}/api/ops/logs?service=missing-svc&token=secret-ops-tok", timeout=5) as r:
            lg = json.load(r)
            assert lg["ok"] is True
            assert "Diagnostic Bundle" in lg["ai_bundle"]
    finally:
        httpd.shutdown()
        httpd.server_close()
