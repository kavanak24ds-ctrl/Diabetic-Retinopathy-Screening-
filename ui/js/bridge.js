/* =========================================================================
   DR-Scan Dual-Mode Bridge: Local Web App + MATLAB uihtml Support
   ========================================================================= */

let matlabComponent = null;
let currentState = null;
let activeOverlayMode = "gradcam";
let activeLang = "en";
let phcPresets = [];
let userGpsCoords = null;
let selectedOphthalmologist = "";
let lastSpecialistsData = null;
let registrationVerified = false;
let maxUploadImages = 5;
let batchResults = [];
let activeBatchIndex = 0;
let toastTimer = null;

// Authentication & Session State
let isAuthenticated = false;
let currentWorker = null;
let pendingAuthTab = null;
let sessionSavedToCamp = false;
let activePdfBlobUrl = "";

const SESSION_TOKEN_KEY = "drscan_session_token";
const API_BASE_OVERRIDE_KEY = "drscan_api_base";

function _normalizeBaseUrl(raw) {
  const s = String(raw || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  try {
    const u = new URL(s);
    if (u.protocol === "http:" || u.protocol === "https:") {
      return u.origin + u.pathname.replace(/\/+$/, "");
    }
  } catch (_) {}
  return "";
}

function getApiBase() {
  try {
    const params = new URLSearchParams(window.location.search || "");
    const qApi = params.get("api");
    if (qApi !== null) {
      if (qApi.trim() === "") {
        sessionStorage.removeItem(API_BASE_OVERRIDE_KEY);
      } else {
        const normQ = _normalizeBaseUrl(qApi);
        if (normQ) {
          sessionStorage.setItem(API_BASE_OVERRIDE_KEY, normQ);
          return normQ;
        }
      }
    }
    const stored = sessionStorage.getItem(API_BASE_OVERRIDE_KEY);
    if (stored) {
      const normS = _normalizeBaseUrl(stored);
      if (normS) return normS;
    }
  } catch (_) {}

  if (window.DR_SCAN_CONFIG && window.DR_SCAN_CONFIG.apiBaseUrl) {
    const normC = _normalizeBaseUrl(window.DR_SCAN_CONFIG.apiBaseUrl);
    if (normC) return normC;
  }

  const metaTag = document.querySelector('meta[name="dr-api-base"]');
  if (metaTag && metaTag.content) {
    const normM = _normalizeBaseUrl(metaTag.content);
    if (normM) return normM;
  }

  const h = window.location.hostname;
  const p = window.location.port;
  if ((h === "127.0.0.1" || h === "localhost") && ["3000", "4173", "5173", "5500", "8080"].includes(p)) {
    return `http://${h}:8000`;
  }
  return "";
}

function apiUrl(path) {
  if (/^https?:\/\//i.test(path)) return path;
  const cleanPath = path.startsWith("/") ? path : ("/" + path);
  const base = getApiBase();
  return base ? `${base}${cleanPath}` : cleanPath;
}

function isCrossOriginApi() {
  const base = getApiBase();
  if (!base) return false;
  try {
    return new URL(base, window.location.href).origin !== window.location.origin;
  } catch (_) {
    return true;
  }
}

function getAuthToken() {
  try {
    return sessionStorage.getItem(SESSION_TOKEN_KEY) || "";
  } catch (_) {
    return "";
  }
}

function setAuthToken(tok) {
  try {
    if (tok) sessionStorage.setItem(SESSION_TOKEN_KEY, String(tok));
    else sessionStorage.removeItem(SESSION_TOKEN_KEY);
  } catch (_) {}
}

async function _readJsonSafe(resp) {
  const raw = await resp.text();
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch (_) {
    const apiHint = getApiBase() || window.location.origin;
    throw new Error(`Unexpected server response from ${apiHint} (HTTP ${resp.status}). Check Backend URL / DR_API_BASE_URL.`);
  }
}

function apiFetch(path, options = {}) {
  const opts = { ...options };
  const headers = new Headers(opts.headers || {});
  const tok = getAuthToken();
  if (tok && !headers.has("X-Session-Token")) {
    headers.set("X-Session-Token", tok);
  }
  opts.headers = headers;
  if (!opts.credentials) {
    opts.credentials = isCrossOriginApi() ? "omit" : "same-origin";
  }
  return fetch(apiUrl(path), opts);
}

function _revokeActivePdfBlob() {
  if (activePdfBlobUrl) {
    try { URL.revokeObjectURL(activePdfBlobUrl); } catch (_) {}
    activePdfBlobUrl = "";
  }
}

async function fetchAuthenticatedPdfBlobUrl(pdfPath) {
  const resp = await apiFetch(pdfPath, { method: "GET" });
  if (resp.status === 401) {
    let msg = "Please sign in as a PHC worker to view clinical PDF reports.";
    try {
      const errData = await resp.json();
      if (errData && errData.error) msg = errData.error;
    } catch (_) {}
    _handleUnauthorized(msg);
    return "";
  }
  if (!resp.ok) {
    throw new Error(`Unable to load PDF (HTTP ${resp.status})`);
  }
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

async function openProtectedPdf(pdfPath, summaryHtml = "") {
  try {
    const blobUrl = await fetchAuthenticatedPdfBlobUrl(pdfPath);
    if (!blobUrl) return;
    _revokeActivePdfBlob();
    activePdfBlobUrl = blobUrl;

    const fileName = (String(pdfPath).split("/").pop() || "DR_Screening_Report.pdf").split("?")[0];
    const dl = document.getElementById("pdfDownloadLink");
    const openLink = document.getElementById("pdfOpenTabLink");
    const frame = document.getElementById("pdfPreviewFrame");
    const sumEl = document.getElementById("pdfModalSummary");
    if (sumEl) {
      if (summaryHtml) {
        sumEl.innerHTML = summaryHtml;
        sumEl.classList.remove("hidden");
      } else {
        sumEl.innerHTML = "";
        sumEl.classList.add("hidden");
      }
    }
    if (dl) {
      dl.href = blobUrl;
      dl.setAttribute("download", fileName);
    }
    if (openLink) openLink.href = blobUrl;
    if (frame) frame.src = blobUrl;
    document.getElementById("pdfPreviewModal").classList.remove("hidden");
  } catch (err) {
    showToast((err && err.message) || "Unable to open PDF report", "⚠");
  }
}

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setup(htmlComponent) {
  matlabComponent = htmlComponent;
  isAuthenticated = true; // MATLAB desktop mode runs locally inside uifigure
  _syncAuthChrome();
  htmlComponent.addEventListener("DataChanged", function () {
    const data = htmlComponent.Data;
    if (!data || data.source !== "matlab") return;
    handleBackendPayload(data);
  });
  sendToBackend("init", {});
}

async function sendToBackend(action, payload) {
  if (matlabComponent) {
    matlabComponent.Data = {
      source: "js",
      action: action,
      payload: payload || {},
      nonce: Date.now()
    };
    return null;
  }

  try {
    const resp = await apiFetch("/api/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    const data = await _readJsonSafe(resp);
    if (resp.status === 401) {
      _handleUnauthorized(data.error || "Please log in with your PHC worker credentials.");
      return null;
    }
    if (!resp.ok) {
      showToast(data.error || ("Request failed (HTTP " + resp.status + ")"), "⚠");
      setAppState("amber", "⚠", "Validation / Input Error");
      return null;
    }
    handleBackendPayload(data);
    return data;
  } catch (err) {
    console.error("Backend error:", err);
    setAppState("amber", "⚠", "Backend Error — Check Server");
    return null;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closePdfModal();
    }
  });
  if (!matlabComponent) {
    setTimeout(() => {
      if (!matlabComponent) sendToBackend("init", {});
    }, 60);
  }
});

// =========================================================================
// Authentication Portal & Session Handling
// =========================================================================

function _syncAuthChrome() {
  const guestBtns = document.getElementById("guestAuthButtons");
  const wrkControls = document.getElementById("workerSessionControls");
  const wrkNameEl = document.getElementById("workerSessionName");

  if (isAuthenticated) {
    if (guestBtns) guestBtns.classList.add("hidden");
    if (wrkControls) wrkControls.classList.remove("hidden");
    if (wrkNameEl) {
      wrkNameEl.textContent = currentWorker
        ? `${currentWorker.fullName} (${currentWorker.username})`
        : "PHC Worker";
    }
  } else {
    if (guestBtns) guestBtns.classList.remove("hidden");
    if (wrkControls) wrkControls.classList.add("hidden");
    if (wrkNameEl) wrkNameEl.textContent = "PHC Worker";
  }
}

function _applyWorkerDefaultPhc() {
  if (!currentWorker || !currentWorker.phcId || userGpsCoords) return;
  const sel = document.getElementById("phcSelect");
  const specSel = document.getElementById("specPhcSelect");
  if (sel && Array.from(sel.options).some((o) => o.value === currentWorker.phcId)) {
    sel.value = currentWorker.phcId;
  }
  if (specSel && Array.from(specSel.options).some((o) => o.value === currentWorker.phcId)) {
    specSel.value = currentWorker.phcId;
  }
}

function _handleUnauthorized(noticeMsg) {
  isAuthenticated = false;
  currentWorker = null;
  setAuthToken("");
  _syncAuthChrome();
  resetScreeningDashboard(false, false);
  _clearCampViewData();
  openAuthView("phc", noticeMsg || "PHC Worker authentication is required to access screening and patient records.");
}

function openAuthView(option = "phc", noticeMsg = "") {
  document.body.classList.remove("on-welcome");
  ["welcomeView", "screeningView", "specialistsView", "campView"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.add("hidden");
  });
  document.getElementById("loginView").classList.remove("hidden");
  _setActiveNavTab("");
  selectAuthOption(option);

  const noticeEl = document.getElementById("authNoticeBox");
  if (noticeMsg) {
    noticeEl.textContent = noticeMsg;
    noticeEl.classList.remove("hidden");
  } else {
    noticeEl.classList.add("hidden");
    noticeEl.textContent = "";
  }
  clearLoginError();
  if (option === "phc") {
    setTimeout(() => {
      const u = document.getElementById("loginUsernameInput");
      if (u) u.focus();
    }, 50);
  }
}

