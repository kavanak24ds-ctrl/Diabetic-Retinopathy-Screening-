# Hosting the Prototype as a Web App (Architecture, Licenses & Limitations)

While our rural screening prototype is built as a **local offline desktop app** first (matching SEPM Case Study 2's zero-internet requirement), here is what is required to host the exact same MATLAB + `uihtml` app on the web for centralized PHC/hospital review.

---

## 1. Required MathWorks Products & Licenses

1. **MATLAB Compiler** — Required to package `app/DRScreeningApp.m` (along with `ui/`, `src/`, `models/`, `assets/`) into a deployable `.ctf` (Component Technology File) web app archive via `compiler.build.webAppArchive`.
2. **MATLAB Web App Server** — Hosts the `.ctf` archive over HTTP/HTTPS so clinicians can open the app in Chrome/Edge without installing MATLAB on their device.
   - *Development vs Production:* MATLAB Compiler includes a **Development Server** (limited concurrent users, single-machine testing, not for production clinical camps). Multi-user hospital deployment requires a full **MATLAB Web App Server** license.
   - *Alternative (Python/ONNX REST route):* Export the trained CNN via `exportONNXNetwork` and serve a pure web backend (e.g., FastAPI/Flask), though you lose native MATLAB `gradCAM`/`uihtml` integration and must rewrite preprocessing/report code in Python.

---

## 2. Features That Will NOT Work (or Must Change) on Web App Server

| Feature | Local Offline App Behavior | Web App Server Limitation & Required Change |
| :--- | :--- | :--- |
| **File Upload (`uigetfile`)** | Opens native OS file picker on user's laptop. | In a web browser, `uigetfile` cannot browse client disks seamlessly without Web App Server's file-upload dialog workaround or an HTML `<input type="file">` inside `uihtml` sending Base64 image bytes to MATLAB. |
| **Audio Playback (`audioplayer`)** | Plays `.wav` on the laptop speakers. | `audioplayer` in MATLAB executes on the **server**, NOT in the user's browser! **Fix:** Our `uihtml` frontend already uses HTML5 `<audio>` with Base64 WAV URIs, which **does** play in the client browser—remove the `playVoiceResult` MATLAB fallback in web builds. |
| **PDF Save Path (`reports/`)** | Saves directly to `d:\DR_Explainable_Screening\reports\`. | Saves on the **server** disk. On the web, you must serve the PDF back as a download link or `uiputfile` / Base64 blob download in JS. |
| **Offline Camp Logs (`camp_logs/`)** | Reads/writes a single local JSON/CSV file. | Concurrent web users writing to one JSON file simultaneously will cause race conditions. Replace `campLogManager` with SQLite/PostgreSQL or session-scoped storage. |
| **LIME Speed & GPU Memory** | Runs on the local laptop CPU/GPU for 1 patient. | Multiple concurrent LIME requests (`numSamples = 50`) on a CPU-only Web App Server will queue or time out; use GPU workers or compute Grad-CAM immediately and LIME on demand. |
| **Rural Connectivity** | Works with **zero internet**. | Web App Server requires stable network access to the server—unsuitable for offline village camps without local LAN/edge hosting. |

---

## 3. Separate Frontend & Backend Deployment (Python Web API + Static UI)

The Python web prototype supports **decoupled deployment** with separate Frontend and Backend URLs:

- **Backend API (`python_web/server.py --api-only`)**:
  - Supports CORS (`CORS_ALLOW_ORIGINS`, default `*`), cross-origin `X-Session-Token` & `Authorization: Bearer` authentication, `GET /api/health`, `POST /api/*`, and authenticated PDF delivery under `/reports/*`.
  - Ready for **Docker / Render / Railway / Cloud Run** via `Dockerfile`, `render.yaml`, and `requirements.txt`.
  - Local run command:
    ```powershell
    python python_web\server.py --host 127.0.0.1 --port 8000 --api-only --no-browser
    ```

- **Frontend UI (`ui/` + `python_web/frontend_server.py`)**:
  - Pure static HTML/CSS/JS bundle (`ui/`) with `ui/config.js` (`window.DR_SCAN_CONFIG.apiBaseUrl`) and optional `?api=https://...` runtime override.
  - Ready for **Vercel** (`vercel.json`) or **Netlify** (`netlify.toml`) or **Render Static Site** (`render.yaml`) — set environment variable `DR_API_BASE_URL` to your deployed Backend URL.
  - Local run command:
    ```powershell
    python python_web\frontend_server.py --host 127.0.0.1 --port 5173 --api-url http://127.0.0.1:8000
    ```
  - Or launch both at once via `run_split_demo.bat`.

