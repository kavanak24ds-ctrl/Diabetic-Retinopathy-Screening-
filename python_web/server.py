"""
Local Web Server for "Inside the Retina" DR Screening Dashboard.
Serves ui/ static files and exposes JSON endpoints under /api/* using only
Python's built-in http.server + dr_engine.py (zero MATLAB license needed).
"""

from __future__ import annotations

import base64
import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

import dr_engine as eng
import ophthalmologist_finder as oph

UI_DIR = eng.ROOT_DIR / "ui"
REPORTS_DIR = eng.REPORTS_DIR

_LAST_SESSION: Dict[str, Any] = {}
_SESSION_LOCK = threading.Lock()


class RetinaHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Clean concise console log
        print(f"[WEB] {self.address_string()} - {fmt % args}")

    def _send_json(self, obj: Dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404, "File not found")
            return
        mime, _ = mimetypes.guess_type(str(path))
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/health":
            self._send_json({"ok": True, "engine": "python_web"})
            return

        if clean_path.startswith("/reports/"):
            rel = clean_path[len("/reports/"):]
            target = (REPORTS_DIR / rel).resolve()
            if REPORTS_DIR.resolve() in target.parents:
                self._send_file(target)
            else:
                self.send_error(403)
            return

        rel_ui = "index.html" if clean_path in ("/", "") else clean_path.lstrip("/")
        target = (UI_DIR / rel_ui).resolve()
        if UI_DIR.resolve() == target or UI_DIR.resolve() in target.parents:
            self._send_file(target)
        else:
            self.send_error(403)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b"{}"
        payload = json.loads(body.decode("utf-8")) if body else {}
        action = self.path.split("?", 1)[0].replace("/api/", "", 1)

        try:
            if action in ("init", "get_camp_summary"):
                self._send_json({
                    "kind": "camp_summary",
                    "campSummary": eng.get_camp_summary(),
                    "phcPresets": oph.get_phc_presets(),
                    "modelMetrics": eng.get_training_metrics(),
                })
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
                with _SESSION_LOCK:
                    if _LAST_SESSION:
                        _LAST_SESSION["ophthalmologists"] = rec_out
                self._send_json({
                    "kind": "ophthalmologist_recommendations",
                    "ophthalmologists": rec_out,
                })
                return

            if action == "select_ophthalmologist":
                chosen = str(payload.get("recommendedOphthalmologist", "")).strip()
                with _SESSION_LOCK:
                    if _LAST_SESSION and "patientMeta" in _LAST_SESSION:
                        _LAST_SESSION["patientMeta"]["recommendedOphthalmologist"] = chosen
                self._send_json({"kind": "ophthalmologist_selected", "recommendedOphthalmologist": chosen})
                return

            if action == "run_demo_case":
                demos = eng.ensure_demo_cases()
                key = str(payload.get("demoCase", "good"))
                img_path = demos.get(key, demos["good"])
                rgb = eng.load_rgb_float(img_path)
                res = _run_pipeline(rgb, payload)
                self._send_json(res)
                return

            if action == "upload_and_screen":
                uri = str(payload.get("imageDataUri", ""))
                if "," in uri:
                    b64 = uri.split(",", 1)[1]
                    rgb = eng.load_rgb_float(base64.b64decode(b64))
                    res = _run_pipeline(rgb, payload)
                    self._send_json(res)
                else:
                    self._send_json({"kind": "cancelled"})
                return

            if action == "fetch_voice_clip":
                with _SESSION_LOCK:
                    tri = _LAST_SESSION.get("triage")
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
                with _SESSION_LOCK:
                    sess = dict(_LAST_SESSION)
                if not sess:
                    self._send_json({"error": "No active screening session"}, status=400)
                    return
                meta = sess["patientMeta"]
                rec_oph = str(payload.get("recommendedOphthalmologist") or meta.get("recommendedOphthalmologist") or "").strip()
                if not rec_oph and sess.get("ophthalmologists", {}).get("recommendations"):
                    top_o = sess["ophthalmologists"]["recommendations"][0]
                    rec_oph = f"{top_o['doctorName']} ({top_o['hospitalName']})"
                rec = {
                    "patientName": meta.get("patientName", "Walk-in Patient"),
                    "patientId": meta.get("patientId", "PHC-001"),
                    "age": meta.get("age", 0),
                    "diabetesYears": meta.get("diabetesYears", 0),
                    "phcLocation": meta.get("phcLocation", "Primary Health Centre"),
                    "recommendedOphthalmologist": rec_oph,
                    "qualityStatus": sess["quality"]["status"],
                    "gradeIndex": sess["pred"]["gradeIndex"],
                    "gradeName": sess["pred"]["gradeName"],
                    "confidence": round(sess["pred"]["confidence"], 4),
                    "triageTier": sess["triage"]["tier"],
                    "clinicianStatus": payload.get("clinicianStatus", "Accepted"),
                    "clinicianComment": payload.get("clinicianComment", ""),
                }
                summary = eng.append_camp_record(rec)
                self._send_json({"kind": "camp_saved", "campSummary": summary})
                return

            if action == "generate_pdf":
                with _SESSION_LOCK:
                    sess = dict(_LAST_SESSION)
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
                self._send_json({
                    "kind": "pdf_generated",
                    "pdfPath": str(pdf_path),
                    "pdfUrl": f"/reports/{pdf_path.name}",
                })
                return

            self.send_error(404, f"Unknown endpoint: {action}")
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)


def _run_pipeline(rgb: Any, meta: Dict[str, Any]) -> Dict[str, Any]:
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
            _LAST_SESSION.clear()
            _LAST_SESSION.update({
                "patientMeta": meta,
                "quality": quality,
                "triage": tri,
                "ophthalmologists": phc_recs,
            })
        return {
            "kind": "screening_result",
            "isGradable": False,
            "patientName": meta.get("patientName", "Walk-in Patient"),
            "patientId": meta.get("patientId", "PHC-2026-001"),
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
    pred = eng.predict_dr_grade(prep, backbone=str(meta.get("backbone", "resnet18")))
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
        _LAST_SESSION.clear()
        _LAST_SESSION.update({
            "patientMeta": meta,
            "quality": quality,
            "prep": prep,
            "pred": pred,
            "triage": tri,
            "blendedForPdf": xai["blendedForPdf"],
            "ophthalmologists": phc_recs,
        })

    return {
        "kind": "screening_result",
        "isGradable": True,
        "patientName": meta.get("patientName", "Walk-in Patient"),
        "patientId": meta.get("patientId", "PHC-2026-001"),
        "age": meta.get("age", 0),
        "diabetesYears": meta.get("diabetesYears", 0),
        "phcLocation": phc_recs["originLabel"],
        "uploadSource": meta.get("uploadSource", "upload" if meta.get("filename") else "demo"),
        "filename": meta.get("filename", ""),
        "colorState": tri["colorState"],
        "triageTier": tri["tier"],
        "triageLabel": tri["label"],
        "gradeIndex": pred["gradeIndex"],
        "gradeName": pred["gradeName"],
        "modelName": pred["modelName"],
        "isTrainedModel": pred.get("isTrainedModel", False),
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


def main(port: int = 8765, open_browser: bool = True) -> None:
    eng.ensure_demo_cases()
    eng.ensure_voice_clips()
    server = ThreadingHTTPServer(("127.0.0.1", port), RetinaHandler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Inside the Retina Web App running at {url}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        server.server_close()


if __name__ == "__main__":
    main()
