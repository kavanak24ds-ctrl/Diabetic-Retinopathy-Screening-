"""
Secure PHC Worker Authentication & Session Store for DR-Scan.

- Stores salted PBKDF2-HMAC-SHA256 password hashes in JSON (no plaintext passwords).
- Verifies credentials in constant time via hmac.compare_digest.
- Persists active sessions (SHA-256 hashed tokens) in SQLite so sessions
  survive page reloads and server restarts while staying out of frontend code.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DR_DATA_DIR", str(ROOT_DIR))).resolve()
DEFAULT_WORKERS_FILE = Path(__file__).resolve().parent / "phc_workers.json"
DEFAULT_SESSIONS_DB = DATA_DIR / "camp_logs" / "phc_sessions.db"

PBKDF2_ITERATIONS = 200_000
SESSION_TTL_SECONDS = 8 * 60 * 60  # 8-hour PHC shift session
SESSION_COOKIE_NAME = "drscan_session"


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Create a salted PBKDF2-HMAC-SHA256 password hash string."""
    if not isinstance(password, str) or len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${iterations}${salt_b64}${hash_b64}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Constant-time verification against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password or not encoded_hash:
        return False
    try:
        algo, iter_str, salt_b64, hash_b64 = encoded_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(hash_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class PHCAuthStore:
    """Thread-safe worker credential verifier and SQLite session manager."""

    def __init__(
        self,
        workers_file: Path = DEFAULT_WORKERS_FILE,
        sessions_db: Path = DEFAULT_SESSIONS_DB,
        session_ttl: int = SESSION_TTL_SECONDS,
    ) -> None:
        self.workers_file = Path(workers_file)
        self.sessions_db = Path(sessions_db)
        self.session_ttl = int(session_ttl)
        self._lock = threading.Lock()
        self._init_sessions_db()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        self.sessions_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.sessions_db), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_sessions_db(self) -> None:
        with self._lock:
            with self._db() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS phc_sessions (
                        token_hash TEXT PRIMARY KEY,
                        username TEXT NOT NULL,
                        full_name TEXT NOT NULL,
                        phc_id TEXT NOT NULL,
                        phc_name TEXT NOT NULL,
                        role TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )

    def _load_workers(self) -> List[Dict[str, Any]]:
        if not self.workers_file.exists():
            return []
        try:
            raw = self.workers_file.read_text(encoding="utf-8").strip()
            if not raw:
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                return list(data.get("workers") or [])
            if isinstance(data, list):
                return data
        except Exception:
            return []
        return []

    def _save_workers(self, workers: List[Dict[str, Any]]) -> None:
        self.workers_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"workers": workers}
        self.workers_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def upsert_worker(
        self,
        username: str,
        password: str,
        full_name: str,
        phc_id: str,
        phc_name: str,
        role: str = "PHC Screening Worker",
        active: bool = True,
    ) -> Dict[str, Any]:
        uname = (username or "").strip().lower()
        if not uname or len(uname) < 3:
            raise ValueError("Username must be at least 3 characters.")
        pw_hash = hash_password(password)
        record = {
            "username": uname,
            "fullName": full_name.strip(),
            "phcId": phc_id.strip(),
            "phcName": phc_name.strip(),
            "role": role.strip(),
            "active": bool(active),
            "passwordHash": pw_hash,
        }
        with self._lock:
            workers = self._load_workers()
            updated = False
            for idx, existing in enumerate(workers):
                if str(existing.get("username", "")).strip().lower() == uname:
                    workers[idx] = record
                    updated = True
                    break
            if not updated:
                workers.append(record)
            self._save_workers(workers)
        return {k: v for k, v in record.items() if k != "passwordHash"}

    def list_workers_public(self) -> List[Dict[str, Any]]:
        with self._lock:
            workers = self._load_workers()
        return [
            {
                "username": w.get("username", ""),
                "fullName": w.get("fullName", ""),
                "phcId": w.get("phcId", ""),
                "phcName": w.get("phcName", ""),
                "role": w.get("role", "PHC Screening Worker"),
                "active": bool(w.get("active", True)),
            }
            for w in workers
        ]

    def authenticate(self, username: str, password: str) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        uname = (username or "").strip().lower()
        pw = password or ""
        if not uname:
            return False, None, "Please enter your PHC worker username."
        if not pw:
            return False, None, "Please enter your password."

        with self._lock:
            workers = self._load_workers()
        matched = None
        for w in workers:
            if str(w.get("username", "")).strip().lower() == uname:
                matched = w
                break

        if not matched:
            # Perform dummy PBKDF2 check to reduce timing differences
            verify_password(pw, f"pbkdf2_sha256${PBKDF2_ITERATIONS}$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
            return False, None, "Invalid PHC worker username or password."

        if not matched.get("active", True):
            return False, None, "This PHC worker account is inactive. Contact your PHC administrator."

        if not verify_password(pw, str(matched.get("passwordHash", ""))):
            return False, None, "Invalid PHC worker username or password."

        worker_profile = {
            "username": str(matched["username"]),
            "fullName": str(matched.get("fullName", matched["username"])),
            "phcId": str(matched.get("phcId", "phc_yelahanka")),
            "phcName": str(matched.get("phcName", "Primary Health Centre")),
            "role": str(matched.get("role", "PHC Screening Worker")),
        }
        return True, worker_profile, ""

    def create_session(self, worker: Dict[str, Any]) -> str:
        token = secrets.token_urlsafe(32)
        tok_hash = _hash_token(token)
        now = time.time()
        exp = now + self.session_ttl
        with self._lock:
            with self._db() as conn:
                conn.execute("DELETE FROM phc_sessions WHERE expires_at <= ?", (now,))
                conn.execute(
                    """
                    INSERT INTO phc_sessions
                    (token_hash, username, full_name, phc_id, phc_name, role, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tok_hash,
                        worker["username"],
                        worker["fullName"],
                        worker["phcId"],
                        worker["phcName"],
                        worker["role"],
                        now,
                        exp,
                    ),
                )
        return token

    def get_session(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        tok_hash = _hash_token(token)
        now = time.time()
        with self._lock:
            with self._db() as conn:
                row = conn.execute(
                    "SELECT * FROM phc_sessions WHERE token_hash = ?",
                    (tok_hash,),
                ).fetchone()
                if row is None:
                    return None
                if float(row["expires_at"]) <= now:
                    conn.execute("DELETE FROM phc_sessions WHERE token_hash = ?", (tok_hash,))
                    return None
                # Sliding window refresh when past half TTL
                if float(row["expires_at"]) - now < (self.session_ttl * 0.5):
                    conn.execute(
                        "UPDATE phc_sessions SET expires_at = ? WHERE token_hash = ?",
                        (now + self.session_ttl, tok_hash),
                    )
                return {
                    "tokenHash": tok_hash,
                    "username": row["username"],
                    "fullName": row["full_name"],
                    "phcId": row["phc_id"],
                    "phcName": row["phc_name"],
                    "role": row["role"],
                }

    def revoke_session(self, token: Optional[str]) -> None:
        if not token:
            return
        tok_hash = _hash_token(token)
        with self._lock:
            with self._db() as conn:
                conn.execute("DELETE FROM phc_sessions WHERE token_hash = ?", (tok_hash,))