function selectAuthOption(option) {
  const isPhc = option !== "guest";
  document.getElementById("authRolePhcBtn").classList.toggle("active", isPhc);
  document.getElementById("authRoleGuestBtn").classList.toggle("active", !isPhc);
  document.getElementById("phcLoginForm").classList.toggle("hidden", !isPhc);
  document.getElementById("guestPortalPanel").classList.toggle("hidden", isPhc);
  clearLoginError();
}

function togglePasswordVisibility() {
  const pw = document.getElementById("loginPasswordInput");
  const btn = document.getElementById("togglePwBtn");
  if (!pw || !btn) return;
  const show = pw.type === "password";
  pw.type = show ? "text" : "password";
  btn.textContent = show ? "Hide" : "Show";
}

function clearLoginError() {
  const box = document.getElementById("loginErrorBox");
  if (box) {
    box.textContent = "";
    box.classList.add("hidden");
  }
}

function _showLoginError(msg) {
  const box = document.getElementById("loginErrorBox");
  if (box) {
    box.textContent = msg;
    box.classList.remove("hidden");
  }
}

async function submitPhcLogin(evt) {
  if (evt) evt.preventDefault();
  clearLoginError();

  const uEl = document.getElementById("loginUsernameInput");
  const pEl = document.getElementById("loginPasswordInput");
  const btn = document.getElementById("loginSubmitBtn");
  const username = (uEl.value || "").trim();
  const password = pEl.value || "";

  if (!username) {
    _showLoginError("Please enter your PHC worker username.");
    uEl.focus();
    return;
  }
  if (!password) {
    _showLoginError("Please enter your password.");
    pEl.focus();
    return;
  }

  btn.disabled = true;
  const prevTxt = btn.textContent;
  btn.textContent = "Verifying Credentials...";

  try {
    const resp = await apiFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password })
    });
    const data = await _readJsonSafe(resp);
    pEl.value = "";

    if (!resp.ok || !data.authenticated) {
      _showLoginError(data.error || "Invalid PHC worker username or password.");
      pEl.focus();
      return;
    }

    if (data.sessionToken) {
      setAuthToken(data.sessionToken);
    }
    handleBackendPayload(data);
    const dest = pendingAuthTab || "screening";
    pendingAuthTab = null;
    switchMainTab(dest);
    showToast(`Welcome, ${data.worker.fullName}`, "✓");
    _autoDetectGpsIfPermitted();
  } catch (err) {
    _showLoginError("Unable to reach authentication server. Please try again.");
  } finally {
    btn.disabled = false;
    btn.textContent = prevTxt;
  }
}

async function logoutPhcWorker() {
  if (!matlabComponent) {
    try {
      await apiFetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}"
      });
    } catch (_) {}
  }
  isAuthenticated = false;
  currentWorker = null;
  pendingAuthTab = null;
  setAuthToken("");
  _syncAuthChrome();
  resetScreeningDashboard(false, false);
  _clearCampViewData();
  goHome();
  showToast("Logged out of PHC Worker session", "✓");
}

function openPublicSpecialists() {
  switchMainTab("specialists");
}

// =========================================================================
// Navigation, Modals & State
// =========================================================================

function showToast(msg, icon = "✓") {
  const banner = document.getElementById("toastBanner");
  document.getElementById("toastIcon").textContent = icon;
  document.getElementById("toastText").textContent = msg;
  banner.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => banner.classList.add("hidden"), 4500);
}

function _setActiveNavTab(activeId) {
  ["tabHomeBtn", "tabScreenBtn", "tabSpecialistsBtn", "tabCampBtn"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("active", id === activeId);
  });
}

function goHome() {
  document.body.classList.add("on-welcome");
  document.getElementById("welcomeView").classList.remove("hidden");
  ["loginView", "screeningView", "specialistsView", "campView"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.add("hidden");
  });
  _setActiveNavTab("tabHomeBtn");
  setAppState("idle", "●", "Ready");
}

function enterScreening() {
  if (!isAuthenticated && !matlabComponent) {
    pendingAuthTab = "screening";
    openAuthView("phc", "PHC Worker login is required before scanning patients or viewing clinical results.");
    return;
  }
  switchMainTab("screening");
}

function switchMainTab(tab) {
  if (!matlabComponent && !isAuthenticated && (tab === "screening" || tab === "camp")) {
    pendingAuthTab = tab;
    openAuthView("phc", "Please sign in with your PHC Worker account to access PHC screening and patient history.");
    return;
  }

  document.body.classList.remove("on-welcome");
  document.getElementById("welcomeView").classList.add("hidden");
  document.getElementById("loginView").classList.add("hidden");

  const map = {
    screening: { view: "screeningView", btn: "tabScreenBtn" },
    specialists: { view: "specialistsView", btn: "tabSpecialistsBtn" },
    camp: { view: "campView", btn: "tabCampBtn" }
  };
  const chosen = map[tab] || map.screening;
  Object.values(map).forEach((m) => {
    document.getElementById(m.view).classList.toggle("hidden", m.view !== chosen.view);
  });
  _setActiveNavTab(chosen.btn);

  if (tab === "screening") _autoDetectGpsIfPermitted();
  if (tab === "camp") refreshCampSummary();
  if (tab === "specialists") searchSpecialistsTab(false);
}

function closePdfModal() {
  const modal = document.getElementById("pdfPreviewModal");
  const frame = document.getElementById("pdfPreviewFrame");
  const dl = document.getElementById("pdfDownloadLink");
  const openLink = document.getElementById("pdfOpenTabLink");
  const sum = document.getElementById("pdfModalSummary");
  if (frame) frame.src = "about:blank";
  if (dl) dl.href = "#";
  if (openLink) openLink.href = "#";
  _revokeActivePdfBlob();
  if (sum) {
    sum.innerHTML = "";
    sum.classList.add("hidden");
  }
  if (modal) modal.classList.add("hidden");
}

function setAppState(stateName) {
  document.body.setAttribute("data-state", stateName);
  const sweep = document.getElementById("scanSweepEl");
  if (sweep) sweep.classList.toggle("hidden", stateName !== "analyzing");
}

function setActiveStep(stepNum) {
  const items = document.querySelectorAll("#flowStepper .step-item");
  items.forEach((el) => {
    const s = Number(el.getAttribute("data-step"));
    el.classList.remove("active", "done");
    if (s < stepNum) el.classList.add("done");
    else if (s === stepNum) el.classList.add("active");
  });
}

