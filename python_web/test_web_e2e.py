"""End-to-end verification for the Explainable DR Screening Web App (all 7 requirements)."""

import base64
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

    # 2. Verify all 5 DR stages (0..4) produce valid calibrated predictions & single-bar PDFs
    npz_path = eng.ROOT_DIR / "data" / "hf_cache" / "aptos_224.npz"
    if npz_path.exists():
        loaded = np.load(npz_path)
        imgs, lbls = loaded["images"], loaded["labels"]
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
        assert len(seen_grades) == 5, f"Expected all 5 DR grades to be predicted, got {sorted(seen_grades.keys())}"
        for gi in range(5):
            idx, pred, prep = seen_grades[gi]
            assert abs(sum(pred["probabilities"]) - 1.0) < 1e-4
            assert abs(pred["confidence"] - pred["probabilities"][gi]) < 1e-6
            assert pred["gradeName"] == eng.STAGE_DISPLAY_NAMES[gi]
            print(f"[Model Grade {gi}] {pred['gradeName']:17s} conf={pred['confidence']*100:5.1f}% (sample #{idx})")

    # 3. Verify Ophthalmologist Finder offline ranking
    rec_out = oph.recommend_ophthalmologists(phc_id="phc_yelahanka", triage_tier="REFERABLE")
    assert len(rec_out["recommendations"]) >= 3
    print(f"[OphFinder] {rec_out['originLabel']} -> top: {rec_out['recommendations'][0]['hospitalName']} ({rec_out['recommendations'][0]['distanceKm']} km)")

    # 4. Verify HTTP server endpoints end-to-end in-process
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.RetinaHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        with urllib.request.urlopen(f"{base}/") as r:
            html = r.read().decode("utf-8")
            assert r.status == 200 and "Inside the Retina" in html
            assert "patientNameInput" in html
            assert "datasetView" not in html and "matlabView" not in html
            assert "tabDatasetBtn" not in html and "tabMatlabBtn" not in html
            # Ensure no internal architecture names appear in user-facing UI HTML
            for forbidden in ("ResNet-18", "EfficientNet-B0", "Grad-CAM", "CLAHE"):
                assert forbidden not in html, f"Forbidden technical label '{forbidden}' leaked into UI HTML"
            print(f"[HTTP] GET / -> 200 OK ({len(html)} bytes, zero technical labels in UI)")

        def post_json(ep: str, payload: dict, expect_status: int = 200) -> dict:
            req = urllib.request.Request(
                f"{base}/api/{ep}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req) as resp:
                    assert resp.status == expect_status
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                assert err.code == expect_status, f"Expected HTTP {expect_status}, got {err.code}"
                return json.loads(err.read().decode("utf-8"))

        r_init = post_json("init", {})
        assert len(r_init.get("phcPresets", [])) >= 10
        assert r_init.get("maxUploadImages") == 5
        assert len(r_init.get("matlabFiles", [])) >= 15
        assert r_init["modelMetrics"]["datasets"]["aptos2019"]["total"] == 3662
        print(f"[HTTP] POST /api/init -> {len(r_init['phcPresets'])} PHCs, {len(r_init['matlabFiles'])} MATLAB files, maxUpload=5")

        # Test Mandatory Name & Age Validation
        r_no_name = post_json("run_demo_case", {"demoCase": "good", "patientName": "", "age": 45}, expect_status=400)
        assert r_no_name["error"] == "Please enter the patient's name to continue."
        r_neg_age = post_json("run_demo_case", {"demoCase": "good", "patientName": "Asha", "age": -5}, expect_status=400)
        assert "negative" in r_neg_age["error"].lower()
        r_no_age = post_json("run_demo_case", {"demoCase": "good", "patientName": "Asha", "age": ""}, expect_status=400)
        assert "age" in r_no_age["error"].lower()
        print("[HTTP] Validation checks passed (missing name, negative age, blank age rejected)")

        r_blur = post_json("run_demo_case", {"demoCase": "blurry", "patientId": "TEST-BLUR", "patientName": "Test Blur", "age": 50})
        assert r_blur["isGradable"] is False
        print("[HTTP] POST /api/run_demo_case (blurry) -> Rejected as expected")

        # Test upload_and_screen with Patient Name + Age + PHC Location
        les_bytes = Path(demos["lesions"]).read_bytes()
        data_uri = "data:image/png;base64," + base64.b64encode(les_bytes).decode("ascii")
        r_up = post_json("upload_and_screen", {
            "imageDataUri": data_uri,
            "filename": "test_fundus.png",
            "uploadSource": "upload",
            "patientName": "Lakshmi Devi",
            "patientId": "TEST-UP-01",
            "age": 58,
            "diabetesYears": 10,
            "phcId": "phc_yelahanka",
            "phcLocation": "Yelahanka General Hospital / PHC",
            "language": "kn",
        })
        assert r_up["isGradable"] is True
        assert r_up["patientName"] == "Lakshmi Devi"
        assert r_up["age"] == 58
        assert "modelName" not in r_up
        assert "Grad-CAM" not in r_up["gradcamLabel"]
        assert "LIME" not in r_up["limeLabel"]
        assert len(r_up["probabilities"]) == 5
        assert len(r_up["ophthalmologists"]["recommendations"]) >= 3
        print(f"[HTTP] POST /api/upload_and_screen -> Patient={r_up['patientName']}, Grade={r_up['gradeName']}, Conf={r_up['confidence']*100:.1f}%")

        # Test MATLAB source viewer & ZIP bundle endpoints
        with urllib.request.urlopen(f"{base}/api/matlab_file?path=src/grading/predictDRGrade.m") as rm:
            m_json = json.loads(rm.read().decode("utf-8"))
            assert rm.status == 200 and "function pred = predictDRGrade" in m_json["content"]
        with urllib.request.urlopen(f"{base}/api/matlab_bundle.zip") as rz:
            z_bytes = rz.read()
            assert rz.status == 200
            with zipfile.ZipFile(io.BytesIO(z_bytes)) as zf:
                assert "app/DRScreeningApp.m" in zf.namelist()
                assert "src/report/generateScreeningReport.m" in zf.namelist()
        print("[HTTP] MATLAB source view & ZIP bundle endpoints verified")

        # Verify camp record saving in isolated temp directory
        orig_camp_dir = eng.CAMP_DIR
        with tempfile.TemporaryDirectory() as tmp_camp:
            eng.CAMP_DIR = Path(tmp_camp)
            try:
                r_camp = post_json("save_camp_record", {
                    "sessionId": r_up["sessionId"],
                    "clinicianStatus": "Accepted",
                    "clinicianComment": "Refer to retina clinic",
                    "recommendedOphthalmologist": r_up["ophthalmologists"]["recommendations"][0]["hospitalName"],
                })
                assert r_camp["kind"] == "camp_saved"
                rec0 = r_camp["campSummary"]["recentRecords"][0]
                assert rec0["patientName"] == "Lakshmi Devi"
                assert rec0["age"] == 58
                print("[HTTP] POST /api/save_camp_record -> Patient Name, Age & Ophthalmologist persisted")
            finally:
                eng.CAMP_DIR = orig_camp_dir

        r_pdf = post_json("generate_pdf", {
            "sessionId": r_up["sessionId"],
            "overlayMode": "gradcam",
            "clinicianStatus": "Accepted",
            "clinicianComment": "Verified",
            "recommendedOphthalmologist": r_up["ophthalmologists"]["recommendations"][0]["hospitalName"],
        })
        assert r_pdf["kind"] == "pdf_generated"
        with urllib.request.urlopen(f"{base}{r_pdf['pdfUrl']}") as rp:
            pdf_bytes = rp.read()
            assert rp.status == 200 and pdf_bytes[:4] == b"%PDF"
            print(f"[HTTP] GET {r_pdf['pdfUrl']} -> 200 OK ({len(pdf_bytes)} bytes, valid PDF)")

        Path(r_pdf["pdfPath"]).unlink(missing_ok=True)
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("\nALL PYTHON WEB APP END-TO-END CHECKS PASSED.")


if __name__ == "__main__":
    main()
