#!/usr/bin/env python3
"""TUI bridge — JSON-RPC 2.0 server for the OpenTUI consumer (PLAN.md §9.8).

Producer side only. The bridge:
  * Listens on the Unix domain socket ``data/tui/bridge.sock`` by default
    (or ``127.0.0.1:7711`` HTTP fallback when invoked with ``--http``).
  * Spawns Claude Code subprocesses for ``open_apply_session``,
    ``open_research_session``; runs ``recall.py`` inline.
  * Dispatches ``mark_status`` and ``archive_job`` through the
    ``scripts/tracker.py`` CLI.
  * Tails per-session log files and serves chunks back to the TUI via a
    long-poll ``tail_session`` method.
  * Audits every accepted RPC to ``data/tui/bridge.audit.jsonl``.

The bridge never starts in the self-test path — exercising the dispatcher
with a mock transport is enough.
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import http.server
import json
import os
import pty
import re
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# Paths.
# ---------------------------------------------------------------------------

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
_TUI_DIR = os.path.join(_REPO_ROOT, "data", "tui")
_SOCK_PATH = os.path.join(_TUI_DIR, "bridge.sock")
_SESSIONS_JSON = os.path.join(_TUI_DIR, "sessions.json")
_SESSIONS_LOG_DIR = os.path.join(_TUI_DIR, "sessions")
_AUDIT_LOG = os.path.join(_TUI_DIR, "bridge.audit.jsonl")
_INDEX_JSON = os.path.join(_REPO_ROOT, "data", "index.json")
_HTTP_HOST = "127.0.0.1"
_HTTP_PORT = 7711
_TAIL_MAX_BYTES = 64 * 1024
_TAIL_WAIT_SECONDS = 5.0


# ---------------------------------------------------------------------------
# Errors.
# ---------------------------------------------------------------------------

class RPCError(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


# ---------------------------------------------------------------------------
# Utilities.
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_dirs() -> None:
    os.makedirs(_TUI_DIR, exist_ok=True)
    os.makedirs(_SESSIONS_LOG_DIR, exist_ok=True)


def _atomic_write_json(path: str, data) -> None:
    """Atomically write JSON via tmp + rename, with an advisory file lock."""
    _ensure_dirs()
    lock_path = path + ".lock"
    with open(lock_path, "w") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def _audit(method: str, params: dict, session_id: str | None) -> None:
    _ensure_dirs()
    payload_bytes = json.dumps(params or {}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(payload_bytes).hexdigest()[:16]
    line = json.dumps(
        {
            "ts": _now_iso(),
            "method": method,
            "params_hash": digest,
            "session_id": session_id,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    fd = os.open(_AUDIT_LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (line + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def _slugify(s: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return out or "x"


# ---------------------------------------------------------------------------
# Sessions registry (data/tui/sessions.json).
# ---------------------------------------------------------------------------

_sessions_lock = threading.Lock()


def _load_sessions() -> dict:
    if not os.path.exists(_SESSIONS_JSON):
        return {}
    try:
        with open(_SESSIONS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    if isinstance(data, dict):
        return data
    return {}


def _save_sessions(sessions: dict) -> None:
    _atomic_write_json(_SESSIONS_JSON, sessions)


def _record_session(session_id: str, info: dict) -> None:
    with _sessions_lock:
        sessions = _load_sessions()
        sessions[session_id] = info
        _save_sessions(sessions)


def _update_session(session_id: str, **fields) -> None:
    with _sessions_lock:
        sessions = _load_sessions()
        if session_id in sessions:
            sessions[session_id].update(fields)
            _save_sessions(sessions)


# ---------------------------------------------------------------------------
# Subprocess spawning (PTY).
# ---------------------------------------------------------------------------

# Tracks (pid, log_path, start_ts) per session for tail/stop.
_session_procs: dict[str, dict] = {}
_procs_lock = threading.Lock()


def _claude_binary() -> str | None:
    return shutil.which("claude")


def _spawn_claude_session(args: list[str], *, kind: str, job_id: str | None,
                          extra_env: dict | None = None) -> str:
    """Spawn Claude Code under a PTY and stream stdout/stderr to a log."""
    if _claude_binary() is None:
        raise RPCError(-32000, "claude binary not found")

    _ensure_dirs()
    session_id = uuid.uuid4().hex[:12]
    log_path = os.path.join(_SESSIONS_LOG_DIR, f"{session_id}.log")

    cmd = [
        "claude",
        "--print=false",
        "--cwd", _REPO_ROOT,
        "--resume-or-new",
    ] + args

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)

    # PTY pipe for line-buffered streaming.
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=_REPO_ROOT,
            env=env,
            close_fds=True,
            preexec_fn=os.setsid,
        )
    except FileNotFoundError:
        os.close(master_fd)
        os.close(slave_fd)
        raise RPCError(-32000, "claude binary not found")
    except OSError as e:
        os.close(master_fd)
        os.close(slave_fd)
        raise RPCError(-32000, f"spawn failed: {e}")

    os.close(slave_fd)

    started_at = _now_iso()
    info = {
        "session_id": session_id,
        "pid": proc.pid,
        "job_id": job_id,
        "started_at": started_at,
        "status": "running",
        "log_path": os.path.relpath(log_path, _REPO_ROOT),
        "kind": kind,
    }
    _record_session(session_id, info)

    with _procs_lock:
        _session_procs[session_id] = {
            "pid": proc.pid,
            "proc": proc,
            "master_fd": master_fd,
            "log_path": log_path,
        }

    t = threading.Thread(
        target=_pump_pty_to_log,
        args=(session_id, master_fd, log_path, proc),
        daemon=True,
        name=f"pty-{session_id}",
    )
    t.start()
    return session_id


def _pump_pty_to_log(session_id: str, master_fd: int, log_path: str,
                     proc: subprocess.Popen) -> None:
    """Stream PTY bytes line-buffered to ``log_path`` until process exits."""
    try:
        with open(log_path, "ab", buffering=0) as f:
            while True:
                try:
                    rlist, _, _ = select.select([master_fd], [], [], 0.5)
                except (OSError, ValueError):
                    break
                if rlist:
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    f.write(chunk)
                if proc.poll() is not None:
                    # drain remaining
                    while True:
                        try:
                            rlist, _, _ = select.select([master_fd], [], [], 0)
                        except (OSError, ValueError):
                            break
                        if not rlist:
                            break
                        try:
                            chunk = os.read(master_fd, 4096)
                        except OSError:
                            break
                        if not chunk:
                            break
                        f.write(chunk)
                    break
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass
        rc = proc.poll()
        status = "exited" if rc == 0 else ("error" if rc is not None else "ended")
        _update_session(session_id, status=status, exit_code=rc, ended_at=_now_iso())


def _stop_session(session_id: str) -> None:
    with _procs_lock:
        entry = _session_procs.get(session_id)
    if entry is None:
        # Maybe persisted from a prior run — try sending SIGINT to recorded pid.
        sessions = _load_sessions()
        info = sessions.get(session_id)
        if not info:
            raise RPCError(-32001, f"unknown session {session_id}")
        pid = info.get("pid")
        if not pid:
            raise RPCError(-32001, "session has no pid")
        _signal_pid(int(pid))
        return
    pid = entry["pid"]
    _signal_pid(pid)


def _signal_pid(pid: int) -> None:
    try:
        os.killpg(os.getpgid(pid), signal.SIGINT)
    except (OSError, ProcessLookupError):
        try:
            os.kill(pid, signal.SIGINT)
        except (OSError, ProcessLookupError):
            return
    # Schedule a SIGTERM after 5s.
    def term_later():
        time.sleep(5.0)
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
    threading.Thread(target=term_later, daemon=True).start()


# ---------------------------------------------------------------------------
# Filtering for list_jobs.
# ---------------------------------------------------------------------------

def _load_index() -> list[dict]:
    if not os.path.exists(_INDEX_JSON):
        return []
    try:
        with open(_INDEX_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    return []


def _filter_jobs(rows: list[dict], filters: dict | None) -> list[dict]:
    if not filters:
        return rows
    status = filters.get("status")
    score_min = filters.get("score_min")
    company = filters.get("company")
    tag = filters.get("tag")
    out = []
    for r in rows:
        if status is not None and r.get("status") != status:
            continue
        if score_min is not None:
            score = r.get("score")
            if not isinstance(score, (int, float)) or score < score_min:
                continue
        if company is not None:
            if (r.get("company") or "").lower() != str(company).lower():
                continue
        if tag is not None:
            tags = r.get("tags") or []
            if tag not in tags:
                continue
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# RPC method handlers.
# ---------------------------------------------------------------------------

def rpc_list_jobs(params: dict) -> dict:
    filters = (params or {}).get("filters") or {}
    rows = _filter_jobs(_load_index(), filters)
    return {"jobs": rows}


def rpc_open_apply_session(params: dict) -> dict:
    job_id = (params or {}).get("job_id")
    mode = (params or {}).get("mode", "interactive")
    if not job_id:
        raise RPCError(-32602, "missing job_id")
    if mode not in ("interactive", "headed-browser"):
        raise RPCError(-32602, f"invalid mode: {mode}")
    extra_env = {"BROWSER_HEADLESS": "0"} if mode == "headed-browser" else None
    session_id = _spawn_claude_session(
        [f"/apply-to-job {job_id}"],
        kind=f"apply:{mode}",
        job_id=job_id,
        extra_env=extra_env,
    )
    return {"session_id": session_id}


def rpc_open_research_session(params: dict) -> dict:
    company = (params or {}).get("company")
    refresh = bool((params or {}).get("refresh"))
    if not company:
        raise RPCError(-32602, "missing company")
    suffix = " --refresh" if refresh else ""
    session_id = _spawn_claude_session(
        [f"/company-research {company}{suffix}"],
        kind="research",
        job_id=None,
    )
    return {"session_id": session_id}


def rpc_open_recall_session(params: dict) -> dict:
    query = (params or {}).get("query")
    if query is None:
        raise RPCError(-32602, "missing query")
    # recall is fast: run inline as a subprocess and return the output.
    session_id = uuid.uuid4().hex[:12]
    cmd = [sys.executable, os.path.join(_REPO_ROOT, "scripts", "recall.py"), str(query)]
    try:
        result = subprocess.run(
            cmd,
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError as e:
        raise RPCError(-32000, f"recall.py not runnable: {e}")
    except subprocess.TimeoutExpired:
        raise RPCError(-32002, "recall timed out")
    output = (result.stdout or "") + (result.stderr or "")
    return {"session_id": session_id, "output": output}


def rpc_mark_status(params: dict) -> dict:
    job_id = (params or {}).get("job_id")
    status = (params or {}).get("status")
    note = (params or {}).get("note")
    if not job_id or not status:
        raise RPCError(-32602, "missing job_id or status")
    args = [sys.executable, os.path.join(_REPO_ROOT, "scripts", "tracker.py"),
            "append", str(job_id), f"status={status}"]
    if note is not None:
        args.append(f"notes={note}")
    try:
        result = subprocess.run(
            args, cwd=_REPO_ROOT, capture_output=True, text=True, timeout=10
        )
    except FileNotFoundError as e:
        raise RPCError(-32000, f"tracker.py not runnable: {e}")
    if result.returncode != 0:
        raise RPCError(-32003, f"tracker append failed: {result.stderr.strip()}")
    return {"ok": True}


def rpc_archive_job(params: dict) -> dict:
    job_id = (params or {}).get("job_id")
    reason = (params or {}).get("reason")
    if not job_id:
        raise RPCError(-32602, "missing job_id")
    return rpc_mark_status({"job_id": job_id, "status": "archived",
                            "note": reason or "archived"})


def rpc_tail_session(params: dict) -> dict:
    session_id = (params or {}).get("session_id")
    from_byte = int((params or {}).get("from_byte") or 0)
    if not session_id:
        raise RPCError(-32602, "missing session_id")
    sessions = _load_sessions()
    info = sessions.get(session_id)
    if not info:
        raise RPCError(-32001, f"unknown session {session_id}")
    log_path = info.get("log_path") or os.path.join("data", "tui", "sessions",
                                                    f"{session_id}.log")
    abs_log = os.path.join(_REPO_ROOT, log_path) if not os.path.isabs(log_path) else log_path
    deadline = time.monotonic() + _TAIL_WAIT_SECONDS
    chunk = b""
    next_byte = from_byte
    while True:
        if os.path.exists(abs_log):
            size = os.path.getsize(abs_log)
            if size > from_byte:
                with open(abs_log, "rb") as f:
                    f.seek(from_byte)
                    chunk = f.read(_TAIL_MAX_BYTES)
                next_byte = from_byte + len(chunk)
                break
        if time.monotonic() >= deadline:
            break
        # session may have ended already with no new bytes
        with _procs_lock:
            entry = _session_procs.get(session_id)
        if entry is not None and entry["proc"].poll() is not None:
            # final size after exit
            if os.path.exists(abs_log):
                size = os.path.getsize(abs_log)
                if size > from_byte:
                    with open(abs_log, "rb") as f:
                        f.seek(from_byte)
                        chunk = f.read(_TAIL_MAX_BYTES)
                    next_byte = from_byte + len(chunk)
            break
        time.sleep(0.1)
    # ended?
    with _procs_lock:
        entry = _session_procs.get(session_id)
    proc_done = entry is None or entry["proc"].poll() is not None
    eof_reached = (not os.path.exists(abs_log)) or next_byte >= os.path.getsize(abs_log)
    ended = proc_done and eof_reached
    text_chunk = chunk.decode("utf-8", errors="replace")
    return {"chunk": text_chunk, "next_byte": next_byte, "ended": ended}


def rpc_stop_session(params: dict) -> dict:
    session_id = (params or {}).get("session_id")
    if not session_id:
        raise RPCError(-32602, "missing session_id")
    _stop_session(session_id)
    _update_session(session_id, status="stopping")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Dispatcher.
# ---------------------------------------------------------------------------

METHODS = {
    "list_jobs": rpc_list_jobs,
    "open_apply_session": rpc_open_apply_session,
    "open_research_session": rpc_open_research_session,
    "open_recall_session": rpc_open_recall_session,
    "mark_status": rpc_mark_status,
    "archive_job": rpc_archive_job,
    "tail_session": rpc_tail_session,
    "stop_session": rpc_stop_session,
}


def dispatch(message: dict) -> dict:
    """Process a JSON-RPC 2.0 request dict, returning the response dict."""
    req_id = message.get("id") if isinstance(message, dict) else None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32600, "message": "invalid request"}}
    method = message.get("method")
    params = message.get("params") or {}
    if not isinstance(method, str) or method not in METHODS:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"method not found: {method}"}}
    try:
        result = METHODS[method](params if isinstance(params, dict) else {})
    except RPCError as e:
        _audit(method, params if isinstance(params, dict) else {}, None)
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": e.code, "message": e.message, "data": e.data}}
    except Exception as e:
        _audit(method, params if isinstance(params, dict) else {}, None)
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32603, "message": f"internal error: {e}"}}
    sid = None
    if isinstance(result, dict):
        sid = result.get("session_id")
    _audit(method, params if isinstance(params, dict) else {}, sid)
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


# ---------------------------------------------------------------------------
# Transports.
# ---------------------------------------------------------------------------

class _UnixThreadingServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


class _UnixHandler(socketserver.StreamRequestHandler):
    def handle(self):  # noqa: D401
        # Newline-delimited JSON, one request per line, response per line.
        try:
            for raw in self.rfile:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    resp = {"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32700, "message": "parse error"}}
                else:
                    resp = dispatch(msg)
                payload = json.dumps(resp, ensure_ascii=False) + "\n"
                self.wfile.write(payload.encode("utf-8"))
                self.wfile.flush()
        except (ConnectionResetError, BrokenPipeError):
            return


def _is_socket_alive(path: str) -> bool:
    """Check whether an existing UDS path has a live listener."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            s.connect(path)
        return True
    except (OSError, socket.timeout):
        return False


