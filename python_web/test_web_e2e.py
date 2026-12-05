"""End-to-end verification for the Python Web Engine and HTTP server."""

import json
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dr_engine as eng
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

    # 2. Verify HTTP server endpoints end-to-end in-process
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.RetinaHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"

    try:
        with urllib.request.urlopen(f"{base}/") as r:
            html = r.read().decode("utf-8")
            assert r.status == 200 and "Inside the Retina" in html
            print(f"[HTTP] GET / -> 200 OK ({len(html)} bytes)")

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

        r_blur = post_json("run_demo_case", {"demoCase": "blurry", "patientId": "TEST-BLUR"})
        assert r_blur["isGradable"] is False
        print("[HTTP] POST /api/run_demo_case (blurry) -> Rejected as expected")

        r_les = post_json("run_demo_case", {"demoCase": "lesions", "patientId": "TEST-LES", "age": 58, "diabetesYears": 10, "language": "kn"})
        assert r_les["isGradable"] is True
        assert r_les["gradcamLayerUri"].startswith("data:image/png;base64,")
        assert r_les["limeLayerUri"].startswith("data:image/png;base64,")
        assert r_les["lesionLayerUri"].startswith("data:image/png;base64,")
        assert r_les["voiceDataUri"].startswith("data:audio/wav;base64,")
        print(f"[HTTP] POST /api/run_demo_case (lesions) -> Grade={r_les['gradeName']}, Triage={r_les['colorState']}, Conf={r_les['confidence']:.2f}")

        r_pdf = post_json("generate_pdf", {"overlayMode": "gradcam", "clinicianStatus": "Accepted", "clinicianComment": "Verified"})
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
