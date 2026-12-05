"""End-to-end verification for the Python Web Engine, Ophthalmologist Finder, and HTTP server."""

import base64
import io
import json
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from PIL import Image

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
        print(f"[Quality] {key:11s} -> {q['status']:10s} (expected {exp_status}) | Lap={q['metrics']['lapVar']:.2e}, Lum={q['metrics']['meanLum']:.2f}")
        assert q["status"] == exp_status, f"{key} gave {q['status']}, expected {exp_status}"

    # 2. Verify Ophthalmologist Finder offline ranking
    rec_out = oph.recommend_ophthalmologists(phc_id="phc_yelahanka", triage_tier="REFERABLE")
    assert len(rec_out["recommendations"]) >= 3
    assert rec_out["recommendations"][0]["distanceKm"] >= 0
    print(f"[OphFinder] {rec_out['originLabel']} -> top: {rec_out['recommendations'][0]['hospitalName']} ({rec_out['recommendations'][0]['distanceKm']} km)")

    # 3. Verify HTTP server endpoints end-to-end in-process
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.RetinaHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        with urllib.request.urlopen(f"{base}/") as r:
            html = r.read().decode("utf-8")
            assert r.status == 200 and "Inside the Retina" in html
            assert "patientNameInput" in html and "uploadConfirmBox" in html
            print(f"[HTTP] GET / -> 200 OK ({len(html)} bytes)")

        with urllib.request.urlopen(f"{base}/assets/reference-bg.jpg") as r_bg:
            bg_bytes = r_bg.read()
            assert r_bg.status == 200 and len(bg_bytes) > 10_000
            print(f"[HTTP] GET /assets/reference-bg.jpg -> 200 OK ({len(bg_bytes)} bytes)")

        def post_json(ep: str, payload: dict) -> dict:
            req = urllib.request.Request(
                f"{base}/api/{ep}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        r_init = post_json("init", {})
        assert len(r_init.get("phcPresets", [])) >= 10
        print(f"[HTTP] POST /api/init -> {len(r_init['phcPresets'])} PHC presets loaded")

        r_blur = post_json("run_demo_case", {"demoCase": "blurry", "patientId": "TEST-BLUR", "patientName": "Test Blur"})
        assert r_blur["isGradable"] is False
        print("[HTTP] POST /api/run_demo_case (blurry) -> Rejected as expected")

        # Test real upload_and_screen endpoint with Patient Name + PHC Location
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
        assert r_up["uploadSource"] == "upload"
        assert r_up["filename"] == "test_fundus.png"
        assert r_up["gradcamLayerUri"].startswith("data:image/png;base64,")
        assert r_up["limeLayerUri"].startswith("data:image/png;base64,")
        assert r_up["lesionLayerUri"].startswith("data:image/png;base64,")
        assert r_up["voiceDataUri"].startswith("data:audio/wav;base64,")
        assert len(r_up["ophthalmologists"]["recommendations"]) >= 3
        print(
            f"[HTTP] POST /api/upload_and_screen -> Patient={r_up['patientName']}, "
            f"Grade={r_up['gradeName']}, Model={r_up['modelName']}, "
            f"TopOph={r_up['ophthalmologists']['recommendations'][0]['hospitalName']}"
        )

        r_oph = post_json("recommend_ophthalmologists", {"phcId": "phc_mysuru", "triageTier": "REFERABLE"})
        oph_recs = r_oph["ophthalmologists"]["recommendations"]
        assert len(oph_recs) >= 3
        print(f"[HTTP] POST /api/recommend_ophthalmologists (Mysuru) -> {oph_recs[0]['hospitalName']} ({oph_recs[0]['distanceKm']} km)")

        # Verify trained model metrics loaded
        assert "resnet18" in r_init.get("modelMetrics", {}).get("models", {})
        assert "efficientnet_b0" in r_init.get("modelMetrics", {}).get("models", {})
        print("[HTTP] Trained APTOS/IDRiD model benchmarks verified in /api/init")

        # Verify camp record saving in isolated temp directory
        orig_camp_dir = eng.CAMP_DIR
        with tempfile.TemporaryDirectory() as tmp_camp:
            eng.CAMP_DIR = Path(tmp_camp)
            try:
                r_camp = post_json("save_camp_record", {
                    "clinicianStatus": "Accepted",
                    "clinicianComment": "Refer to retina clinic",
                    "recommendedOphthalmologist": oph_recs[0]["hospitalName"],
                })
                assert r_camp["kind"] == "camp_saved"
                rec0 = r_camp["campSummary"]["recentRecords"][0]
                assert rec0["patientName"] == "Lakshmi Devi"
                assert rec0["recommendedOphthalmologist"] == oph_recs[0]["hospitalName"]
                print("[HTTP] POST /api/save_camp_record -> Patient Name & Ophthalmologist persisted")
            finally:
                eng.CAMP_DIR = orig_camp_dir

        r_pdf = post_json("generate_pdf", {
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

        # Clean up test PDF so reports/ stays clean
        Path(r_pdf["pdfPath"]).unlink(missing_ok=True)
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("\nALL PYTHON WEB APP END-TO-END CHECKS PASSED.")


if __name__ == "__main__":
    main()
