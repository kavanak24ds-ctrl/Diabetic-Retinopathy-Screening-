"""
Local Web Server for DR-Scan ("Inside the Retina") Screening Dashboard.
Serves ui/ static files and exposes JSON endpoints under /api/* using
Python's built-in http.server + dr_engine.py (zero MATLAB license needed).
"""

from __future__ import annotations

import argparse
import base64
import http.cookies
import io
import json
import math
import mimetypes
import os
import re
import threading
import urllib.parse
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import auth_store as auth
import dr_engine as eng
import ophthalmologist_finder as oph

UI_DIR = eng.ROOT_DIR / "ui"
REPORTS_DIR = eng.REPORTS_DIR
APP_DIR = (eng.ROOT_DIR / "app").resolve()
SRC_DIR = (eng.ROOT_DIR / "src").resolve()

AUTH_STORE = auth.PHCAuthStore()

_WORKER_LAST_SESSION: Dict[str, Dict[str, Any]] = {}
_SESSIONS_BY_ID: Dict[str, Dict[str, Any]] = {}
_SESSION_LOCK = threading.Lock()

MAX_UPLOAD_IMAGES = 5
API_ONLY_MODE = os.environ.get("DR_API_ONLY", "").strip().lower() in {"1", "true", "yes"}
CORS_ALLOW_ORIGINS = os.environ.get("CORS_ALLOW_ORIGINS", "*").strip() or "*"

MIME_OVERRIDES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".wav": "audio/wav",
    ".txt": "text/plain; charset=utf-8",
    ".m": "text/plain; charset=utf-8",
    ".zip": "application/zip",
}

MATLAB_GROUPS: Dict[str, str] = {
    "app/launchApp.m": "App & Launcher",
    "app/DRScreeningApp.m": "App & Launcher",
    "src/quality/qualityConfig.m": "Image Loading & Quality Gate",
    "src/quality/checkFundusQuality.m": "Image Loading & Quality Gate",
    "src/quality/tuneQualityThresholds.m": "Image Loading & Quality Gate",
    "src/quality/generateDemoFundusSamples.m": "Image Loading & Quality Gate",
    "src/preprocess/preprocessFundus.m": "Preprocessing",
    "src/grading/splitAptosDataset.m": "DR Grading & Confidence",
    "src/grading/buildDRNetwork.m": "DR Grading & Confidence",
    "src/grading/trainDRModel.m": "DR Grading & Confidence",
    "src/grading/predictDRGrade.m": "DR Grading & Confidence",
    "src/xai/computeGradCAM.m": "Explainability & Lesions",
    "src/xai/computeLIME.m": "Explainability & Lesions",
    "src/xai/detectCandidateLesions.m": "Explainability & Lesions",
    "src/xai/verifyLesionsAgainstIDRiD.m": "Explainability & Lesions",
    "src/triage/evaluateTriage.m": "Triage & Camp Log",
    "src/triage/campLogManager.m": "Triage & Camp Log",
    "src/voice/generateOfflineVoiceClips.m": "Voice Guidance",
    "src/voice/getVoiceClipForTriage.m": "Voice Guidance",
    "src/voice/playVoiceResult.m": "Voice Guidance",
    "src/report/generateScreeningReport.m": "Patient Report",
    "src/eval/evaluateDRModel.m": "Dataset Evaluation",
    "src/eval/runSeparateEvaluations.m": "Dataset Evaluation",
}


def list_matlab_sources() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for base_dir in (APP_DIR, SRC_DIR):
        if not base_dir.exists():
            continue
        for p in sorted(base_dir.rglob("*.m")):
            rel = p.relative_to(eng.ROOT_DIR).as_posix()
            items.append({
                "path": rel,
                "name": p.name,
                "group": MATLAB_GROUPS.get(rel, "MATLAB Module"),
                "bytes": p.stat().st_size,
            })
    return items


def _resolve_matlab_path(rel_path: str) -> Optional[Path]:
    clean = (rel_path or "").replace("\\", "/").lstrip("/")
    if not clean.endswith(".m"):
        return None
    target = (eng.ROOT_DIR / clean).resolve()
    if not target.is_file():
        return None
    if APP_DIR in target.parents or SRC_DIR in target.parents:
        return target
    return None


