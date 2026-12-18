// Runtime API configuration for decoupled Frontend + Backend deployment.
// - Same-origin combined mode (`python python_web/server.py`): leave apiBaseUrl as "".
// - Separate cloud deployment (e.g. Vercel/Netlify + Render/Railway): set apiBaseUrl
//   to your deployed backend URL (e.g. "https://dr-scan-api.onrender.com"), or pass
//   `?api=https://your-backend-url` in the page URL.
window.DR_SCAN_CONFIG = window.DR_SCAN_CONFIG || {
  apiBaseUrl: ""
};