// =========================================================================
// Patient Validation (Name Alpha-Only, Positive Age, Diabetes < Age)
// =========================================================================

function _clearFieldError(msgElId, inputElId) {
  const msgEl = document.getElementById(msgElId);
  const inpEl = document.getElementById(inputElId);
  if (msgEl) {
    msgEl.textContent = "";
    msgEl.classList.add("hidden");
  }
  if (inpEl) inpEl.classList.remove("input-invalid");
}

function _setFieldError(msgElId, inputElId, msg) {
  const msgEl = document.getElementById(msgElId);
  const inpEl = document.getElementById(inputElId);
  if (msgEl) {
    msgEl.textContent = msg;
    msgEl.classList.remove("hidden");
  }
  if (inpEl) inpEl.classList.add("input-invalid");
}

function _parseStrictPositiveNumber(raw) {
  const txt = String(raw || "").trim();
  if (!txt) return { empty: true, valid: false, negative: false, zero: false, value: NaN };
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(txt)) {
    return { empty: false, valid: false, negative: false, zero: false, value: NaN };
  }
  const num = Number(txt);
  if (!Number.isFinite(num)) {
    return { empty: false, valid: false, negative: false, zero: false, value: NaN };
  }
  if (num < 0) return { empty: false, valid: false, negative: true, zero: false, value: num };
  if (num === 0) return { empty: false, valid: false, negative: false, zero: true, value: 0 };
  return { empty: false, valid: true, negative: false, zero: false, value: num };
}

function onPatientFieldInput() {
  // Requirement 5: When entering new patient details, no stale previous patient data should stay displayed
  if (
    currentState !== null ||
    batchResults.length > 0 ||
    !document.getElementById("analysisResultBox").classList.contains("hidden") ||
    !document.getElementById("rejectBox").classList.contains("hidden")
  ) {
    clearScreeningResultsAndMedia(true);
  }

  _clearFieldError("nameValidationMsg", "patientNameInput");
  _clearFieldError("ageValidationMsg", "ageInput");
  _clearFieldError("dmValidationMsg", "dmInput");

  const nameVal = (document.getElementById("patientNameInput").value || "").trim();
  if (nameVal && !/^[A-Za-z ]+$/.test(nameVal)) {
    _setFieldError(
      "nameValidationMsg",
      "patientNameInput",
      "Patient name must contain only alphabetical letters (A–Z, a–z) and spaces. Numbers and special characters are not allowed."
    );
  }

  const ageParsed = _parseStrictPositiveNumber(document.getElementById("ageInput").value);
  if (!ageParsed.empty && !ageParsed.valid) {
    if (ageParsed.negative) {
      _setFieldError("ageValidationMsg", "ageInput", "Age cannot be negative. Please enter a positive value greater than zero.");
    } else if (ageParsed.zero) {
      _setFieldError("ageValidationMsg", "ageInput", "Patient age must be greater than zero.");
    } else {
      _setFieldError("ageValidationMsg", "ageInput", "Invalid age. Please enter a positive numerical value.");
    }
  }

  const dmParsed = _parseStrictPositiveNumber(document.getElementById("dmInput").value);
  if (!dmParsed.empty) {
    if (!dmParsed.valid) {
      if (dmParsed.negative) {
        _setFieldError("dmValidationMsg", "dmInput", "Diabetes duration cannot be negative. Please enter a value greater than zero.");
      } else if (dmParsed.zero) {
        _setFieldError("dmValidationMsg", "dmInput", "Diabetes duration must be greater than zero.");
      } else {
        _setFieldError("dmValidationMsg", "dmInput", "Invalid diabetes duration. Please enter a positive numerical value.");
      }
    } else if (ageParsed.valid && dmParsed.value >= ageParsed.value) {
      _setFieldError(
        "dmValidationMsg",
        "dmInput",
        `Diabetes duration (${dmParsed.value} yrs) must be strictly less than the patient's age (${ageParsed.value} yrs).`
      );
    }
  }

  if (registrationVerified) {
    const allOk =
      Boolean(nameVal) &&
      /^[A-Za-z ]+$/.test(nameVal) &&
      ageParsed.valid &&
      dmParsed.valid &&
      dmParsed.value < ageParsed.value;
    if (!allOk) {
      setRegistrationLock(false);
    }
  }
}

function setRegistrationLock(unlocked) {
  registrationVerified = Boolean(unlocked);
  document.getElementById("phcDockCard").classList.toggle("dock-locked", !registrationVerified);
  document.getElementById("captureDockCard").classList.toggle("dock-locked", !registrationVerified);
  document.getElementById("captureLockBanner").classList.toggle("hidden", registrationVerified);
  document.getElementById("regDoneBadge").classList.toggle("hidden", !registrationVerified);
  document.getElementById("regStatusTag").textContent = registrationVerified ? "Verified ✓" : "Mandatory";
}

