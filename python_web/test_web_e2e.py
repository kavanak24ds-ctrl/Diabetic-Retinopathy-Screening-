"""End-to-end verification for the DR-Scan Screening Web App (all 10 requirements)."""

import base64
import http.cookiejar
import io
import json
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth_store as auth
import dr_engine as eng
import ophthalmologist_finder as oph
import server as srv


def main() -> None:
    demos = eng.ensure_demo_cases()
    eng.ensure_voice_clips()

    # 1. Verify Quality Gate across all demo cases
    expected = {
        "good": "PASS",
        "borderline": "BORDERLINE",
        "blurry": "REJECT",
        "dark": "REJECT",
        "visibility": "REJECT",
        "lesions": "PASS",
    }
    for key, exp_status in expected.items():
        rgb = eng.load_rgb_float(demos[key])
        q = eng.check_fundus_quality(rgb)
        print(f"[Quality] {key:11s} -> {q['status']:10s} (expected {exp_status})")
        assert q["status"] == exp_status, f"{key} gave {q['status']}, expected {exp_status}"

    # 2. Verify all 5 DR stages (0..4) produce valid calibrated predictions
    npz_path = eng.ROOT_DIR / "data" / "hf_cache" / "aptos_224.npz"
    if npz_path.exists():
        loaded = np.load(npz_path)
        imgs = loaded["images"]
        seen_grades = {}
        for idx in range(len(imgs)):
            if len(seen_grades) == 5:
                break
            rgb_f = imgs[idx].astype(np.float64) / 255.0
            prep = {"enhancedRGB": rgb_f, "claheGreen": rgb_f[:, :, 1], "fovMask": (rgb_f.max(axis=2) > 0.045)}
            pred = eng.predict_dr_grade(prep, backbone="efficientnet_b0")
            gi = pred["gradeIndex"]
            if gi not in seen_grades:
                seen_grades[gi] = (idx, pred, prep)
        assert len(seen_grades) == 5, f"Expected all 5 DR grades, got {sorted(seen_grades.keys())}"
        for gi in range(5):
            idx, pred, _ = seen_grades[gi]
            assert abs(sum(pred["probabilities"]) - 1.0) < 1e-4
            assert abs(pred["confidence"] - pred["probabilities"][gi]) < 1e-6
            assert pred["gradeName"] == eng.STAGE_DISPLAY_NAMES[gi]
            print(f"[Model Grade {gi}] {pred['gradeName']:17s} conf={pred['confidence']*100:5.1f}% (sample #{idx})")

    # 3. Verify Ophthalmologist Finder & GPS origin resolution
    rec_out = oph.recommend_ophthalmologists(phc_id="phc_yelahanka", triage_tier="REFERABLE")
    assert len(rec_out["recommendations"]) >= 3
    gps_mysuru = oph.resolve_gps_location(12.2958, 76.6394, allow_live_search=False)
    assert gps_mysuru["nearestPhcId"] == "phc_mysuru"
    rec_gps = oph.recommend_ophthalmologists(
        phc_query="Yelahanka General Hospital / PHC",
        lat=12.2958,
        lon=76.6394,
        allow_live_search=False,
    )
    assert rec_gps["originMode"] == "gps"
    assert "Mysuru" in rec_gps["originLabel"], f"Expected GPS label near Mysuru, got {rec_gps['originLabel']}"
    print(f"[OphFinder+GPS] {rec_gps['originLabel']} -> top: {rec_gps['recommendations'][0]['hospitalName']} ({rec_gps['recommendations'][0]['distanceKm']} km)")

    # 4. Verify real phc_workers.json has PBKDF2 hashes and no plaintext passwords
    workers_json_path = Path(__file__).resolve().parent / "phc_workers.json"
    assert workers_json_path.exists(), "phc_workers.json must exist"
    workers_data = json.loads(workers_json_path.read_text(encoding="utf-8"))["workers"]
    assert len(workers_data) >= 3
    for w in workers_data:
        assert w["passwordHash"].startswith("pbkdf2_sha256$")
        assert "password" not in w

    # 5. Verify HTTP server endpoints, auth, validation, GPS, auto-reset & history end-to-end
    orig_auth_store = srv.AUTH_STORE
    orig_camp_dir = eng.CAMP_DIR

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        test_workers_file = tmp_path / "workers.json"
        test_sessions_db = tmp_path / "sessions.db"
        test_camp_dir = tmp_path / "camp_logs"
        test_camp_dir.mkdir(parents=True, exist_ok=True)

        test_store = auth.PHCAuthStore(workers_file=test_workers_file, sessions_db=test_sessions_db)
        test_pw = "TestWorker#Pass99"
        test_store.upsert_worker(
            username="test_phc_worker",
            password=test_pw,
            full_name="Test PHC Screener",
            phc_id="phc_yelahanka",
            phc_name="Yelahanka General Hospital / PHC",
        )

        srv.AUTH_STORE = test_store
        eng.CAMP_DIR = test_camp_dir

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.RetinaHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{port}"

        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

        def post_json(ep: str, payload: dict, expect_status: int = 200) -> dict:
            req = urllib.request.Request(
                f"{base}/api/{ep}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with opener.open(req) as resp:
                    assert resp.status == expect_status, f"{ep}: got {resp.status}, expected {expect_status}"
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                assert err.code == expect_status, f"{ep}: expected HTTP {expect_status}, got {err.code}"
                return json.loads(err.read().decode("utf-8"))

        def get_raw(path: str, expect_status: int = 200) -> bytes:
            req = urllib.request.Request(f"{base}{path}", method="GET")
            try:
                with opener.open(req) as resp:
                    assert resp.status == expect_status
                    return resp.read()
            except urllib.error.HTTPError as err:
                assert err.code == expect_status, f"GET {path}: expected HTTP {expect_status}, got {err.code}"
                return err.read()

        try:
            # Verify UI HTML & static assets
            html = get_raw("/").decode("utf-8")
            assert "Inside the Retina" in html
            assert "phcLoginForm" in html and "loginUsernameInput" in html and "loginPasswordInput" in html
            assert "authRolePhcBtn" in html and "logoutBtn" in html
            assert "patientNameInput" in html
            assert "Referral Anchor" not in html
            assert "1-120" not in html
            assert "soothing-journey" in html and "eye-hero" in html
            assert "eye-hero-scan.png" not in html
            assert "datasetView" not in html and "matlabView" not in html
            assert "tabDatasetBtn" not in html and "tabMatlabBtn" not in html
            for forbidden in ("ResNet-18", "EfficientNet-B0", "Grad-CAM", "CLAHE"):
                assert forbidden not in html, f"Forbidden label '{forbidden}' leaked into UI HTML"

            css_txt = get_raw("/css/theme_retina.css").decode("utf-8")
            assert "eye-watermark.png" in css_txt

            js_txt = get_raw("/js/bridge.js").decode("utf-8")
            for secret_word in ("Yelahanka#2026", "AdminPHC#2026", "pbkdf2_sha256"):
                assert secret_word not in html and secret_word not in js_txt, "Credential leaked in frontend"
            print("[HTTP] UI HTML/CSS/JS checks passed (watermark, no Referral Anchor, no leaked credentials)")

            # Public init must NOT leak campSummary when unauthenticated
            r_init_anon = post_json("init", {})
            assert r_init_anon["authenticated"] is False
            assert "campSummary" not in r_init_anon
            assert len(r_init_anon.get("phcPresets", [])) >= 10
            assert r_init_anon.get("maxUploadImages") == 5

            # Unauthorized access checks (401)
            for protected_ep in ("run_demo_case", "upload_and_screen", "save_camp_record", "generate_pdf", "get_camp_summary", "reset_session"):
                r_unauth = post_json(protected_ep, {}, expect_status=401)
                assert r_unauth.get("authRequired") is True
            get_raw("/reports/anything.pdf", expect_status=401)
            print("[Auth] Unauthenticated access strictly blocked across all PHC endpoints and reports (401)")

            # Failed logins
            r_bad_user = post_json("auth/login", {"username": "unknown_worker", "password": test_pw}, expect_status=401)
            assert r_bad_user["authenticated"] is False
            r_bad_pw = post_json("auth/login", {"username": "test_phc_worker", "password": "wrong_password"}, expect_status=401)
            assert r_bad_pw["authenticated"] is False
            r_empty_pw = post_json("auth/login", {"username": "test_phc_worker", "password": ""}, expect_status=401)
            assert "password" in r_empty_pw["error"].lower()
            print("[Auth] Invalid username/password rejections verified")

            # Valid login
            r_login = post_json("auth/login", {"username": "test_phc_worker", "password": test_pw})
            assert r_login["authenticated"] is True
            assert r_login["worker"]["username"] == "test_phc_worker"
            assert "passwordHash" not in r_login["worker"]
            assert r_login["modelMetrics"]["datasets"]["aptos2019"]["total"] == 3662

            r_init_auth = post_json("init", {})
            assert r_init_auth["authenticated"] is True
            assert "campSummary" in r_init_auth
            print("[Auth] Valid PHC worker login & session cookie persistence verified")

            # Requirement 1: Patient Name Validation
            r_no_name = post_json("run_demo_case", {"demoCase": "good", "patientName": "", "age": 45, "diabetesYears": 5}, expect_status=400)
            assert r_no_name["error"] == "Please enter the patient's name to continue."
            for bad_name in ("Asha123", "Dr. Asha", "Asha-Devi", "Asha@Home", "12345", "Asha_K"):
                r_bn = post_json("run_demo_case", {"demoCase": "good", "patientName": bad_name, "age": 45, "diabetesYears": 5}, expect_status=400)
                assert "alphabet" in r_bn["error"].lower() or "letters" in r_bn["error"].lower()

            # Requirement 2: Age Validation (> 0, no arbitrary upper limit)
            for bad_age in ("", 0, -5, -0.5, "abc", True):
                r_ba = post_json("run_demo_case", {"demoCase": "good", "patientName": "Asha Devi", "age": bad_age, "diabetesYears": 5}, expect_status=400)
                assert "age" in r_ba["error"].lower()

            # Requirement 3: Diabetes Duration Validation (> 0, < age, no arbitrary upper cap)
            for bad_dm in ("", 0, -1, "ten", 45, 50, True):
                r_bdm = post_json("run_demo_case", {"demoCase": "good", "patientName": "Asha Devi", "age": 45, "diabetesYears": bad_dm}, expect_status=400)
                assert "diabetes" in r_bdm["error"].lower()

            # High age (> 120) and high diabetes duration (> 90 but < age) + decimal age accepted
            r_high_age = post_json("run_demo_case", {"demoCase": "good", "patientName": "Centenarian Patient", "age": 135, "diabetesYears": 95})
            assert r_high_age["isGradable"] is True
            assert r_high_age["age"] == 135 and r_high_age["diabetesYears"] == 95
            r_dec_age = post_json("run_demo_case", {"demoCase": "good", "patientName": "Young Patient", "age": 10.5, "diabetesYears": 1.5})
            assert r_dec_age["isGradable"] is True
            print("[Validation] Name (alpha+spaces), positive Age (no upper cap), and Diabetes (< Age) checks passed")

            # Quality reject test
            r_blur = post_json("run_demo_case", {"demoCase": "blurry", "patientId": "TEST-BLUR", "patientName": "Test Blur", "age": 50, "diabetesYears": 5})
            assert r_blur["isGradable"] is False

            # Reverse geocode endpoint
            r_rev = post_json("reverse_geocode", {"lat": 12.2958, "lon": 76.6394, "allowLiveSearch": False})
            assert r_rev["gps"]["nearestPhcId"] == "phc_mysuru"

            # Upload & screen with GPS + patient details
            les_bytes = Path(demos["lesions"]).read_bytes()
            data_uri = "data:image/png;base64," + base64.b64encode(les_bytes).decode("ascii")
            r_up = post_json("upload_and_screen", {
                "imageDataUri": data_uri,
                "filename": "test_fundus.png",
                "uploadSource": "upload",
                "patientName": "Lakshmi   Devi",
                "patientId": "TEST-UP-01",
                "age": 58,
                "diabetesYears": 10,
                "phcLocation": "Near Mysuru (GPS 12.2958, 76.6394)",
                "lat": 12.2958,
                "lon": 76.6394,
                "language": "kn",
            })
            assert r_up["isGradable"] is True
            assert r_up["patientName"] == "Lakshmi Devi"
            assert r_up["age"] == 58 and r_up["diabetesYears"] == 10
            assert "Mysuru" in r_up["phcLocation"]
            assert "modelName" not in r_up
            assert "Grad-CAM" not in r_up["gradcamLabel"]
            assert "LIME" not in r_up["limeLabel"]
            assert len(r_up["probabilities"]) == 5

            # Save camp record & generate PDF
            r_pdf = post_json("generate_pdf", {
                "sessionId": r_up["sessionId"],
                "overlayMode": "gradcam",
                "clinicianStatus": "Accepted",
                "clinicianComment": "Verified",
                "recommendedOphthalmologist": r_up["ophthalmologists"]["recommendations"][0]["hospitalName"],
            })
            assert r_pdf["kind"] == "pdf_generated"

            r_camp = post_json("save_camp_record", {
                "sessionId": r_up["sessionId"],
                "clinicianStatus": "Accepted",
                "clinicianComment": "Refer to retina clinic",
                "recommendedOphthalmologist": r_up["ophthalmologists"]["recommendations"][0]["hospitalName"],
                "pdfUrl": r_pdf["pdfUrl"],
            })
            assert r_camp["kind"] == "camp_saved"
            rec0 = r_camp["campSummary"]["recentRecords"][0]
            assert rec0["patientName"] == "Lakshmi Devi"
            assert rec0["screenedBy"] == "test_phc_worker"
            assert rec0["pdfUrl"] == r_pdf["pdfUrl"]

            pdf_bytes = get_raw(r_pdf["pdfUrl"])
            assert pdf_bytes[:4] == b"%PDF"

            # Reset session clears active state WITHOUT deleting camp history or PDFs
            r_rst = post_json("reset_session", {})
            assert r_rst["ok"] is True
            post_json("save_camp_record", {"clinicianStatus": "Accepted"}, expect_status=400)
            r_hist = post_json("get_camp_summary", {})
            assert r_hist["campSummary"]["totalScreened"] >= 1
            assert r_hist["campSummary"]["recentRecords"][0]["patientName"] == "Lakshmi Devi"
            assert get_raw(r_pdf["pdfUrl"])[:4] == b"%PDF"
            print("[SessionReset] Active screening state cleared while camp history & PDF preserved")

            # MATLAB endpoints still work
            m_json = json.loads(get_raw("/api/matlab_file?path=src/grading/predictDRGrade.m").decode("utf-8"))
            assert "function pred = predictDRGrade" in m_json["content"]
            z_bytes = get_raw("/api/matlab_bundle.zip")
            with zipfile.ZipFile(io.BytesIO(z_bytes)) as zf:
                assert "app/DRScreeningApp.m" in zf.namelist()

            # Logout invalidates session
            r_out = post_json("auth/logout", {})
            assert r_out["authenticated"] is False
            post_json("get_camp_summary", {}, expect_status=401)
            get_raw(r_pdf["pdfUrl"], expect_status=401)
            print("[Auth] Logout invalidated session and re-locked protected routes")

            Path(r_pdf["pdfPath"]).unlink(missing_ok=True)
        finally:
            httpd.shutdown()
            httpd.server_close()
            srv.AUTH_STORE = orig_auth_store
            eng.CAMP_DIR = orig_camp_dir

    print("\nALL DR-SCAN E2E CHECKS PASSED.")


if __name__ == "__main__":
    main()