def _fmt_num(val: float) -> str:
    return str(int(val)) if float(val).is_integer() else f"{val:g}"


def _parse_positive_number(raw: Any, field_label: str) -> Tuple[bool, Optional[float], str]:
    if raw is None or isinstance(raw, bool):
        return False, None, f"Please enter the patient's {field_label}."
    txt = str(raw).strip()
    if not txt:
        return False, None, f"Please enter the patient's {field_label}."
    if not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)", txt):
        return False, None, f"Please enter a valid positive numerical value for {field_label}."
    try:
        val = float(txt)
    except (TypeError, ValueError):
        return False, None, f"Please enter a valid positive numerical value for {field_label}."
    if not math.isfinite(val):
        return False, None, f"Please enter a valid positive numerical value for {field_label}."
    if val < 0:
        return False, None, f"{field_label.capitalize()} cannot be negative. Please enter a positive value greater than zero."
    if val == 0:
        return False, None, f"{field_label.capitalize()} must be greater than zero."
    return True, val, ""


def _validate_patient_meta(meta: Dict[str, Any]) -> Tuple[bool, str]:
    raw_name = meta.get("patientName")
    pname = str(raw_name if raw_name is not None else "").strip()
    if not pname:
        return False, "Please enter the patient's name to continue."
    if not re.fullmatch(r"[A-Za-z ]+", pname):
        return False, (
            "Patient name must contain only alphabetical characters (A-Z, a-z) and spaces. "
            "Numbers and special characters are not allowed."
        )
    meta["patientName"] = re.sub(r" +", " ", pname)

    ok_age, age_val, age_err = _parse_positive_number(meta.get("age"), "age")
    if not ok_age or age_val is None:
        return False, age_err

    ok_dm, dm_val, dm_err = _parse_positive_number(meta.get("diabetesYears"), "diabetes duration")
    if not ok_dm or dm_val is None:
        return False, dm_err

    if dm_val >= age_val:
        return False, (
            f"Diabetes duration ({_fmt_num(dm_val)} yrs) must be strictly less than "
            f"the patient's age ({_fmt_num(age_val)} yrs)."
        )

    meta["age"] = int(age_val) if age_val.is_integer() else age_val
    meta["diabetesYears"] = int(dm_val) if dm_val.is_integer() else dm_val
    return True, ""