function validatePatientRegistration(showFeedback = true) {
  _clearFieldError("nameValidationMsg", "patientNameInput");
  _clearFieldError("ageValidationMsg", "ageInput");
  _clearFieldError("dmValidationMsg", "dmInput");

  const nameEl = document.getElementById("patientNameInput");
  const ageEl = document.getElementById("ageInput");
  const dmEl = document.getElementById("dmInput");

  const nameVal = (nameEl.value || "").trim();
  if (!nameVal) {
    if (showFeedback) {
      _setFieldError("nameValidationMsg", "patientNameInput", "Please enter the patient's name to continue.");
      nameEl.focus();
      showToast("Please enter the patient's name to continue.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  if (!/^[A-Za-z ]+$/.test(nameVal)) {
    if (showFeedback) {
      _setFieldError(
        "nameValidationMsg",
        "patientNameInput",
        "Patient name must contain only alphabetical letters (A–Z, a–z) and spaces. Numbers and special characters are not allowed."
      );
      nameEl.focus();
      showToast("Patient name must contain only letters and spaces.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  const ageParsed = _parseStrictPositiveNumber(ageEl.value);
  if (ageParsed.empty) {
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", "Please enter the patient's age.");
      ageEl.focus();
      showToast("Please enter the patient's age.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }
  if (!ageParsed.valid) {
    const errMsg = ageParsed.negative
      ? "Age cannot be negative. Please enter a positive value greater than zero."
      : ageParsed.zero
        ? "Patient age must be greater than zero."
        : "Invalid age. Please enter a valid positive numerical value.";
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", errMsg);
      ageEl.focus();
      showToast(errMsg, "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  const dmParsed = _parseStrictPositiveNumber(dmEl.value);
  if (dmParsed.empty) {
    if (showFeedback) {
      _setFieldError("dmValidationMsg", "dmInput", "Please enter the patient's diabetes duration (in years).");
      dmEl.focus();
      showToast("Please enter diabetes duration (greater than zero).", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }
  if (!dmParsed.valid) {
    const dmErr = dmParsed.negative
      ? "Diabetes duration cannot be negative. Please enter a value greater than zero."
      : dmParsed.zero
        ? "Diabetes duration must be greater than zero."
        : "Invalid diabetes duration. Please enter a positive numerical value.";
    if (showFeedback) {
      _setFieldError("dmValidationMsg", "dmInput", dmErr);
      dmEl.focus();
      showToast(dmErr, "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  if (dmParsed.value >= ageParsed.value) {
    const condMsg = `Diabetes duration (${dmParsed.value} yrs) must be strictly less than the patient's age (${ageParsed.value} yrs).`;
    if (showFeedback) {
      _setFieldError("dmValidationMsg", "dmInput", condMsg);
      dmEl.focus();
      showToast(condMsg, "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  setRegistrationLock(true);
  return true;
}

function proceedFromPatientStep() {
  if (!validatePatientRegistration(true)) {
    setActiveStep(1);
    return;
  }
  setActiveStep(2);
  showToast("Patient details verified. You may now upload fundus image(s).", "✓");
}

// =========================================================================
// Patient Meta, PHC Location & GPS
// =========================================================================

function getSelectedPhcText() {
  if (userGpsCoords && userGpsCoords.label) {
    return userGpsCoords.label;
  }
  const custom = (document.getElementById("phcCustomInput").value || "").trim();
  if (custom) return custom;
  const sel = document.getElementById("phcSelect");
  return sel && sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : "Yelahanka PHC";
}

function getPatientMeta() {
  const customPhc = (document.getElementById("phcCustomInput").value || "").trim();
  const selPhc = document.getElementById("phcSelect").value || "phc_yelahanka";
  const nameClean = (document.getElementById("patientNameInput").value || "").trim().replace(/\s+/g, " ");
  const ageVal = Number((document.getElementById("ageInput").value || "").trim());
  const dmVal = Number((document.getElementById("dmInput").value || "").trim());
  const meta = {
    patientName: nameClean,
    patientId: (document.getElementById("patientIdInput").value || "").trim(),
    age: ageVal,
    diabetesYears: dmVal,
    phcId: (customPhc || userGpsCoords) ? "" : selPhc,
    phcLocation: getSelectedPhcText(),
    language: activeLang
  };
  if (userGpsCoords) {
    meta.lat = userGpsCoords.lat;
    meta.lon = userGpsCoords.lon;
  }
  if (selectedOphthalmologist) {
    meta.recommendedOphthalmologist = selectedOphthalmologist;
  }
  return meta;
}

function _setGpsStatus(mode, text) {
  const clearBtn = document.getElementById("clearGpsBtn");
  if (clearBtn) clearBtn.classList.toggle("hidden", mode !== "active");

  ["gpsStatusText", "specGpsStatusText"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("hidden", "gps-active", "gps-error", "gps-loading");
    if (!text) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = text;
    if (mode === "active") el.classList.add("gps-active");
    else if (mode === "error") el.classList.add("gps-error");
    else if (mode === "loading") el.classList.add("gps-loading");
  });
}

function clearGpsOverride() {
  userGpsCoords = null;
  _setGpsStatus("", "");
  if (currentState || !document.getElementById("specialistsView").classList.contains("hidden")) {
    refreshNearbyOphthalmologists(false);
    if (!document.getElementById("specialistsView").classList.contains("hidden")) {
      searchSpecialistsTab(false);
    }
  }
}

function onPhcSelectionChange() {
  userGpsCoords = null;
  _setGpsStatus("", "");
  const specSel = document.getElementById("specPhcSelect");
  if (specSel) specSel.value = document.getElementById("phcSelect").value;
  if (currentState) refreshNearbyOphthalmologists(false);
}

function onCustomPhcInput() {
  if ((document.getElementById("phcCustomInput").value || "").trim()) {
    userGpsCoords = null;
    _setGpsStatus("", "");
  }
}

function syncPhcFromSpecialistsTab() {
  userGpsCoords = null;
  _setGpsStatus("", "");
  const val = document.getElementById("specPhcSelect").value;
  document.getElementById("phcSelect").value = val;
  searchSpecialistsTab(false);
}

async function _autoDetectGpsIfPermitted() {
  if (matlabComponent || userGpsCoords) return;
  if (!("geolocation" in navigator) || !navigator.permissions || !navigator.permissions.query) return;
  try {
    const status = await navigator.permissions.query({ name: "geolocation" });
    if (status && status.state === "granted") {
      useBrowserGps(true);
    }
  } catch (_) {}
}

function _isLocationContextAllowed() {
  const h = window.location.hostname;
  return Boolean(window.isSecureContext || h === "localhost" || h === "127.0.0.1" || window.location.protocol === "file:");
}

function _getPositionPromise(options) {
  return new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, options);
  });
}

async function useBrowserGps(silentMode = false) {
  if (!("geolocation" in navigator)) {
    const msg = "Geolocation is not supported in this browser. Please select your PHC from the dropdown or enter your town/PIN.";
    _setGpsStatus("error", msg);
    if (!silentMode) showToast(msg, "⚠");
    return;
  }

  if (!_isLocationContextAllowed()) {
    const secMsg = "GPS requires HTTPS or localhost. Open DR-Scan via localhost/HTTPS or select your PHC manually.";
    _setGpsStatus("error", secMsg);
    if (!silentMode) showToast(secMsg, "⚠");
    return;
  }

  if (navigator.permissions && navigator.permissions.query) {
    try {
      const perm = await navigator.permissions.query({ name: "geolocation" });
      if (perm.state === "denied") {
        const deniedMsg = "Location permission is blocked in browser settings. Enable location access for DR-Scan and retry, or choose a PHC manually.";
        _setGpsStatus("error", deniedMsg);
        if (!silentMode) showToast("Location permission denied in browser settings", "⚠");
        return;
      }
    } catch (_) {}
  }

  _setGpsStatus("loading", "Detecting PHC GPS coordinates...");

  let pos = null;
  try {
    pos = await _getPositionPromise({ enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 });
  } catch (err1) {
    // If permission denied, do not retry; otherwise try standard network/Wi-Fi accuracy fallback
    if (err1 && err1.code === 1) {
      const pMsg = "Location permission was denied. Allow location access or select your PHC from the dropdown.";
      _setGpsStatus("error", pMsg);
      if (!silentMode) showToast("Location permission denied — using selected PHC", "⚠");
      return;
    }
    try {
      pos = await _getPositionPromise({ enableHighAccuracy: false, timeout: 10000, maximumAge: 120000 });
    } catch (err2) {
      const err = err2 || err1 || {};
      let msg = "Unable to retrieve GPS location. Please verify device location settings or select your PHC manually.";
      if (err.code === 1) {
        msg = "Location permission was denied. Allow location access or select your PHC manually.";
      } else if (err.code === 2) {
        msg = "GPS / location services appear disabled or unavailable on this device. Enable location services or select a PHC manually.";
      } else if (err.code === 3) {
        msg = "Location request timed out waiting for GPS fix. Move to an open area and retry, or select a PHC manually.";
      }
      _setGpsStatus("error", msg);
      if (!silentMode) showToast(msg, "⚠");
      return;
    }
  }

  const lat = pos.coords.latitude;
  const lon = pos.coords.longitude;
  const acc = Math.round(pos.coords.accuracy || 0);
  userGpsCoords = {
    lat,
    lon,
    accuracy: acc,
    label: `GPS (${lat.toFixed(4)}, ${lon.toFixed(4)})`
  };

  // Resolve exact locality / nearest PHC name from backend
  if (!matlabComponent) {
    try {
      const resp = await apiFetch("/api/reverse_geocode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lat, lon, allowLiveSearch: true })
      });
      if (resp.ok) {
        const geoData = await resp.json();
        if (geoData.gps && geoData.gps.locationLabel) {
          userGpsCoords.label = geoData.gps.locationLabel;
          if (geoData.gps.nearestPhcId && geoData.gps.nearestPhcDistKm <= 25) {
            const sel = document.getElementById("phcSelect");
            const specSel = document.getElementById("specPhcSelect");
            if (sel && Array.from(sel.options).some((o) => o.value === geoData.gps.nearestPhcId)) {
              sel.value = geoData.gps.nearestPhcId;
            }
            if (specSel && Array.from(specSel.options).some((o) => o.value === geoData.gps.nearestPhcId)) {
              specSel.value = geoData.gps.nearestPhcId;
            }
          }
        }
      }
    } catch (_) {}
  }

  const customInp = document.getElementById("phcCustomInput");
  if (customInp) customInp.value = "";
  const accText = acc > 0 ? ` (±${acc}m)` : "";
  _setGpsStatus("active", `📍 GPS Active: ${userGpsCoords.label}${accText}`);
  if (!silentMode) showToast("PHC GPS location detected accurately", "📍");

  refreshNearbyOphthalmologists(false);
  if (!document.getElementById("specialistsView").classList.contains("hidden")) {
    searchSpecialistsTab(false);
  }
}

function refreshNearbyOphthalmologists(scrollToSection = false, allowLive = false) {
  const custom = (document.getElementById("phcCustomInput").value || "").trim();
  const payload = {
    phcId: (custom || userGpsCoords) ? "" : document.getElementById("phcSelect").value,
    phcLocation: getSelectedPhcText(),
    triageTier: (currentState && currentState.triageTier) ? currentState.triageTier : "NEEDS_REVIEW",
    allowLiveSearch: Boolean(allowLive || custom || userGpsCoords)
  };
  if (userGpsCoords && !custom) {
    payload.lat = userGpsCoords.lat;
    payload.lon = userGpsCoords.lon;
  }
  sendToBackend("recommend_ophthalmologists", payload);
  if (scrollToSection && !currentState) {
    switchMainTab("specialists");
  }
}

function searchSpecialistsTab(allowLive = true) {
  const custom = (document.getElementById("specCustomInput").value || "").trim();
  const sel = document.getElementById("specPhcSelect");
  const selText = sel && sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : "";
  const useGpsHere = Boolean(userGpsCoords && !custom);
  const payload = {
    phcId: (custom || useGpsHere) ? "" : sel.value,
    phcLocation: custom || (useGpsHere ? userGpsCoords.label : selText),
    triageTier: document.getElementById("specTriageSelect").value || "REFERABLE",
    allowLiveSearch: Boolean(allowLive || useGpsHere)
  };
  if (useGpsHere) {
    payload.lat = userGpsCoords.lat;
    payload.lon = userGpsCoords.lon;
  }
  sendToBackend("recommend_ophthalmologists", payload);
}

// =========================================================================
// Fundus Upload & Demo Screening
// =========================================================================

function triggerUpload() {
  if (!validatePatientRegistration(true)) {
    setActiveStep(1);
    return;
  }
  if (matlabComponent) {
    setAppState("analyzing", "◌", "Analyzing • Running Quality & Screening...");
    setActiveStep(3);
    const meta = getPatientMeta();
    meta.uploadSource = "upload";
    sendToBackend("upload_and_screen", meta);
  } else {
    document.getElementById("browserFileInput").click();
  }
}

function handleDropzoneDragOver(evt) {
  evt.preventDefault();
  document.getElementById("uploadDropzone").classList.add("drag-over");
}

function handleDropzoneDragLeave(evt) {
  evt.preventDefault();
  document.getElementById("uploadDropzone").classList.remove("drag-over");
}

function handleDropzoneDrop(evt) {
  evt.preventDefault();
  document.getElementById("uploadDropzone").classList.remove("drag-over");
  if (!validatePatientRegistration(true)) {
    setActiveStep(1);
    return;
  }
  const files = Array.from((evt.dataTransfer && evt.dataTransfer.files) || []);
  if (files.length > 0) processUploadedFiles(files);
}

function handleBrowserFileUpload(evt) {
  const files = Array.from((evt.target.files) || []);
  evt.target.value = "";
  if (files.length === 0) return;
  if (!validatePatientRegistration(true)) {
    setActiveStep(1);
    return;
  }
  processUploadedFiles(files);
}

function _readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function processUploadedFiles(rawFiles) {
  let files = rawFiles;
  if (files.length > maxUploadImages) {
    showToast(`Maximum ${maxUploadImages} images can be uploaded at one time. Processing first ${maxUploadImages}.`, "⚠");
    files = files.slice(0, maxUploadImages);
  }

  const dropzone = document.getElementById("uploadDropzone");
  dropzone.classList.add("is-uploaded");
  const totalSizeKb = Math.max(1, Math.round(files.reduce((s, f) => s + f.size, 0) / 1024));
  const labelTitle = files.length > 1 ? `✓ ${files.length} Fundus Images Uploaded` : "✓ Fundus Image Uploaded";
  const labelDesc = files.length > 1
    ? `${files.map((f) => f.name).join(", ")} (${totalSizeKb} KB total)`
    : `${files[0].name} (${totalSizeKb} KB)`;

  document.getElementById("uploadZoneTitle").textContent = labelTitle;
  document.getElementById("uploadZoneSub").textContent = `${labelDesc} — Click to replace`;
  document.getElementById("step1Label").textContent = "Uploaded ✓";
  document.getElementById("uploadedPillText").textContent = files.length > 1 ? `✓ ${files.length} Uploaded` : "✓ Uploaded";

  showToast(`Uploaded: ${labelDesc}`, "✓");
  setAppState("analyzing", "✓", `Uploaded (${files.length}) • Screening...`);
  setActiveStep(3);

  batchResults = [];
  activeBatchIndex = 0;
  selectedOphthalmologist = "";
  sessionSavedToCamp = false;

  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    const dataUri = await _readFileAsDataUrl(f);
    if (i === 0) {
      document.getElementById("uploadThumbImg").src = dataUri;
      document.getElementById("uploadedFileMeta").textContent = labelDesc;
      document.getElementById("uploadConfirmBox").classList.remove("hidden");
    }
    const meta = getPatientMeta();
    meta.imageDataUri = dataUri;
    meta.filename = f.name;
    meta.uploadSource = "upload";

    const resp = await apiFetch("/api/upload_and_screen", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(meta)
    });
    const resData = await _readJsonSafe(resp);
    if (resp.status === 401) {
      _handleUnauthorized(resData.error);
      return;
    }
    if (!resp.ok) {
      showToast(resData.error || "Screening failed", "⚠");
      setAppState("amber", "⚠", "Validation Error");
      return;
    }
    batchResults.push(resData);
  }

  renderBatchBar();
  if (batchResults.length > 0) {
    selectBatchItem(0);
  }
}

function renderBatchBar() {
  const bar = document.getElementById("batchQueueBar");
  if (batchResults.length <= 1) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  const pills = batchResults.map((r, idx) => {
    const tag = r.isGradable ? `${r.gradeName} (${Math.round((r.confidence || 0) * 100)}%)` : "Recapture";
    const fname = escHtml(r.filename || `Image ${idx + 1}`);
    return `<button class="batch-pill ${idx === activeBatchIndex ? "active" : ""}" onclick="selectBatchItem(${idx})">
      ${idx + 1}. ${fname} — ${escHtml(tag)}
    </button>`;
  }).join("");
  bar.innerHTML = `<strong style="font-size:0.79rem; color:#FFFFFF;">Batch (${batchResults.length}/${maxUploadImages}):</strong> ${pills}`;
}

function selectBatchItem(idx) {
  if (idx < 0 || idx >= batchResults.length) return;
  activeBatchIndex = idx;
  renderBatchBar();
  handleBackendPayload(batchResults[idx]);
}

function runDemoCase(caseKey) {
  if (!validatePatientRegistration(true)) {
    setActiveStep(1);
    return;
  }
  batchResults = [];
  activeBatchIndex = 0;
  selectedOphthalmologist = "";
  sessionSavedToCamp = false;
  renderBatchBar();

  document.getElementById("uploadDropzone").classList.remove("is-uploaded");
  document.getElementById("uploadZoneTitle").textContent = "Upload Retinal Fundus Image(s)";
  document.getElementById("uploadZoneSub").textContent = `Click or drag & drop up to ${maxUploadImages} images at once (PNG, JPG, BMP, TIFF)`;
  document.getElementById("uploadConfirmBox").classList.add("hidden");
  document.getElementById("step1Label").textContent = "Demo Loaded";

  setAppState("analyzing", "◌", "Analyzing • Processing Demo Case...");
  setActiveStep(3);
  const meta = getPatientMeta();
  meta.demoCase = caseKey;
  meta.uploadSource = "demo";
  sendToBackend("run_demo_case", meta);
}

// =========================================================================
// Dashboard Reset / Auto-Refresh After Report Generation
// =========================================================================

function clearScreeningResultsAndMedia(keepInputs = false) {
  currentState = null;
  batchResults = [];
  activeBatchIndex = 0;
  selectedOphthalmologist = "";
  sessionSavedToCamp = false;

  const bar = document.getElementById("batchQueueBar");
  if (bar) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
  }

  document.getElementById("analysisResultBox").classList.add("hidden");
  document.getElementById("rejectBox").classList.add("hidden");
  document.getElementById("emptyStateBox").classList.remove("hidden");

  // Clear uploaded files & media previews
  const fileInp = document.getElementById("browserFileInput");
  if (fileInp) fileInp.value = "";
  document.getElementById("uploadDropzone").classList.remove("is-uploaded");
  document.getElementById("uploadZoneTitle").textContent = "Upload Retinal Fundus Image(s)";
  document.getElementById("uploadZoneSub").textContent =
    `Click or drag & drop up to ${maxUploadImages} images at once (PNG, JPG, BMP, TIFF)`;
  document.getElementById("uploadConfirmBox").classList.add("hidden");
  document.getElementById("uploadThumbImg").removeAttribute("src");
  document.getElementById("uploadedFileMeta").textContent = "";
  document.getElementById("step1Label").textContent = "Upload Fundus";

  // Clear result images, metrics, ophthalmologists, notes & voice
  ["origImgEl", "overlayBaseImgEl", "overlayHeatImgEl", "rejectPreviewImg"].forEach((id) => {
    const img = document.getElementById(id);
    if (img) img.removeAttribute("src");
  });
  ["patientMetaStrip", "rejectPatientStrip", "qualityLesionPills", "confBarsContainer", "screeningOphGrid", "rejectOphList"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.innerHTML = "";
  });
  ["selectedOphBanner", "reviewFlagsText", "triageSubline", "inlineUrgencyText", "inlineGuidanceText", "localizedAdviceText", "actionStatusText", "rejectReasonsText", "rejectAdviceText"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = "";
  });
  document.getElementById("confBigText").textContent = "--%";
  document.getElementById("clinicianComment").value = "";
  document.getElementById("clinicianDecision").selectedIndex = 0;

  if (!matlabComponent && "speechSynthesis" in window) {
    try { window.speechSynthesis.cancel(); } catch (_) {}
  }
  const audioEl = document.getElementById("offlineAudioEl");
  if (audioEl) {
    audioEl.pause();
    audioEl.removeAttribute("src");
  }
  const waveEl = document.getElementById("soundWaveEl");
  if (waveEl) waveEl.classList.remove("playing");

  if (!keepInputs) {
    document.getElementById("patientNameInput").value = "";
    document.getElementById("patientIdInput").value = "";
    document.getElementById("ageInput").value = "";
    document.getElementById("dmInput").value = "";
    _clearFieldError("nameValidationMsg", "patientNameInput");
    _clearFieldError("ageValidationMsg", "ageInput");
    _clearFieldError("dmValidationMsg", "dmInput");
  }
}

function resetScreeningDashboard(notifyBackend = true, keepGps = true) {
  clearScreeningResultsAndMedia(false);
  if (!keepGps) {
    userGpsCoords = null;
    _setGpsStatus("", "");
  }
  setRegistrationLock(false);
  setActiveStep(1);
  setAppState("idle", "●", "Ready for Next Patient");

  if (notifyBackend && !matlabComponent && isAuthenticated) {
    apiFetch("/api/reset_session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).catch(() => {});
  }
}

function _clearCampViewData() {
  const ids = ["kpiTotal", "kpiReferable", "kpiReview", "kpiNotRef"];
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = "0";
  });
  const barBox = document.getElementById("campGradeBars");
  if (barBox) barBox.innerHTML = "";
  const tbody = document.getElementById("campTableBody");
  if (tbody) tbody.innerHTML = '<tr><td colspan="12" style="color:var(--text-muted);">No records saved yet.</td></tr>';
}

// =========================================================================
// Voice, Camp Save & PDF Report Generation (with Auto-Refresh)
// =========================================================================

function changeLanguage(langCode) {
  activeLang = langCode;
  if (currentState && currentState.adviceByLang) {
    document.getElementById("localizedAdviceText").textContent =
      currentState.adviceByLang[langCode] || currentState.adviceByLang.en;
  }
  sendToBackend("fetch_voice_clip", {
    language: langCode,
    sessionId: currentState ? (currentState.sessionId || "") : ""
  });
}

function playVoiceClip() {
  const audioEl = document.getElementById("offlineAudioEl");
  const waveEl = document.getElementById("soundWaveEl");
  const adviceText = document.getElementById("localizedAdviceText").textContent || "";

  if (!matlabComponent && "speechSynthesis" in window && adviceText) {
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(adviceText);
      const langMap = { en: "en-IN", kn: "kn-IN", hi: "hi-IN" };
      utter.lang = langMap[activeLang] || "en-IN";
      utter.rate = 0.95;
      waveEl.classList.add("playing");
      utter.onend = () => waveEl.classList.remove("playing");
      utter.onerror = () => waveEl.classList.remove("playing");
      window.speechSynthesis.speak(utter);
      return;
    } catch (_) {}
  }

  if (currentState && currentState.voiceDataUri) {
    audioEl.src = currentState.voiceDataUri;
    waveEl.classList.add("playing");
    audioEl.onended = () => waveEl.classList.remove("playing");
    audioEl.onerror = () => {
      waveEl.classList.remove("playing");
      if (matlabComponent) sendToBackend("play_voice_matlab", { language: activeLang });
    };
    audioEl.play().catch(() => {
      if (matlabComponent) sendToBackend("play_voice_matlab", { language: activeLang });
      setTimeout(() => waveEl.classList.remove("playing"), 1600);
    });
  }
}

async function saveCurrentToCamp(silent = false, extraPdfUrl = "") {
  if (!currentState) return null;
  const payload = {
    sessionId: currentState.sessionId || "",
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value,
    recommendedOphthalmologist: selectedOphthalmologist,
    pdfUrl: extraPdfUrl || ""
  };
  if (matlabComponent) {
    sendToBackend("save_camp_record", payload);
    sessionSavedToCamp = true;
    return null;
  }
  try {
    const resp = await apiFetch("/api/save_camp_record", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await _readJsonSafe(resp);
    if (resp.status === 401) {
      _handleUnauthorized(data.error);
      return null;
    }
    if (!resp.ok) {
      if (!silent) showToast(data.error || "Unable to save record", "⚠");
      return null;
    }
    sessionSavedToCamp = true;
    if (!silent) {
      handleBackendPayload(data);
    } else if (data.campSummary) {
      renderCampSummary(data.campSummary);
    }
    return data;
  } catch (err) {
    if (!silent) showToast("Error saving camp record", "⚠");
    return null;
  }
}

async function generatePdfReport() {
  if (!currentState) {
    showToast("Please screen a gradable retinal image first.", "⚠");
    return;
  }
  setActiveStep(5);
  const payload = {
    sessionId: currentState.sessionId || "",
    overlayMode: activeOverlayMode,
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value,
    recommendedOphthalmologist: selectedOphthalmologist
  };

  if (matlabComponent) {
    if (!sessionSavedToCamp) await saveCurrentToCamp(true);
    sendToBackend("generate_pdf", payload);
    return;
  }

  try {
    const resp = await apiFetch("/api/generate_pdf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await _readJsonSafe(resp);
    if (resp.status === 401) {
      _handleUnauthorized(data.error);
      return;
    }
    if (!resp.ok) {
      showToast(data.error || "PDF generation failed", "⚠");
      return;
    }

    // Ensure patient record is preserved/updated with pdfUrl in History before resetting dashboard
    await saveCurrentToCamp(true, data.pdfUrl || "");

    handleBackendPayload(data);
  } catch (err) {
    showToast("Failed to generate report", "⚠");
  }
}

function refreshCampSummary() {
  sendToBackend("get_camp_summary", {});
}

// =========================================================================
// Overlay Mode & Live Opacity Slider
// =========================================================================

function setOverlayMode(mode) {
  activeOverlayMode = mode;
  document.getElementById("btnGradcam").className = mode === "gradcam" ? "btn btn-soft btn-sm" : "btn btn-secondary btn-sm";
  document.getElementById("btnLime").className = mode === "lime" ? "btn btn-soft btn-sm" : "btn btn-secondary btn-sm";
  document.getElementById("btnLesions").className = mode === "lesions" ? "btn btn-soft btn-sm" : "btn btn-secondary btn-sm";

  if (!currentState) return;
  const heatEl = document.getElementById("overlayHeatImgEl");
  const titleEl = document.getElementById("overlayTitleEl");

  if (mode === "gradcam") {
    heatEl.src = currentState.gradcamLayerUri || "";
    titleEl.textContent = "AI Attention Heatmap";
  } else if (mode === "lime") {
    heatEl.src = currentState.limeLayerUri || "";
    titleEl.textContent = "Region Importance Map";
  } else {
    heatEl.src = currentState.lesionLayerUri || "";
    titleEl.textContent = "Possible Lesion Highlights (Yellow=EX, Red=HE, Cyan=MA)";
  }
}

function updateOverlayOpacity(val) {
  document.getElementById("opacityValText").textContent = val + "%";
  document.getElementById("overlayHeatImgEl").style.opacity = String(Number(val) / 100);
}

// =========================================================================
// Handle Responses from Backend
// =========================================================================

function handleBackendPayload(data) {
  if (!data) return;

  if (typeof data.sessionToken === "string" && data.sessionToken) {
    setAuthToken(data.sessionToken);
  }

  if (typeof data.authenticated === "boolean") {
    isAuthenticated = data.authenticated;
    currentWorker = data.worker || null;
    if (!isAuthenticated) {
      setAuthToken("");
    }
    _syncAuthChrome();
  }

  if (data.kind === "cancelled") {
    setAppState("idle", "●", "Ready • Upload Cancelled");
    setActiveStep(2);
    return;
  }

  if (typeof data.maxUploadImages === "number") {
    maxUploadImages = data.maxUploadImages;
  }
  if (data.phcPresets && Array.isArray(data.phcPresets)) {
    populatePhcSelects(data.phcPresets);
  }
  if (isAuthenticated && currentWorker) {
    _applyWorkerDefaultPhc();
  }

  if (data.kind === "screening_result") {
    currentState = data;
    sessionSavedToCamp = false;
    document.getElementById("emptyStateBox").classList.add("hidden");
    document.getElementById("actionStatusText").textContent = "";

    const isUpload = data.uploadSource === "upload";
    const metaHtml = `
      <span>Patient: <strong>${escHtml(data.patientName || "")}</strong></span>
      <span>ID: <strong>${escHtml(data.patientId || "--")}</strong></span>
      <span>Age: <strong>${escHtml(data.age || "--")} yrs</strong></span>
      <span>Diabetes: <strong>${escHtml(data.diabetesYears || "--")} yrs</strong></span>
      <span>PHC: <strong>${escHtml(data.phcLocation || "--")}</strong></span>
    `;

    if (!data.isGradable) {
      document.getElementById("analysisResultBox").classList.add("hidden");
      document.getElementById("rejectBox").classList.remove("hidden");
      document.getElementById("rejectPatientStrip").innerHTML = metaHtml;
      const rBadge = document.getElementById("rejectSourceBadge");
      rBadge.classList.toggle("hidden", !isUpload);
      if (isUpload && data.filename) rBadge.textContent = `✓ Uploaded: ${data.filename}`;

      setAppState("amber", "⚠", "Rejected • Recapture Needed");
      setActiveStep(3);

      document.getElementById("rejectReasonsText").textContent = (data.qualityReasons || []).join(" ");
      document.getElementById("rejectAdviceText").textContent = data.recaptureAdvice || "";
      document.getElementById("rejectPreviewImg").src = data.originalUri || "";
      if (data.ophthalmologists) renderOphthalmologists(data.ophthalmologists, "rejectOphList", "rejectOphOrigin");
      return;
    }

    document.getElementById("rejectBox").classList.add("hidden");
    document.getElementById("analysisResultBox").classList.remove("hidden");
    document.getElementById("patientMetaStrip").innerHTML = metaHtml;

    const uBadge = document.getElementById("resultUploadBadge");
    uBadge.classList.toggle("hidden", !isUpload);
    if (isUpload) {
      uBadge.textContent = data.filename ? `✓ Uploaded (${data.filename})` : "✓ Image Uploaded";
    }

    const colorMap = {
      green: { icon: "✓", text: "Not Referable" },
      amber: { icon: "⚠", text: "Needs Ophthalmologist Review" },
      red:   { icon: "", text: "Referable DR" }
    };
    const st = colorMap[data.colorState] || colorMap.amber;
    setAppState(data.colorState, st.icon || "●", isUpload ? `${st.text} • Uploaded` : st.text);
    setActiveStep(4);

    document.getElementById("triageHeading").textContent = st.icon ? `${st.icon} ${data.triageLabel}` : data.triageLabel;
    document.getElementById("triageSubline").textContent =
      `Predicted DR Grade: Grade ${data.gradeIndex} (${data.gradeName})`;
    document.getElementById("confBigText").textContent = `${((data.confidence || 0) * 100).toFixed(1)}%`;
    document.getElementById("modelOriginTag").textContent = data.lowConfidence ? "Low Confidence" : "Screening Complete";
    document.getElementById("qualityBadgeTag").textContent = `Quality ${data.qualityStatus || "PASS"}`;

    const flags = data.reviewReasons || [];
    document.getElementById("reviewFlagsText").textContent =
      flags.length > 0 ? "Review Trigger(s): " + flags.join(" | ") : "No safety review flags triggered.";

    document.getElementById("origImgEl").src = data.originalUri || "";
    document.getElementById("overlayBaseImgEl").src = data.originalUri || "";
    setOverlayMode(activeOverlayMode);

    renderQualityLesionPills(data.qualityMetrics || {}, data.lesionCounts || {});
    renderFiveStageConfidence(data.probabilities || [0,0,0,0,0], data.gradeIndex, Boolean(data.lowConfidence));

    const lang = document.getElementById("langSelect").value;
    if (data.adviceByLang) {
      document.getElementById("localizedAdviceText").textContent =
        data.adviceByLang[lang] || data.adviceByLang.en;
    }

    if (data.ophthalmologists) {
      document.getElementById("inlineUrgencyText").textContent = data.ophthalmologists.urgencyLabel || "";
      document.getElementById("inlineGuidanceText").textContent = data.ophthalmologists.clinicalGuidance || "";
      renderOphthalmologists(data.ophthalmologists, "screeningOphGrid", "ophOriginTag");
    }
  }

  if (data.kind === "ophthalmologist_recommendations" && data.ophthalmologists) {
    lastSpecialistsData = data.ophthalmologists;
    renderOphthalmologists(data.ophthalmologists, "specialistsGrid", "tabOphOriginBadge");
    if (currentState) {
      currentState.ophthalmologists = data.ophthalmologists;
      document.getElementById("inlineUrgencyText").textContent = data.ophthalmologists.urgencyLabel || "";
      document.getElementById("inlineGuidanceText").textContent = data.ophthalmologists.clinicalGuidance || "";
      renderOphthalmologists(data.ophthalmologists, "screeningOphGrid", "ophOriginTag");
    }
  }

  if (data.kind === "ophthalmologist_selected") {
    showToast(`Selected eye specialist: ${data.recommendedOphthalmologist}`, "🏥");
  }

  if (data.kind === "voice_clip") {
    if (currentState) currentState.voiceDataUri = data.voiceDataUri;
    if (data.adviceText) {
      document.getElementById("localizedAdviceText").textContent = data.adviceText;
    }
  }

  if (data.kind === "camp_saved") {
    sessionSavedToCamp = true;
    document.getElementById("actionStatusText").textContent = "✓ Saved patient record to screening history.";
    showToast("Saved patient screening record to history", "✓");
    if (data.campSummary) renderCampSummary(data.campSummary);
  }

  if (data.kind === "pdf_generated") {
    let summaryHtml = "";
    if (currentState) {
      summaryHtml = `
        <span>Patient: <strong>${escHtml(currentState.patientName || "")}</strong></span>
        <span>ID: <strong>${escHtml(currentState.patientId || "--")}</strong></span>
        <span>Age / Diabetes: <strong>${escHtml(currentState.age)} / ${escHtml(currentState.diabetesYears)} yrs</strong></span>
        <span>Grade: <strong>${escHtml(currentState.gradeName || "")} (${((currentState.confidence || 0) * 100).toFixed(1)}%)</strong></span>
        <span>Triage: <strong>${escHtml(currentState.triageLabel || "")}</strong></span>
      `;
    }
    const pdfUrl = data.pdfUrl || "";
    // Requirement 5: Automatically reset the active dashboard for the next patient
    // once report generation completes (preserving saved history & PDF files).
    resetScreeningDashboard(true, true);
    if (pdfUrl) {
      openProtectedPdf(pdfUrl, summaryHtml);
    }
    showToast("Report generated & saved! Dashboard reset for next patient.", "✓");
  }

  if (data.campSummary) {
    renderCampSummary(data.campSummary);
  }
}

function populatePhcSelects(presets) {
  if (phcPresets.length > 0) return;
  phcPresets = presets;
  ["phcSelect", "specPhcSelect"].forEach((id) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    sel.innerHTML = presets.map((p) =>
      `<option value="${escHtml(p.id)}">${escHtml(p.name)} — ${escHtml(p.district)}, ${escHtml(p.state)}</option>`
    ).join("");
  });
}

function renderQualityLesionPills(qm, lc) {
  const box = document.getElementById("qualityLesionPills");
  const pills = [];
  if (typeof qm.fovAreaRatio === "number") pills.push(`Retinal Coverage ${(qm.fovAreaRatio * 100).toFixed(0)}%`);
  if (typeof qm.meanLum === "number") pills.push(`Brightness ${qm.meanLum.toFixed(2)}`);
  if (typeof lc.exudateClusters === "number") pills.push(`Exudates: ${lc.exudateClusters}`);
  if (typeof lc.haemorrhageClusters === "number") pills.push(`Haemorrhages: ${lc.haemorrhageClusters}`);
  if (typeof lc.maCandidates === "number") pills.push(`Microaneurysms: ${lc.maCandidates}`);
  box.innerHTML = pills.map((p) => `<span class="metric-pill">${escHtml(p)}</span>`).join("");
}

function renderOphthalmologists(ophData, containerId, originTagId) {
  const container = document.getElementById(containerId);
  const tagEl = document.getElementById(originTagId);
  if (tagEl) tagEl.textContent = `Near ${ophData.originLabel || "PHC"}`;
  if (!container) return;

  const list = ophData.recommendations || [];
  if (list.length === 0) {
    container.innerHTML = '<div style="color:var(--text-muted); font-size:0.84rem;">No eye centres matched. Try another town or PIN.</div>';
    return;
  }

  if (!selectedOphthalmologist && list[0]) {
    selectedOphthalmologist = `${list[0].doctorName} — ${list[0].hospitalName} (${list[0].distanceKm} km)`;
  }
  const selBanner = document.getElementById("selectedOphBanner");
  if (selBanner && selectedOphthalmologist) {
    selBanner.textContent = `Selected Eye Specialist for Report: ${selectedOphthalmologist}`;
  }

  container.innerHTML = list.map((o) => {
    const labelStr = `${o.doctorName} — ${o.hospitalName} (${o.distanceKm} km)`;
    const isSel = selectedOphthalmologist === labelStr;
    return `
      <div class="oph-card ${isSel ? "selected" : ""}">
        <div>
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px; margin-bottom:5px;">
            <strong class="oph-doc-name">${escHtml(o.doctorName)}</strong>
            <span class="oph-dist-badge">${escHtml(o.distanceKm)} km</span>
          </div>
          <div class="oph-hosp-name">${escHtml(o.hospitalName)}</div>
          <div class="oph-meta">
            <div><strong>Specialty:</strong> ${escHtml(o.specialty)}</div>
            <div><strong>Type / Cost:</strong> ${escHtml(o.facilityType)} • ${escHtml(o.costTier)}</div>
            <div><strong>OPD:</strong> ${escHtml(o.opdHours)} | <strong>Ph:</strong> ${escHtml(o.phone)}</div>
            <div class="oph-source-note">${escHtml(o.source)}${o.hasLaserAndOct ? " • Laser & OCT Available" : ""}</div>
          </div>
        </div>
        <div class="oph-actions">
          <button class="btn ${isSel ? "btn-soft" : "btn-primary"} btn-sm" onclick='chooseOphthalmologist(${JSON.stringify(labelStr)})'>
            ${isSel ? "✓ Selected" : "Select Centre"}
          </button>
          <a class="btn btn-secondary btn-sm" href="${escHtml(o.mapsUrl)}" target="_blank" rel="noopener">Directions ↗</a>
        </div>
      </div>
    `;
  }).join("");
}

function chooseOphthalmologist(labelStr) {
  selectedOphthalmologist = labelStr;
  sendToBackend("select_ophthalmologist", { recommendedOphthalmologist: labelStr });
  if (currentState && currentState.ophthalmologists) {
    renderOphthalmologists(currentState.ophthalmologists, "screeningOphGrid", "ophOriginTag");
  }
  if (!document.getElementById("specialistsView").classList.contains("hidden")) {
    const specData = lastSpecialistsData || (currentState && currentState.ophthalmologists);
    if (specData) {
      renderOphthalmologists(specData, "specialistsGrid", "tabOphOriginBadge");
    }
  }
}

function renderFiveStageConfidence(probs, activeGrade, lowConfidence) {
  const stageNames = [
    "1. No DR",
    "2. Mild DR",
    "3. Moderate DR",
    "4. Severe DR",
    "5. Proliferative DR"
  ];
  const fullLabels = [
    "Grade 0 — No DR",
    "Grade 1 — Mild DR",
    "Grade 2 — Moderate DR",
    "Grade 3 — Severe DR",
    "Grade 4 — Proliferative DR"
  ];
  const idx = Math.max(0, Math.min(4, Number(activeGrade || 0)));
  const predPct = (Number(probs[idx] || 0)) * 100;

  const lowConfHtml = (lowConfidence || predPct < 65)
    ? `<div class="low-conf-alert">Low prediction confidence (${predPct.toFixed(1)}%) — further clinical evaluation by an ophthalmologist is required.</div>`
    : "";

  const rowsHtml = stageNames.map((nm, i) => {
    const p = (Number(probs[i] || 0)) * 100;
    const isAct = i === idx;
    return `
      <div class="stage-row ${isAct ? "is-active" : ""}">
        <span>${escHtml(nm)}</span>
        <div class="bar-track" style="height:9px;">
          <div class="bar-fill" style="width:${Math.max(1, p).toFixed(1)}%; ${isAct ? "background:var(--state-accent);" : "opacity:0.45;"}"></div>
        </div>
        <span style="text-align:right;">${p.toFixed(1)}%</span>
      </div>
    `;
  }).join("");

  const box = document.getElementById("confBarsContainer");
  box.innerHTML = `
    <div class="single-grade-card">
      <div class="single-grade-top">
        <div class="single-grade-name">${escHtml(fullLabels[idx])}</div>
        <div class="single-grade-pct">${predPct.toFixed(1)}%</div>
      </div>
      <div class="bar-track" style="height:12px;">
        <div class="bar-fill" style="width:${Math.max(2, predPct).toFixed(1)}%; background:var(--state-accent);"></div>
      </div>
      ${lowConfHtml}
      <div class="stage-list" aria-label="Confidence across all five DR stages">
        ${rowsHtml}
      </div>
    </div>
  `;
}

// =========================================================================
// Camp Summary / History Rendering
// =========================================================================

function renderCampSummary(summary) {
  document.getElementById("kpiTotal").textContent     = summary.totalScreened || 0;
  document.getElementById("kpiReferable").textContent = summary.referableCount || 0;
  document.getElementById("kpiReview").textContent    = summary.needsReviewCount || 0;
  document.getElementById("kpiNotRef").textContent    = summary.notReferableCount || 0;

  const dist = summary.gradeDistribution || [0,0,0,0,0];
  const maxVal = Math.max(1, ...dist);
  const labels = ["0: No DR", "1: Mild DR", "2: Moderate DR", "3: Severe DR", "4: Proliferative DR"];
  const barBox = document.getElementById("campGradeBars");
  barBox.innerHTML = "";
  dist.forEach((cnt, idx) => {
    const pct = Math.round((cnt / maxVal) * 100);
    const row = document.createElement("div");
    row.className = "conf-row";
    row.innerHTML = `
      <span>${labels[idx]}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${pct}%;"></div></div>
      <span>${cnt}</span>
    `;
    barBox.appendChild(row);
  });

  const tbody = document.getElementById("campTableBody");
  const recs = summary.recentRecords || [];
  if (!Array.isArray(recs) || recs.length === 0) {
    tbody.innerHTML = '<tr><td colspan="12" style="color:var(--text-muted);">No records saved yet.</td></tr>';
    return;
  }
  tbody.innerHTML = recs.map((r) => {
    const pdfCell = r.pdfUrl
      ? `<button type="button" class="btn btn-secondary btn-sm" onclick='openProtectedPdf(${JSON.stringify(r.pdfUrl)})'>PDF ↗</button>`
      : `<span style="color:var(--text-muted);">--</span>`;
    return `
      <tr>
        <td><strong class="table-patient-name">${escHtml(r.patientName || "Not Provided")}</strong></td>
        <td>${escHtml(r.patientId)}</td>
        <td>${escHtml(r.age ?? "--")}</td>
        <td>${escHtml(r.diabetesYears ?? "--")}</td>
        <td>${escHtml(r.phcLocation || "--")}</td>
        <td>${escHtml(r.qualityStatus)}</td>
        <td>${escHtml(r.gradeName)}</td>
        <td>${((r.confidence || 0) * 100).toFixed(1)}%</td>
        <td>${escHtml(r.triageTier)}</td>
        <td>${escHtml(r.recommendedOphthalmologist || "--")}</td>
        <td>${escHtml(r.clinicianStatus)}</td>
        <td>${pdfCell}</td>
      </tr>
    `;
  }).join("");
}