def serve_unix(sock_path: str = _SOCK_PATH) -> _UnixThreadingServer:
    _ensure_dirs()
    if os.path.exists(sock_path):
        if _is_socket_alive(sock_path):
            raise SystemExit(f"bridge already listening on {sock_path}")
        try:
            os.unlink(sock_path)
        except OSError as e:
            raise SystemExit(f"could not remove stale socket {sock_path}: {e}")
    server = _UnixThreadingServer(sock_path, _UnixHandler)
    os.chmod(sock_path, 0o600)
    return server


class _HTTPHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # silence default logging
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        try:
            msg = json.loads(body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = dispatch(msg)
        payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve_http(host: str = _HTTP_HOST, port: int = _HTTP_PORT) -> _ThreadingHTTPServer:
    _ensure_dirs()
    return _ThreadingHTTPServer((host, port), _HTTPHandler)


# ---------------------------------------------------------------------------
# Graceful shutdown.
# ---------------------------------------------------------------------------

def _shutdown_all_sessions() -> None:
    with _procs_lock:
        ids = list(_session_procs.keys())
    for sid in ids:
        try:
            _stop_session(sid)
        except RPCError:
            continue


def _install_signal_handlers(server, sock_path: str | None) -> None:
    def _handler(signum, frame):
        try:
            server.shutdown()
        except Exception:
            pass
        _shutdown_all_sessions()
        if sock_path and os.path.exists(sock_path):
            try:
                os.unlink(sock_path)
            except OSError:
                pass
    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


# ---------------------------------------------------------------------------
# CLI entrypoint (NEVER auto-started during self-test).
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="tui_bridge.py")
    p.add_argument("--http", action="store_true",
                   help=f"serve HTTP on {_HTTP_HOST}:{_HTTP_PORT} instead of unix socket")
    p.add_argument("--sock", default=_SOCK_PATH, help="path to unix domain socket")
    p.add_argument("--host", default=_HTTP_HOST, help="HTTP host (with --http)")
    p.add_argument("--port", type=int, default=_HTTP_PORT, help="HTTP port (with --http)")
    args = p.parse_args(argv[1:])

    if args.http:
        server = serve_http(args.host, args.port)
        _install_signal_handlers(server, None)
        try:
            server.serve_forever()
        finally:
            server.server_close()
            _shutdown_all_sessions()
        return 0
    else:
        server = serve_unix(args.sock)
        _install_signal_handlers(server, args.sock)
        try:
            server.serve_forever()
        finally:
            server.server_close()
            _shutdown_all_sessions()
            if os.path.exists(args.sock):
                try:
                    os.unlink(args.sock)
                except OSError:
                    pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
