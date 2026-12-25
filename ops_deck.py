"""Mac Mini 1-Tap Ops Deck backend (stdlib-only, safe whitelisted operations).

Provides mobile-friendly service health checks, safe `git pull --ff-only`,
user-space `launchctl kickstart` restarts, structured log tailing ("Copy for AI"),
and WAL-safe SQLite hot backups for the Bojjifomo Mac mini stack.

Override the service registry by creating `~/.mac-remote/ops_services.json`
(or setting `MAC_OPS_CONFIG` env var) with a JSON list of service definitions.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any


DEFAULT_SERVICES: list[dict[str, Any]] = [
    {
        "id": "lp-terminal",
        "name": "LP-Terminal (3-Chain)",
        "domain": "Trading",
        "port": 8899,
        "repo_names": ["LP-Terminal", "lp-terminal"],
        "launchd_hints": ["lp-terminal", "lp_terminal"],
        "log_rel_paths": ["data/activity_log.jsonl", "data/lp_terminal.log"],
        "db_rel_paths": [],
    },
    {
        "id": "briefing-desk",
        "name": "Morning Desk & Signals",
        "domain": "Trading",
        "port": 8800,
        "repo_names": ["crypto-signal-btc-hype"],
        "launchd_hints": ["briefing", "cryptomonitor", "crypto-signal"],
        "log_rel_paths": ["data/briefing.log", "briefing.log"],
        "db_rel_paths": ["data/monitor.db"],
    },
    {
        "id": "saku",
        "name": "Saku (Personal Finance)",
        "domain": "Finance",
        "port": 3000,
        "repo_names": ["personal-finance", "saku"],
        "launchd_hints": ["saku", "personal-finance"],
        "log_rel_paths": ["data/saku.log", "logs/saku.log"],
        "db_rel_paths": ["data/saku.db"],
    },
    {
        "id": "fund",
        "name": "Fund (Net Worth & IPS)",
        "domain": "Finance",
        "port": None,
        "repo_names": ["fund"],
        "launchd_hints": ["fund"],
        "log_rel_paths": ["fund.log"],
        "db_rel_paths": ["fund.db", "data/fund.db"],
    },
    {
        "id": "higround",
        "name": "Higround (Finance & Run Club)",
        "domain": "Higround",
        "port": None,
        "repo_names": ["Higround"],
        "launchd_hints": ["higround"],
        "log_rel_paths": ["finance/data/weekly_brief.log"],
        "db_rel_paths": [],
    },
    {
        "id": "higround-rnd",
        "name": "Higround R&D Menu",
        "domain": "Higround",
        "port": None,
        "repo_names": ["higround-rnd"],
        "launchd_hints": ["higround-rnd"],
        "log_rel_paths": [],
        "db_rel_paths": [],
    },
    {
        "id": "elysium-wallet-finder",
        "name": "Elysium Wallet Finder",
        "domain": "Trading",
        "port": 8502,
        "repo_names": ["elysium-wallet-finder", "elysium_wallet_finder"],
        "launchd_hints": ["elysium-wallet", "elysium_wallet"],
        "log_rel_paths": ["data/worker.log"],
        "db_rel_paths": ["data/wallets.db"],
    },
    {
        "id": "rh-wallet-finder",
        "name": "RH Wallet Finder",
        "domain": "Trading",
        "port": 8501,
        "repo_names": ["rh-wallet-finder", "rh_wallet_finder"],
        "launchd_hints": ["rh-wallet", "rh_wallet"],
        "log_rel_paths": ["data/worker.log"],
        "db_rel_paths": ["data/wallets.db"],
    },
    {
        "id": "mac-terminal",
        "name": "Mac Terminal & Ops Deck",
        "domain": "Infra",
        "port": int(os.environ.get("MAC_REMOTE_PORT", "8787")),
        "repo_names": ["mac-terminal"],
        "launchd_hints": ["mac-terminal", "mac-remote"],
        "log_path": str(Path(os.environ.get("MAC_REMOTE_HOME", Path.home() / ".mac-remote")) / "mac-remote.log"),
        "log_rel_paths": [],
        "db_rel_paths": [],
    },
]


def _default_config_path() -> Path:
    env_p = os.environ.get("MAC_OPS_CONFIG", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    base = Path(os.environ.get("MAC_REMOTE_HOME", Path.home() / ".mac-remote"))
    return base / "ops_services.json"


def _default_backup_root() -> Path:
    env_p = os.environ.get("MAC_OPS_BACKUP_DIR", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    base = Path(os.environ.get("MAC_REMOTE_HOME", Path.home() / ".mac-remote"))
    return base / "backups"


def _scan_roots() -> list[Path]:
    env_roots = os.environ.get("MAC_OPS_ROOTS", "").strip()
    if env_roots:
        return [Path(p).expanduser() for p in env_roots.split(os.pathsep) if p.strip()]
    home = Path.home()
    return [
        home / "Projects/src",
        home / "Projects",
        home / "Bojjifomo",
        home / "Code",
        home,
    ]


def load_services() -> list[dict[str, Any]]:
    """Load service definitions from custom ops_services.json or built-in defaults."""
    cfg_path = _default_config_path()
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except (OSError, ValueError):
            pass
    return [dict(s) for s in DEFAULT_SERVICES]


def _resolve_repo_path(svc: dict[str, Any]) -> Path | None:
    if svc.get("path"):
        p = Path(str(svc["path"])).expanduser()
        return p if p.is_dir() else None
    if svc.get("id") == "mac-terminal":
        here = Path(__file__).resolve().parent
        if here.is_dir():
            return here
    for root in _scan_roots():
        if not root.is_dir():
            continue
        for name in svc.get("repo_names") or [svc["id"]]:
            cand = root / name
            if cand.is_dir():
                return cand
    return None


def _check_port(port: int | None, timeout: float = 0.25) -> bool | None:
    if not port:
        return None
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _git_info(repo_dir: Path) -> dict[str, Any]:
    if not (repo_dir / ".git").exists():
        return {"is_git": False}
    try:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=4,
        ).stdout.strip()
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=4,
        ).stdout.strip()
        st = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=4,
        ).stdout.strip()
        dirty_cnt = len([ln for ln in st.splitlines() if ln.strip()]) if st else 0
        return {"is_git": True, "branch": br, "sha": sha, "dirty": dirty_cnt > 0, "dirty_files": dirty_cnt}
    except (OSError, subprocess.SubprocessError):
        return {"is_git": True, "branch": "?", "sha": "?", "dirty": False, "dirty_files": 0}


def _find_launchd_label(svc: dict[str, Any]) -> str | None:
    if svc.get("launchd_label"):
        return str(svc["launchd_label"])
    agents_dir = Path.home() / "Library/LaunchAgents"
    if not agents_dir.is_dir():
        return None
    hints = [h.lower() for h in (svc.get("launchd_hints") or [svc["id"]])]
    try:
        for plist in sorted(agents_dir.glob("*.plist")):
            stem = plist.stem.lower()
            if any(h in stem for h in hints):
                return plist.stem
    except OSError:
        return None
    return None


def _launchd_running(label: str | None) -> bool | None:
    if not label or sys.platform != "darwin":
        return None
    try:
        res = subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
            capture_output=True, text=True, timeout=3,
        )
        if res.returncode != 0:
            return False
        return "state = running" in res.stdout.lower() or "pid =" in res.stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return None


def _find_log_file(svc: dict[str, Any], repo_dir: Path | None) -> Path | None:
    if svc.get("log_path"):
        p = Path(str(svc["log_path"])).expanduser()
        if p.is_file():
            return p
    if repo_dir:
        for rel in svc.get("log_rel_paths") or []:
            cand = repo_dir / rel
            if cand.is_file():
                return cand
    logs_dir = Path.home() / "Library/Logs"
    if logs_dir.is_dir():
        hints = [h.lower() for h in (svc.get("launchd_hints") or [svc["id"]])]
        candidates: list[Path] = []
        try:
            for f in logs_dir.glob("*.log"):
                low = f.name.lower()
                if any(h in low for h in hints):
                    candidates.append(f)
        except OSError:
            pass
        if candidates:
            candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return candidates[0]
    return None


def host_metrics() -> dict[str, Any]:
    """Collect lightweight host telemetry (hostname, disk free, loadavg)."""
    disk = shutil.disk_usage(str(Path.home()))
    try:
        l1, l5, l15 = os.getloadavg()
        load = [round(l1, 2), round(l5, 2), round(l15, 2)]
    except (AttributeError, OSError):
        load = []
    return {
        "hostname": socket.gethostname().split(".")[0],
        "platform": sys.platform,
        "time_iso": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "disk_free_gb": round(disk.free / (1024 ** 3), 1),
        "disk_total_gb": round(disk.total / (1024 ** 3), 1),
        "load_avg": load,
    }


def get_status() -> dict[str, Any]:
    """Return full Ops Deck status snapshot (host metrics + all services)."""
    services_out: list[dict[str, Any]] = []
    for svc in load_services():
        repo_dir = _resolve_repo_path(svc)
        port = svc.get("port")
        port_open = _check_port(port)
        label = _find_launchd_label(svc)
        ld_run = _launchd_running(label)
        git = _git_info(repo_dir) if repo_dir else {"is_git": False}
        log_file = _find_log_file(svc, repo_dir)

        if port_open is True or ld_run is True:
            state = "online"
        elif repo_dir is None:
            state = "missing"
        elif port is None and label is None:
            state = "cli"
        else:
            state = "stopped"

        services_out.append({
            "id": svc["id"],
            "name": svc.get("name", svc["id"]),
            "domain": svc.get("domain", "General"),
            "installed": repo_dir is not None,
            "path": str(repo_dir) if repo_dir else None,
            "port": port,
            "port_open": port_open,
            "launchd_label": label,
            "launchd_running": ld_run,
            "state": state,
            "git": git,
            "log_path": str(log_file) if log_file else None,
        })

    online_n = sum(1 for s in services_out if s["state"] == "online")
    installed_n = sum(1 for s in services_out if s["installed"])
    return {
        "ok": True,
        "host": host_metrics(),
        "summary": {
            "total": len(services_out),
            "installed": installed_n,
            "online": online_n,
        },
        "services": services_out,
    }


def _find_service(service_id: str) -> tuple[dict[str, Any] | None, Path | None]:
    for svc in load_services():
        if svc["id"] == service_id:
            return svc, _resolve_repo_path(svc)
    return None, None


def pull_service(service_id: str) -> dict[str, Any]:
    """Safe `git pull --ff-only` for a whitelisted service repo."""
    svc, repo_dir = _find_service(service_id)
    if not svc:
        return {"ok": False, "service": service_id, "error": "service tidak dikenal"}
    if not repo_dir or not (repo_dir / ".git").exists():
        return {"ok": False, "service": service_id, "error": "repo belum terpasang di Mac ini"}

    git_before = _git_info(repo_dir)
    if git_before.get("dirty"):
        return {
            "ok": False,
            "service": service_id,
            "error": f"working tree kotor ({git_before['dirty_files']} file) — dibatalkan demi aman",
            "git": git_before,
        }

    try:
        res = subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "service": service_id, "error": str(exc)[:200]}

    git_after = _git_info(repo_dir)
    out_txt = (res.stdout + "\n" + res.stderr).strip()
    return {
        "ok": res.returncode == 0,
        "service": service_id,
        "before_sha": git_before.get("sha"),
        "after_sha": git_after.get("sha"),
        "updated": git_before.get("sha") != git_after.get("sha"),
        "output": out_txt[:800],
    }


def restart_service(service_id: str) -> dict[str, Any]:
    """Restart a whitelisted service via macOS user launchctl kickstart."""
    svc, repo_dir = _find_service(service_id)
    if not svc:
        return {"ok": False, "service": service_id, "error": "service tidak dikenal"}
    label = _find_launchd_label(svc)
    if not label:
        return {
            "ok": False,
            "service": service_id,
            "skipped": True,
            "error": "tidak ada LaunchAgent plist terdeteksi untuk service ini",
        }
    if sys.platform != "darwin":
        return {
            "ok": False,
            "service": service_id,
            "skipped": True,
            "error": f"launchctl hanya tersedia di macOS (sekarang: {sys.platform})",
        }
    try:
        res = subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"],
            capture_output=True, text=True, timeout=15,
        )
        return {
            "ok": res.returncode == 0,
            "service": service_id,
            "label": label,
            "output": (res.stdout + "\n" + res.stderr).strip()[:400],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "service": service_id, "label": label, "error": str(exc)[:200]}


def update_all(restart: bool = True) -> dict[str, Any]:
    """Pull all installed service repos and optionally restart any with LaunchAgents."""
    results: list[dict[str, Any]] = []
    for svc in load_services():
        sid = svc["id"]
        repo_dir = _resolve_repo_path(svc)
        if not repo_dir or not (repo_dir / ".git").exists():
            continue
        pull_res = pull_service(sid)
        item: dict[str, Any] = {"service": sid, "name": svc.get("name", sid), "pull": pull_res}
        if restart and pull_res.get("ok") and _find_launchd_label(svc):
            item["restart"] = restart_service(sid)
        results.append(item)
    ok_n = sum(1 for r in results if r["pull"].get("ok"))
    return {
        "ok": True,
        "processed": len(results),
        "pull_ok": ok_n,
        "results": results,
    }


def tail_logs(service_id: str, lines: int = 50) -> dict[str, Any]:
    """Tail last N lines of a service's log and build a ready-to-paste AI diagnostic bundle."""
    svc, repo_dir = _find_service(service_id)
    if not svc:
        return {"ok": False, "error": "service tidak dikenal"}

    n = min(max(int(lines), 5), 300)
    log_file = _find_log_file(svc, repo_dir)
    git = _git_info(repo_dir) if repo_dir else {"is_git": False}
    port_open = _check_port(svc.get("port"))

    log_lines: list[str] = []
    if log_file and log_file.is_file():
        try:
            raw = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            log_lines = raw[-n:]
        except OSError as exc:
            log_lines = [f"<gagal baca log: {exc}>"]

    header = [
        f"=== Mac Mini Diagnostic Bundle: {svc.get('name', service_id)} ({service_id}) ===",
        f"Time: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Host: {socket.gethostname().split('.')[0]}",
        f"Path: {repo_dir or 'not found'} | Git: {git.get('branch', '-')}@{git.get('sha', '-')} (dirty={git.get('dirty', False)})",
        f"Port {svc.get('port')}: {'OPEN' if port_open else ('CLOSED' if port_open is False else 'N/A')} | Log: {log_file or 'not found'}",
        f"--- Last {len(log_lines)} lines ---",
    ]
    ai_bundle = "\n".join(header + (log_lines or ["(log kosong / file log belum ditemukan)"]))
    return {
        "ok": True,
        "service": service_id,
        "log_path": str(log_file) if log_file else None,
        "line_count": len(log_lines),
        "lines": log_lines,
        "ai_bundle": ai_bundle,
    }


