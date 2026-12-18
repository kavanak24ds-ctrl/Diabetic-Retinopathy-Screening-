"""End-to-end verification for decoupled Frontend + Backend split deployment."""

import base64
import json
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth_store as auth
import dr_engine as eng
import frontend_server as fe
import server as srv


def main() -> None:
    demos = eng.ensure_demo_cases()
    eng.ensure_voice_clips()

    orig_auth_store = srv.AUTH_STORE
    orig_camp_dir = eng.CAMP_DIR
    orig_reports_dir = eng.REPORTS_DIR
    orig_srv_reports_dir = srv.REPORTS_DIR
    orig_api_only = srv.API_ONLY_MODE
    orig_cors = srv.CORS_ALLOW_ORIGINS
    orig_fe_api = fe.CONFIGURED_API_URL

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        test_workers = tmp_path / "workers.json"
        test_sessions = tmp_path / "sessions.db"
        test_camp = tmp_path / "camp_logs"
        test_reports = tmp_path / "reports"
        test_camp.mkdir(parents=True, exist_ok=True)
        test_reports.mkdir(parents=True, exist_ok=True)

        store = auth.PHCAuthStore(workers_file=test_workers, sessions_db=test_sessions)
        pw = "SplitDeploy#2026"
        store.upsert_worker(
            username="split_worker",
            password=pw,
            full_name="Split Mode Screener",
            phc_id="phc_yelahanka",
            phc_name="Yelahanka General Hospital / PHC",
        )

        srv.AUTH_STORE = store
        eng.CAMP_DIR = test_camp
        eng.REPORTS_DIR = test_reports
        srv.REPORTS_DIR = test_reports
        srv.API_ONLY_MODE = True
        srv.CORS_ALLOW_ORIGINS = "*"

        be_httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.RetinaHandler)
        be_port = be_httpd.server_address[1]
        be_url = f"http://127.0.0.1:{be_port}"

        fe.CONFIGURED_API_URL = be_url
        fe_httpd = ThreadingHTTPServer(("127.0.0.1", 0), fe.FrontendHandler)
        fe_port = fe_httpd.server_address[1]
        fe_origin = f"http://127.0.0.1:{fe_port}"

        t_be = threading.Thread(target=be_httpd.serve_forever, daemon=True)
        t_fe = threading.Thread(target=fe_httpd.serve_forever, daemon=True)
        t_be.start()
        t_fe.start()

        def http_req(url: str, method: str = "GET", headers: dict | None = None, body: bytes | None = None):
            req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return resp.status, dict(resp.headers.items()), resp.read()
            except urllib.error.HTTPError as err:
                return err.code, dict(err.headers.items()), err.read()

        def cors_post(ep: str, payload: dict, token: str = "", expect: int = 200) -> dict:
            hdrs = {
                "Content-Type": "application/json",
                "Origin": fe_origin,
            }
            if token:
                hdrs["X-Session-Token"] = token
            status, resp_hdrs, raw = http_req(
                f"{be_url}/api/{ep}",
                method="POST",
                headers=hdrs,
                body=json.dumps(payload).encode("utf-8"),
            )
            assert status == expect, f"POST /api/{ep}: got {status}, expected {expect}: {raw!r}"
            norm_hdrs = {k.lower(): v for k, v in resp_hdrs.items()}
            assert norm_hdrs.get("access-control-allow-origin") == fe_origin, (
                f"Missing CORS Allow-Origin on {ep}: {norm_hdrs}"
            )
            return json.loads(raw.decode("utf-8"))

        try:
            # 1. Verify decoupled Frontend Server
            st, hdrs, body = http_req(f"{fe_origin}/")
            assert st == 200
            html = body.decode("utf-8")
            assert "config.js" in html and "js/bridge.js" in html

            st, hdrs, body = http_req(f"{fe_origin}/config.js")
            assert st == 200
            cfg_js = body.decode("utf-8")
            assert be_url in cfg_js

            st, hdrs, body = http_req(f"{fe_origin}/health")
            assert st == 200 and json.loads(body.decode("utf-8"))["apiBaseUrl"] == be_url

            st, _, _ = http_req(f"{fe_origin}/js/bridge.js")
            assert st == 200
            st, _, _ = http_req(f"{fe_origin}/css/theme_retina.css")
            assert st == 200
            st, _, _ = http_req(f"{fe_origin}/assets/eye-watermark.png")
            assert st == 200
            st, _, _ = http_req(f"{fe_origin}/api/health")
            assert st == 404, "Frontend server must NOT serve /api/* routes"
            print(f"[Frontend] Static UI verified at {fe_origin} -> API {be_url}")

            # 2. Verify Backend API-only root & health + CORS Preflight
            st, _, body = http_req(f"{be_url}/")
            assert st == 200 and json.loads(body.decode("utf-8"))["mode"] == "api_only"

            st, _, body = http_req(f"{be_url}/api/health")
            health = json.loads(body.decode("utf-8"))
            assert st == 200 and health["ok"] is True and health["mode"] == "api_only"

            st, opt_hdrs, _ = http_req(
                f"{be_url}/api/auth/login",
                method="OPTIONS",
                headers={
                    "Origin": fe_origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type, X-Session-Token",
                },
            )
            assert st == 204
            opt_norm = {k.lower(): v for k, v in opt_hdrs.items()}
            assert opt_norm.get("access-control-allow-origin") == fe_origin
            assert "x-session-token" in opt_norm.get("access-control-allow-headers", "").lower()
            print("[Backend] API-only root, health, and CORS preflight verified")

            # 3. Cross-Origin Token Auth (no cookies)
            r_init = cors_post("init", {})
            assert r_init["authenticated"] is False and "campSummary" not in r_init
            cors_post("run_demo_case", {"demoCase": "good"}, expect=401)

            r_login = cors_post("auth/login", {"username": "split_worker", "password": pw})
            assert r_login["authenticated"] is True
            token = r_login.get("sessionToken", "")
            assert len(token) >= 20, "sessionToken must be returned for cross-origin auth"

            r_init_ok = cors_post("init", {}, token=token)
            assert r_init_ok["authenticated"] is True and "campSummary" in r_init_ok
            print("[Auth] Cross-origin X-Session-Token auth & init persistence verified")

            # 4. Run all features cross-origin: demo cases, upload, XAI, voice, GPS, specialists
            r_rej = cors_post(
                "run_demo_case",
                {"demoCase": "blurry", "patientName": "Anita Rao", "age": 55, "diabetesYears": 7},
                token=token,
            )
            assert r_rej["isGradable"] is False

            r_bad_img = cors_post(
                "upload_and_screen",
                {
                    "imageDataUri": "data:image/png;base64,bm90LWFuLWltYWdl",
                    "patientName": "Bad Image",
                    "age": 50,
                    "diabetesYears": 5,
                },
                token=token,
                expect=400,
            )
            assert "invalid" in r_bad_img["error"].lower()

            les_uri = "data:image/png;base64," + base64.b64encode(Path(demos["lesions"]).read_bytes()).decode("ascii")
            r_scr = cors_post(
                "upload_and_screen",
                {
                    "imageDataUri": les_uri,
                    "filename": "lesions.png",
                    "uploadSource": "upload",
                    "patientName": "Rohan Kulkarni",
                    "patientId": "SPL-001",
                    "age": 62,
                    "diabetesYears": 12,
                    "lat": 13.1007,
                    "lon": 77.5963,
                    "language": "en",
                },
                token=token,
            )
            assert r_scr["isGradable"] is True
            assert r_scr["gradcamLayerUri"].startswith("data:image/png;base64,")
            assert r_scr["limeLayerUri"].startswith("data:image/png;base64,")
            assert r_scr["lesionLayerUri"].startswith("data:image/png;base64,")
            assert r_scr["voiceDataUri"].startswith("data:audio/wav;base64,")
            assert len(r_scr["ophthalmologists"]["recommendations"]) >= 3

            r_voice = cors_post(
                "fetch_voice_clip",
                {"language": "kn", "sessionId": r_scr["sessionId"]},
                token=token,
            )
            assert r_voice["voiceDataUri"].startswith("data:audio/wav;base64,")

            r_geo = cors_post("reverse_geocode", {"lat": 12.2958, "lon": 76.6394, "allowLiveSearch": False})
            assert r_geo["gps"]["nearestPhcId"] == "phc_mysuru"

            # 5. Save BEFORE PDF, then Generate PDF, then update record (must NOT duplicate!)
            r_save1 = cors_post(
                "save_camp_record",
                {
                    "sessionId": r_scr["sessionId"],
                    "clinicianStatus": "Accepted",
                    "clinicianComment": "Initial note",
                },
                token=token,
            )
            assert r_save1["campSummary"]["totalScreened"] == 1

            r_pdf = cors_post(
                "generate_pdf",
                {
                    "sessionId": r_scr["sessionId"],
                    "overlayMode": "gradcam",
                    "clinicianStatus": "Accepted",
                    "clinicianComment": "Final note",
                },
                token=token,
            )
            assert r_pdf["pdfUrl"].startswith("/reports/")

            r_save2 = cors_post(
                "save_camp_record",
                {
                    "sessionId": r_scr["sessionId"],
                    "clinicianStatus": "Accepted",
                    "clinicianComment": "Final note",
                    "pdfUrl": r_pdf["pdfUrl"],
                },
                token=token,
            )
            assert r_save2["campSummary"]["totalScreened"] == 1, "Record should update in-place rather than duplicate"
            assert r_save2["campSummary"]["recentRecords"][0]["pdfUrl"] == r_pdf["pdfUrl"]

            # 6. Cross-origin authenticated PDF download via X-Session-Token
            st, pdf_hdrs, pdf_bytes = http_req(
                f"{be_url}{r_pdf['pdfUrl']}",
                headers={"Origin": fe_origin, "X-Session-Token": token},
            )
            assert st == 200 and pdf_bytes[:4] == b"%PDF"
            pdf_hdrs_norm = {k.lower(): v for k, v in pdf_hdrs.items()}
            assert pdf_hdrs_norm.get("access-control-allow-origin") == fe_origin
            print("[Features] Screening, XAI, Voice, GPS, Camp upsert & Cross-origin PDF download verified")

            # 7. Session reset & logout
            cors_post("reset_session", {}, token=token)
            cors_post("auth/logout", {}, token=token)
            cors_post("get_camp_summary", {}, token=token, expect=401)
            st_pdf_unauth, _, _ = http_req(
                f"{be_url}{r_pdf['pdfUrl']}",
                headers={"Origin": fe_origin, "X-Session-Token": token},
            )
            assert st_pdf_unauth == 401
            print("[Security] Session reset & cross-origin logout verified")
        finally:
            fe_httpd.shutdown()
            fe_httpd.server_close()
            be_httpd.shutdown()
            be_httpd.server_close()
            srv.AUTH_STORE = orig_auth_store
            eng.CAMP_DIR = orig_camp_dir
            eng.REPORTS_DIR = orig_reports_dir
            srv.REPORTS_DIR = orig_srv_reports_dir
            srv.API_ONLY_MODE = orig_api_only
            srv.CORS_ALLOW_ORIGINS = orig_cors
            fe.CONFIGURED_API_URL = orig_fe_api

    print("\nALL SPLIT FRONTEND+BACKEND DEPLOYMENT CHECKS PASSED.")


if __name__ == "__main__":
    main()