def _public_worker(sess: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not sess:
        return None
    return {
        "username": sess["username"],
        "fullName": sess["fullName"],
        "phcId": sess["phcId"],
        "phcName": sess["phcName"],
        "role": sess["role"],
    }


def _clear_worker_screening_state(token_hash: str) -> None:
    with _SESSION_LOCK:
        _WORKER_LAST_SESSION.pop(token_hash, None)
        stale_ids = [
            sid for sid, obj in _SESSIONS_BY_ID.items()
            if obj.get("ownerTokenHash") == token_hash
        ]
        for sid in stale_ids:
            _SESSIONS_BY_ID.pop(sid, None)


def _get_worker_screening_session(sid: str, token_hash: str) -> Dict[str, Any]:
    with _SESSION_LOCK:
        cand = _SESSIONS_BY_ID.get(sid) if sid else None
        if cand and cand.get("ownerTokenHash") != token_hash:
            cand = None
        return dict(cand or _WORKER_LAST_SESSION.get(token_hash) or {})


def _next_auto_patient_id() -> str:
    try:
        summary = eng.get_camp_summary()
        seq = int(summary.get("totalScreened", 0)) + 1
    except Exception:
        seq = 1
    return f"PHC-2026-{seq:03d}"


class RetinaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[WEB] {self.address_string()} - {fmt % args}")

    def _extract_session_token(self) -> Optional[str]:
        hdr_tok = self.headers.get("X-Session-Token")
        if hdr_tok and hdr_tok.strip():
            return hdr_tok.strip()
        auth_hdr = self.headers.get("Authorization")
        if auth_hdr and auth_hdr.strip().lower().startswith("bearer "):
            tok_part = auth_hdr.strip()[7:].strip()
            if tok_part:
                return tok_part
        cookie_hdr = self.headers.get("Cookie")
        if not cookie_hdr:
            return None
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(cookie_hdr)
        except Exception:
            return None
        morsel = jar.get(auth.SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _cors_headers(self) -> List[Tuple[str, str]]:
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        cfg = CORS_ALLOW_ORIGINS
        headers: List[Tuple[str, str]] = [
            ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
            ("Access-Control-Allow-Headers", "Content-Type, X-Session-Token, Authorization"),
            ("Access-Control-Expose-Headers", "Content-Disposition, Content-Type"),
            ("Access-Control-Max-Age", "86400"),
        ]
        if cfg == "*":
            if origin:
                headers.append(("Access-Control-Allow-Origin", origin))
                headers.append(("Access-Control-Allow-Credentials", "true"))
                headers.append(("Vary", "Origin"))
            else:
                headers.append(("Access-Control-Allow-Origin", "*"))
        else:
            allowed = {item.strip().rstrip("/") for item in cfg.split(",") if item.strip()}
            if origin and origin in allowed:
                headers.append(("Access-Control-Allow-Origin", origin))
                headers.append(("Access-Control-Allow-Credentials", "true"))
                headers.append(("Vary", "Origin"))
        return headers

    def _cookie_security_attrs(self) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
        force_sec = os.environ.get("DR_COOKIE_SECURE", "").strip() == "1"
        if proto == "https" or force_sec:
            return "SameSite=None; Secure"
        return "SameSite=Lax"

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for k, v in self._cors_headers():
            self.send_header(k, v)
        self.end_headers()

    def _get_auth_session(self) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        tok = self._extract_session_token()
        if not tok:
            return None, None
        sess = AUTH_STORE.get_session(tok)
        if sess is None:
            return None, None
        return tok, sess

    def _require_worker(self) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        tok, sess = self._get_auth_session()
        if sess is None:
            self._send_json(
                {
                    "error": "Authentication required. Please log in with your PHC worker credentials.",
                    "authRequired": True,
                },
                status=401,
            )
            return None, None
        return tok, sess

    def _send_bytes(
        self,
        raw: bytes,
        content_type: str,
        status: int = 200,
        cache_control: str = "no-store",
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache_control)
        for k, v in self._cors_headers():
            self.send_header(k, v)
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_json(
        self,
        obj: Dict[str, Any],
        status: int = 200,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self._send_bytes(
            raw,
            content_type="application/json; charset=utf-8",
            status=status,
            cache_control="no-store",
            extra_headers=extra_headers,
        )

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self._send_json({"error": "File not found"}, status=404)
            return
        ext = path.suffix.lower()
        mime = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        extra = [("Content-Disposition", f'inline; filename="{path.name}"')] if ext == ".pdf" else None
        self._send_bytes(
            data,
            content_type=mime,
            status=200,
            cache_control="no-store" if ext == ".pdf" else "no-cache",
            extra_headers=extra,
        )

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        clean_path = parsed.path

        if clean_path == "/api/health":
            self._send_json({
                "ok": True,
                "engine": "python_web",
                "mode": "api_only" if API_ONLY_MODE else "combined",
                "trainedModel": (eng.MODELS_DIR / "dr_efficientnet_b0.pth").exists(),
            })
            return

        if clean_path == "/api/auth/status":
            _, worker_sess = self._get_auth_session()
            self._send_json({
                "kind": "auth_status",
                "authenticated": worker_sess is not None,
                "worker": _public_worker(worker_sess),
            })
            return

        if clean_path == "/api/matlab_file":
            qs = urllib.parse.parse_qs(parsed.query)
            rel = (qs.get("path") or [""])[0]
            download = (qs.get("download") or ["0"])[0] == "1"
            target = _resolve_matlab_path(rel)
            if target is None:
                self._send_json({"error": "MATLAB source file not found"}, status=404)
                return
            if download:
                raw = target.read_bytes()
                self._send_bytes(
                    raw,
                    content_type="text/plain; charset=utf-8",
                    status=200,
                    extra_headers=[("Content-Disposition", f'attachment; filename="{target.name}"')],
                )
            else:
                self._send_json({
                    "path": target.relative_to(eng.ROOT_DIR).as_posix(),
                    "name": target.name,
                    "content": target.read_text(encoding="utf-8", errors="replace"),
                })
            return

        if clean_path == "/api/matlab_bundle.zip":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for item in list_matlab_sources():
                    fp = _resolve_matlab_path(item["path"])
                    if fp is not None:
                        zf.write(fp, arcname=item["path"])
            raw = buf.getvalue()
            self._send_bytes(
                raw,
                content_type="application/zip",
                status=200,
                extra_headers=[("Content-Disposition", 'attachment; filename="DR_Screening_MATLAB_Source.zip"')],
            )
            return

        if clean_path.startswith("/reports/"):
            _, worker_sess = self._require_worker()
            if worker_sess is None:
                return
            rel = clean_path[len("/reports/"):]
            target = (REPORTS_DIR / rel).resolve()
            if REPORTS_DIR.resolve() in target.parents:
                self._send_file(target)
            else:
                self._send_json({"error": "Forbidden"}, status=403)
            return

        if API_ONLY_MODE:
            if clean_path in ("/", ""):
                self._send_json({
                    "ok": True,
                    "service": "DR-Scan Clinical Screening Backend API",
                    "mode": "api_only",
                    "healthEndpoint": "/api/health",
                    "endpoints": [
                        "/api/health",
                        "/api/init",
                        "/api/auth/login",
                        "/api/auth/logout",
                        "/api/auth/status",
                        "/api/reverse_geocode",
                        "/api/recommend_ophthalmologists",
                        "/api/run_demo_case",
                        "/api/upload_and_screen",
                        "/api/fetch_voice_clip",
                        "/api/save_camp_record",
                        "/api/generate_pdf",
                        "/api/get_camp_summary",
                        "/api/reset_session",
                    ],
                })
                return
            self._send_json({"error": f"Endpoint not found on backend API: {clean_path}"}, status=404)
            return

        rel_ui = "index.html" if clean_path in ("/", "") else clean_path.lstrip("/")
        target = (UI_DIR / rel_ui).resolve()
        if UI_DIR.resolve() == target or UI_DIR.resolve() in target.parents:
            self._send_file(target)
        else:
            self._send_json({"error": "Forbidden"}, status=403)

    def do_POST(self) -> None:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = max(0, int(raw_len))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length header"}, status=400)
            return
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "Invalid JSON request body"}, status=400)
            return
        if not isinstance(payload, dict):
            self._send_json({"error": "JSON body must be an object"}, status=400)
            return
        action = self.path.split("?", 1)[0].replace("/api/", "", 1)

        try:
            # -----------------------------------------------------------------
            # Authentication Endpoints
            # -----------------------------------------------------------------
            if action == "auth/login":
                uname = str(payload.get("username") or "")
                pw = str(payload.get("password") or "")
                ok, worker, err_msg = AUTH_STORE.authenticate(uname, pw)
                if not ok or worker is None:
                    self._send_json({"error": err_msg, "authenticated": False}, status=401)
                    return
                token = AUTH_STORE.create_session(worker)
                cookie_val = (
                    f"{auth.SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; {self._cookie_security_attrs()}; "
                    f"Max-Age={auth.SESSION_TTL_SECONDS}"
                )
                self._send_json(
                    {
                        "kind": "auth_login",
                        "authenticated": True,
                        "sessionToken": token,
                        "worker": worker,
                        "campSummary": eng.get_camp_summary(),
                        "modelMetrics": eng.get_training_metrics(),
                        "matlabFiles": list_matlab_sources(),
                        "phcPresets": oph.get_phc_presets(),
                        "maxUploadImages": MAX_UPLOAD_IMAGES,
                    },
                    extra_headers=[("Set-Cookie", cookie_val)],
                )
                return

            if action == "auth/logout":
                tok, worker_sess = self._get_auth_session()
                if worker_sess:
                    _clear_worker_screening_state(worker_sess["tokenHash"])
                if tok:
                    AUTH_STORE.revoke_session(tok)
                clear_cookie = f"{auth.SESSION_COOKIE_NAME}=; Path=/; HttpOnly; {self._cookie_security_attrs()}; Max-Age=0"
                self._send_json(
                    {"kind": "auth_logout", "authenticated": False, "worker": None},
                    extra_headers=[("Set-Cookie", clear_cookie)],
                )
                return

            if action == "auth/status":
                _, worker_sess = self._get_auth_session()
                self._send_json({
                    "kind": "auth_status",
                    "authenticated": worker_sess is not None,
                    "worker": _public_worker(worker_sess),
                })
                return

            # -----------------------------------------------------------------
            # Initialization (never leak patient records when unauthenticated)
            # -----------------------------------------------------------------
            if action == "init":
                _, worker_sess = self._get_auth_session()
                resp: Dict[str, Any] = {
                    "kind": "init_state",
                    "authenticated": worker_sess is not None,
                    "worker": _public_worker(worker_sess),
                    "phcPresets": oph.get_phc_presets(),
                    "maxUploadImages": MAX_UPLOAD_IMAGES,
                }
                if worker_sess is not None:
                    resp["campSummary"] = eng.get_camp_summary()
                    resp["modelMetrics"] = eng.get_training_metrics()
                    resp["matlabFiles"] = list_matlab_sources()
                self._send_json(resp)
                return

            if action == "reverse_geocode":
                lat = payload.get("lat")
                lon = payload.get("lon")
                allow_live = bool(payload.get("allowLiveSearch", True))
                try:
                    gps_info = oph.resolve_gps_location(lat, lon, allow_live_search=allow_live)
                except ValueError as ve:
                    self._send_json({"error": str(ve)}, status=400)
                    return
                self._send_json({"kind": "gps_resolved", "gps": gps_info})
                return

            if action == "recommend_ophthalmologists":
                rec_out = oph.recommend_ophthalmologists(
                    phc_id=payload.get("phcId"),
                    phc_query=payload.get("phcLocation"),
                    triage_tier=str(payload.get("triageTier", "NEEDS_REVIEW")),
                    lat=payload.get("lat"),
                    lon=payload.get("lon"),
                    allow_live_search=bool(payload.get("allowLiveSearch", False)),
                )
                _, worker_sess = self._get_auth_session()
                if worker_sess is not None:
                    tok_hash = worker_sess["tokenHash"]
                    with _SESSION_LOCK:
                        if tok_hash in _WORKER_LAST_SESSION:
                            _WORKER_LAST_SESSION[tok_hash]["ophthalmologists"] = rec_out
                self._send_json({
                    "kind": "ophthalmologist_recommendations",
                    "ophthalmologists": rec_out,
                })
                return

            # -----------------------------------------------------------------
            # Protected PHC Worker Endpoints
            # -----------------------------------------------------------------
            _, worker_sess = self._require_worker()
            if worker_sess is None:
                return
            tok_hash = worker_sess["tokenHash"]

            if action == "get_camp_summary":
                self._send_json({
                    "kind": "camp_summary",
                    "campSummary": eng.get_camp_summary(),
                    "phcPresets": oph.get_phc_presets(),
                    "modelMetrics": eng.get_training_metrics(),
                    "matlabFiles": list_matlab_sources(),
                    "maxUploadImages": MAX_UPLOAD_IMAGES,
                })
                return

            if action == "reset_session":
                _clear_worker_screening_state(tok_hash)
                self._send_json({"kind": "session_reset", "ok": True})
                return

            if action == "select_ophthalmologist":
                chosen = str(payload.get("recommendedOphthalmologist", "")).strip()
                with _SESSION_LOCK:
                    last_s = _WORKER_LAST_SESSION.get(tok_hash)
                    if last_s and "patientMeta" in last_s:
                        last_s["patientMeta"]["recommendedOphthalmologist"] = chosen
                self._send_json({"kind": "ophthalmologist_selected", "recommendedOphthalmologist": chosen})
                return

            if action == "run_demo_case":
                ok, err_msg = _validate_patient_meta(payload)
                if not ok:
                    self._send_json({"error": err_msg}, status=400)
                    return
                if not str(payload.get("patientId") or "").strip():
                    payload["patientId"] = _next_auto_patient_id()
                demos = eng.ensure_demo_cases()
                key = str(payload.get("demoCase", "good"))
                img_path = demos.get(key, demos["good"])
                rgb = eng.load_rgb_float(img_path)
                res = _run_pipeline(rgb, payload, owner_token_hash=tok_hash)
                self._send_json(res)
                return

            if action == "upload_and_screen":
                ok, err_msg = _validate_patient_meta(payload)
                if not ok:
                    self._send_json({"error": err_msg}, status=400)
                    return
                if not str(payload.get("patientId") or "").strip():
                    payload["patientId"] = _next_auto_patient_id()
                uri = str(payload.get("imageDataUri", ""))
                if "," in uri:
                    b64 = uri.split(",", 1)[1]
                    try:
                        img_bytes = base64.b64decode(b64, validate=True)
                        rgb = eng.load_rgb_float(img_bytes)
                    except Exception:
                        self._send_json({"error": "Invalid or unsupported retinal image file."}, status=400)
                        return
                    res = _run_pipeline(rgb, payload, owner_token_hash=tok_hash)
                    self._send_json(res)
                else:
                    self._send_json({"kind": "cancelled"})
                return

            if action == "fetch_voice_clip":
                sid = str(payload.get("sessionId") or "")
                last_s = _get_worker_screening_session(sid, tok_hash)
                tri = last_s.get("triage")
                lang = str(payload.get("language", "en"))
                if tri:
                    self._send_json({
                        "kind": "voice_clip",
                        "voiceDataUri": eng.get_voice_uri(tri["tier"], lang),
                        "adviceText": tri["advice"].get(lang, tri["advice"]["en"]),
                    })
                else:
                    self._send_json({"kind": "voice_clip", "voiceDataUri": ""})
                return

            if action == "save_camp_record":
                sid = str(payload.get("sessionId") or "")
                sess = _get_worker_screening_session(sid, tok_hash)
                if not sess:
                    self._send_json({"error": "No active screening session"}, status=400)
                    return
                meta = sess["patientMeta"]
                rec_oph = str(payload.get("recommendedOphthalmologist") or meta.get("recommendedOphthalmologist") or "").strip()
                if not rec_oph and sess.get("ophthalmologists", {}).get("recommendations"):
                    top_o = sess["ophthalmologists"]["recommendations"][0]
                    rec_oph = f"{top_o['doctorName']} ({top_o['hospitalName']})"
                phc_loc_disp = str(
                    meta.get("phcLocation")
                    or sess.get("ophthalmologists", {}).get("originLabel")
                    or "Primary Health Centre"
                )
                rec = {
                    "sessionId": sess.get("sessionId") or sid,
                    "patientName": meta.get("patientName", ""),
                    "patientId": meta.get("patientId", _next_auto_patient_id()),
                    "age": meta.get("age", ""),
                    "diabetesYears": meta.get("diabetesYears", ""),
                    "phcLocation": phc_loc_disp,
                    "recommendedOphthalmologist": rec_oph,
                    "qualityStatus": sess["quality"]["status"],
                    "gradeIndex": sess["pred"]["gradeIndex"],
                    "gradeName": sess["pred"]["gradeName"],
                    "confidence": round(sess["pred"]["confidence"], 4),
                    "triageTier": sess["triage"]["tier"],
                    "clinicianStatus": payload.get("clinicianStatus", "Accepted"),
                    "clinicianComment": payload.get("clinicianComment", ""),
                    "screenedBy": worker_sess["username"],
                }
                if meta.get("lat") is not None and meta.get("lon") is not None:
                    rec["gpsCoords"] = f"{float(meta['lat']):.5f}, {float(meta['lon']):.5f}"
                pdf_url = str(payload.get("pdfUrl") or sess.get("pdfUrl") or "").strip()
                if pdf_url:
                    rec["pdfUrl"] = pdf_url
                summary = eng.append_camp_record(rec)
                self._send_json({"kind": "camp_saved", "campSummary": summary})
                return

            if action == "generate_pdf":
                sid = str(payload.get("sessionId") or "")
                sess = _get_worker_screening_session(sid, tok_hash)
                if not sess or "prep" not in sess:
                    self._send_json({"error": "Run a gradable image first"}, status=400)
                    return
                if payload.get("recommendedOphthalmologist"):
                    sess["patientMeta"] = dict(sess["patientMeta"])
                    sess["patientMeta"]["recommendedOphthalmologist"] = str(payload["recommendedOphthalmologist"])
                pdf_path = eng.generate_pdf_report(
                    sess,
                    str(payload.get("overlayMode", "gradcam")),
                    str(payload.get("clinicianStatus", "Accepted")),
                    str(payload.get("clinicianComment", "")),
                )
                pdf_url = f"/reports/{pdf_path.name}"
                with _SESSION_LOCK:
                    if sid and sid in _SESSIONS_BY_ID:
                        _SESSIONS_BY_ID[sid]["pdfUrl"] = pdf_url
                    if tok_hash in _WORKER_LAST_SESSION:
                        _WORKER_LAST_SESSION[tok_hash]["pdfUrl"] = pdf_url
                self._send_json({
                    "kind": "pdf_generated",
                    "pdfPath": str(pdf_path),
                    "pdfUrl": pdf_url,
                })
                return

            self._send_json({"error": f"Unknown endpoint: {action}"}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)


def _run_pipeline(rgb: Any, meta: Dict[str, Any], owner_token_hash: str) -> Dict[str, Any]:
    quality = eng.check_fundus_quality(rgb)
    phc_recs = oph.recommend_ophthalmologists(
        phc_id=meta.get("phcId"),
        phc_query=meta.get("phcLocation"),
        triage_tier="RECAPTURE" if not quality["isGradable"] else "NEEDS_REVIEW",
        lat=meta.get("lat"),
        lon=meta.get("lon"),
    )
    if not quality["isGradable"]:
        tri = eng.evaluate_triage(
            quality,
            {"gradeIndex": 0, "gradeName": "Ungraded", "confidence": 0.0, "top2Margin": 0.0},
            {"counts": {"exudateClusters": 0, "haemorrhageClusters": 0, "maCandidates": 0}, "hasSignificantFindings": False},
        )
        with _SESSION_LOCK:
            sid = f"sess_{uuid.uuid4().hex[:12]}"
            sess_obj = {
                "sessionId": sid,
                "ownerTokenHash": owner_token_hash,
                "patientMeta": meta,
                "quality": quality,
                "triage": tri,
                "ophthalmologists": phc_recs,
            }
            _WORKER_LAST_SESSION[owner_token_hash] = sess_obj
            _SESSIONS_BY_ID[sid] = sess_obj
            if len(_SESSIONS_BY_ID) > 40:
                oldest = next(iter(_SESSIONS_BY_ID))
                _SESSIONS_BY_ID.pop(oldest, None)
        return {
            "kind": "screening_result",
            "sessionId": sid,
            "isGradable": False,
            "patientName": str(meta.get("patientName") or "").strip(),
            "patientId": meta.get("patientId", "PHC-2026-001"),
            "age": meta.get("age", ""),
            "diabetesYears": meta.get("diabetesYears", ""),
            "phcLocation": phc_recs["originLabel"],
            "uploadSource": meta.get("uploadSource", "upload" if meta.get("filename") else "demo"),
            "filename": meta.get("filename", ""),
            "qualityMetrics": quality["metrics"],
            "qualityReasons": quality["reasons"],
            "recaptureAdvice": quality["recaptureAdvice"],
            "originalUri": eng.encode_rgb_uri(rgb),
            "ophthalmologists": phc_recs,
        }

    prep = eng.preprocess_fundus(rgb, target_size=224)
    pred = eng.predict_dr_grade(prep, backbone=str(meta.get("backbone", "efficientnet_b0")))
    xai = eng.compute_xai_and_lesions(prep, pred)
    tri = eng.evaluate_triage(quality, pred, xai["lesions"])
    lang = str(meta.get("language", "en"))

    phc_recs = oph.recommend_ophthalmologists(
        phc_id=meta.get("phcId"),
        phc_query=meta.get("phcLocation"),
        triage_tier=tri["tier"],
        lat=meta.get("lat"),
        lon=meta.get("lon"),
    )

    with _SESSION_LOCK:
        sid = f"sess_{uuid.uuid4().hex[:12]}"
        sess_obj = {
            "sessionId": sid,
            "ownerTokenHash": owner_token_hash,
            "patientMeta": meta,
            "quality": quality,
            "prep": prep,
            "pred": pred,
            "triage": tri,
            "blendedForPdf": xai["blendedForPdf"],
            "ophthalmologists": phc_recs,
        }
        _WORKER_LAST_SESSION[owner_token_hash] = sess_obj
        _SESSIONS_BY_ID[sid] = sess_obj
        if len(_SESSIONS_BY_ID) > 40:
            oldest = next(iter(_SESSIONS_BY_ID))
            _SESSIONS_BY_ID.pop(oldest, None)

    return {
        "kind": "screening_result",
        "sessionId": sid,
        "isGradable": True,
        "patientName": str(meta.get("patientName") or "").strip(),
        "patientId": meta.get("patientId", "PHC-2026-001"),
        "age": meta.get("age", ""),
        "diabetesYears": meta.get("diabetesYears", ""),
        "phcLocation": phc_recs["originLabel"],
        "uploadSource": meta.get("uploadSource", "upload" if meta.get("filename") else "demo"),
        "filename": meta.get("filename", ""),
        "colorState": tri["colorState"],
        "triageTier": tri["tier"],
        "triageLabel": tri["label"],
        "gradeIndex": pred["gradeIndex"],
        "gradeName": pred["gradeName"],
        "stageLabels": eng.STAGE_DISPLAY_NAMES,
        "lowConfidence": bool(pred["confidence"] < 0.65),
        "confidence": pred["confidence"],
        "probabilities": pred["probabilities"],
        "reviewReasons": tri["reviewReasons"],
        "qualityStatus": quality["status"],
        "qualityMetrics": quality["metrics"],
        "lesionCounts": xai["lesions"]["counts"],
        "originalUri": eng.encode_rgb_uri(prep["enhancedRGB"]),
        "gradcamLayerUri": xai["gradcamLayerUri"],
        "gradcamLabel": xai["gradcamLabel"],
        "limeLayerUri": xai["limeLayerUri"],
        "limeLabel": xai["limeLabel"],
        "lesionLayerUri": xai["lesionLayerUri"],
        "adviceByLang": tri["advice"],
        "voiceDataUri": eng.get_voice_uri(tri["tier"], lang),
        "ophthalmologists": phc_recs,
    }


def main(
    port: Optional[int] = None,
    host: Optional[str] = None,
    open_browser: Optional[bool] = None,
    api_only: Optional[bool] = None,
    cors_origins: Optional[str] = None,
) -> None:
    global API_ONLY_MODE, CORS_ALLOW_ORIGINS
    if api_only is not None:
        API_ONLY_MODE = bool(api_only)
    if cors_origins is not None:
        CORS_ALLOW_ORIGINS = cors_origins.strip() or "*"

    env_port = os.environ.get("PORT")
    resolved_port = int(port if port is not None else (env_port or "8765"))
    default_host = "0.0.0.0" if env_port else "127.0.0.1"
    resolved_host = host or os.environ.get("HOST") or default_host
    should_open = (
        open_browser
        if open_browser is not None
        else (not env_port and not API_ONLY_MODE)
    )

    eng.ensure_demo_cases()
    eng.ensure_voice_clips()
    threading.Thread(target=eng._get_trained_cnn, args=("efficientnet_b0",), daemon=True).start()
    server = ThreadingHTTPServer((resolved_host, resolved_port), RetinaHandler)
    display_host = "127.0.0.1" if resolved_host == "0.0.0.0" else resolved_host
    url = f"http://{display_host}:{resolved_port}/"
    mode_label = "Backend API (API-Only)" if API_ONLY_MODE else "Combined Web App"
    print(f"DR-Scan {mode_label} running at {url} (bound to {resolved_host}:{resolved_port})")
    print("Press Ctrl+C to stop.")
    if should_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DR-Scan Screening Web / API Server")
    parser.add_argument("--host", default=None, help="Bind address (default 127.0.0.1, or 0.0.0.0 if PORT env is set)")
    parser.add_argument("--port", type=int, default=None, help="Port to listen on (default PORT env or 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not launch browser automatically")
    parser.add_argument("--api-only", action="store_true", help="Serve API and PDF endpoints only (no static UI)")
    parser.add_argument("--cors-origins", default=None, help="Allowed CORS origins (comma-separated or '*')")
    cli_args = parser.parse_args()
    main(
        port=cli_args.port,
        host=cli_args.host,
        open_browser=False if cli_args.no_browser else None,
        api_only=True if cli_args.api_only else None,
        cors_origins=cli_args.cors_origins,
    )