def backup_databases(dest_root: Path | None = None, keep_last: int = 10) -> dict[str, Any]:
    """Perform WAL-safe SQLite hot backups of all discovered stack databases."""
    root = dest_root or _default_backup_root()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = root / stamp
    backed_up: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for svc in load_services():
        repo_dir = _resolve_repo_path(svc)
        if not repo_dir:
            continue
        for rel in svc.get("db_rel_paths") or []:
            src_db = repo_dir / rel
            if not src_db.is_file():
                continue
            out_dir.mkdir(parents=True, exist_ok=True)
            dst_name = f"{svc['id']}__{src_db.name}"
            dst_db = out_dir / dst_name
            try:
                src_conn = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
                dst_conn = sqlite3.connect(str(dst_db))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                backed_up.append({
                    "service": svc["id"],
                    "source": str(src_db),
                    "backup": str(dst_db),
                    "bytes": dst_db.stat().st_size,
                })
            except Exception as exc:
                errors.append({"service": svc["id"], "source": str(src_db), "error": str(exc)[:200]})

    # Prune old timestamped backup directories beyond keep_last
    pruned = 0
    if root.is_dir():
        dirs = sorted([d for d in root.iterdir() if d.is_dir()], key=lambda d: d.name, reverse=True)
        for old in dirs[keep_last:]:
            try:
                shutil.rmtree(old)
                pruned += 1
            except OSError:
                pass

    return {
        "ok": len(errors) == 0,
        "backup_dir": str(out_dir) if backed_up else None,
        "count": len(backed_up),
        "backed_up": backed_up,
        "errors": errors,
        "pruned_old_sets": pruned,
    }
