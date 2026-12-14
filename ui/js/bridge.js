/* =========================================================================
   Dual-Mode Bridge: Works in BOTH MATLAB uihtml AND Local Browser Web App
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

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setup(htmlComponent) {
  matlabComponent = htmlComponent;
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
    const resp = await fetch("/api/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    const data = await resp.json();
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
  if (!matlabComponent) {
    setTimeout(() => {
      if (!matlabComponent) sendToBackend("init", {});
    }, 100);
  }
});

// =========================================================================
// Navigation, Toast & State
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
  ["screeningView", "specialistsView", "campView"].forEach((id) => {
    document.getElementById(id).classList.add("hidden");
  });
  _setActiveNavTab("tabHomeBtn");
  setAppState("idle", "●", "Ready");
}

function enterScreening() {
  switchMainTab("screening");
}

function switchMainTab(tab) {
  document.body.classList.remove("on-welcome");
  document.getElementById("welcomeView").classList.add("hidden");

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

  if (tab === "camp") refreshCampSummary();
  if (tab === "specialists") searchSpecialistsTab(false);
}

function setAppState(stateName, iconChar, textLabel) {
  document.body.setAttribute("data-state", stateName);
  const iconEl = document.getElementById("stateIcon");
  const textEl = document.getElementById("stateText");
  if (iconEl) iconEl.textContent = iconChar;
  if (textEl) textEl.textContent = textLabel;
  document.getElementById("scanSweepEl").classList.toggle("hidden", stateName !== "analyzing");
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
// Mandatory Patient Name & Manual Age Validation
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

function onPatientFieldInput() {
  _clearFieldError("nameValidationMsg", "patientNameInput");
  _clearFieldError("ageValidationMsg", "ageInput");
  _clearFieldError("ageValidationMsg", "dmInput");
  if (registrationVerified) {
    const nameVal = (document.getElementById("patientNameInput").value || "").trim();
    const ageRaw = (document.getElementById("ageInput").value || "").trim();
    const ageOk = /^\d+$/.test(ageRaw) && Number(ageRaw) >= 1 && Number(ageRaw) <= 120;
    if (!nameVal || !ageOk) {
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

  const nameVal = (document.getElementById("patientNameInput").value || "").trim();
  if (!nameVal) {
    if (showFeedback) {
      _setFieldError("nameValidationMsg", "patientNameInput", "Please enter the patient's name to continue.");
      document.getElementById("patientNameInput").focus();
      showToast("Please enter the patient's name to continue.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  const ageRaw = (document.getElementById("ageInput").value || "").trim();
  if (!ageRaw) {
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", "Please enter the patient's age manually (1–120 years).");
      document.getElementById("ageInput").focus();
      showToast("Please enter a valid patient age.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  if (!/^-?\d+(\.\d+)?$/.test(ageRaw)) {
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", "Invalid age. Please enter a valid numerical age (1–120).");
      document.getElementById("ageInput").focus();
    }
    setRegistrationLock(false);
    return false;
  }

  const ageNum = Number(ageRaw);
  if (ageNum < 0) {
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", "Age cannot be negative. Please enter a valid numerical age (1–120).");
      document.getElementById("ageInput").focus();
      showToast("Age cannot be negative.", "⚠");
    }
    setRegistrationLock(false);
    return false;
  }

  if (!Number.isInteger(ageNum) || ageNum < 1 || ageNum > 120) {
    if (showFeedback) {
      _setFieldError("ageValidationMsg", "ageInput", "Please enter a valid whole-number age between 1 and 120 years.");
      document.getElementById("ageInput").focus();
    }
    setRegistrationLock(false);
    return false;
  }

  const dmRaw = (document.getElementById("dmInput").value || "").trim();
  if (dmRaw) {
    if (!/^-?\d+(\.\d+)?$/.test(dmRaw) || Number(dmRaw) < 0 || Number(dmRaw) > 90) {
      if (showFeedback) {
        _setFieldError("ageValidationMsg", "dmInput", "Diabetes duration must be a non-negative number (0–90 years).");
        document.getElementById("dmInput").focus();
      }
      setRegistrationLock(false);
      return false;
    }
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
  const custom = (document.getElementById("phcCustomInput").value || "").trim();
  if (custom) return custom;
  const sel = document.getElementById("phcSelect");
  return sel && sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : "Yelahanka PHC";
}

function getPatientMeta() {
  const customPhc = (document.getElementById("phcCustomInput").value || "").trim();
  const selPhc = document.getElementById("phcSelect").value || "phc_yelahanka";
  const dmRaw = (document.getElementById("dmInput").value || "").trim();
  const meta = {
    patientName: (document.getElementById("patientNameInput").value || "").trim(),
    patientId: (document.getElementById("patientIdInput").value || "").trim() || "PHC-2026-001",
    age: Number((document.getElementById("ageInput").value || "").trim()),
    diabetesYears: dmRaw ? Math.max(0, Number(dmRaw)) : 0,
    phcId: customPhc ? "" : selPhc,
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

function onPhcSelectionChange() {
  userGpsCoords = null;
  document.getElementById("gpsStatusText").textContent = "";
  const specSel = document.getElementById("specPhcSelect");
  if (specSel) specSel.value = document.getElementById("phcSelect").value;
  if (currentState) refreshNearbyOphthalmologists(false);
}

function syncPhcFromSpecialistsTab() {
  userGpsCoords = null;
  const val = document.getElementById("specPhcSelect").value;
  document.getElementById("phcSelect").value = val;
  searchSpecialistsTab(false);
}

function useBrowserGps() {
  if (!("geolocation" in navigator)) {
    showToast("GPS not available in this browser — using selected PHC", "⚠");
    return;
  }
  document.getElementById("gpsStatusText").textContent = "Locating GPS coordinates...";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      userGpsCoords = { lat: pos.coords.latitude, lon: pos.coords.longitude };
      document.getElementById("gpsStatusText").textContent =
        `GPS Active (${userGpsCoords.lat.toFixed(3)}, ${userGpsCoords.lon.toFixed(3)})`;
      showToast("GPS location updated for nearby specialist search", "📍");
      refreshNearbyOphthalmologists(false);
      if (!document.getElementById("specialistsView").classList.contains("hidden")) {
        searchSpecialistsTab(false);
      }
    },
    () => {
      document.getElementById("gpsStatusText").textContent = "GPS permission denied — using selected PHC.";
      showToast("Using selected Hospital / PHC location instead of GPS", "🏥");
    },
    { timeout: 6000 }
  );
}

function refreshNearbyOphthalmologists(scrollToSection = false, allowLive = false) {
  const custom = (document.getElementById("phcCustomInput").value || "").trim();
  const payload = {
    phcId: custom ? "" : document.getElementById("phcSelect").value,
    phcLocation: getSelectedPhcText(),
    triageTier: (currentState && currentState.triageTier) ? currentState.triageTier : "NEEDS_REVIEW",
    allowLiveSearch: Boolean(allowLive || custom)
  };
  if (userGpsCoords) {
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
  const payload = {
    phcId: custom ? "" : sel.value,
    phcLocation: custom || selText,
    triageTier: document.getElementById("specTriageSelect").value || "REFERABLE",
    allowLiveSearch: Boolean(allowLive)
  };
  if (userGpsCoords && !custom) {
    payload.lat = userGpsCoords.lat;
    payload.lon = userGpsCoords.lon;
  }
  sendToBackend("recommend_ophthalmologists", payload);
}

// =========================================================================
// Fundus Upload (Single + Multi-Image up to 5, Gated by Registration)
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

    const resp = await fetch("/api/upload_and_screen", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(meta)
    });
    const resData = await resp.json();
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
  bar.innerHTML = `<strong style="font-size:0.79rem; color:var(--text-main);">Batch (${batchResults.length}/${maxUploadImages}):</strong> ${pills}`;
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
// Voice, Camp Save & PDF Actions
// =========================================================================

function changeLanguage(langCode) {
  activeLang = langCode;
  if (currentState && currentState.adviceByLang) {
    document.getElementById("localizedAdviceText").textContent =
      currentState.adviceByLang[langCode] || currentState.adviceByLang.en;
  }
  sendToBackend("fetch_voice_clip", { language: langCode });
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

function saveCurrentToCamp() {
  sendToBackend("save_camp_record", {
    sessionId: currentState ? (currentState.sessionId || "") : "",
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value,
    recommendedOphthalmologist: selectedOphthalmologist
  });
}

function generatePdfReport() {
  setActiveStep(5);
  sendToBackend("generate_pdf", {
    sessionId: currentState ? (currentState.sessionId || "") : "",
    overlayMode: activeOverlayMode,
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value,
    recommendedOphthalmologist: selectedOphthalmologist
  });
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

  if (data.kind === "screening_result") {
    currentState = data;
    document.getElementById("emptyStateBox").classList.add("hidden");
    document.getElementById("actionStatusText").textContent = "";

    const isUpload = data.uploadSource === "upload";
    const metaHtml = `
      <span>Patient: <strong>${escHtml(data.patientName || "")}</strong></span>
      <span>ID: <strong>${escHtml(data.patientId || "--")}</strong></span>
      <span>Age: <strong>${escHtml(data.age || "--")} yrs</strong></span>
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
    showToast(`Selected referral: ${data.recommendedOphthalmologist}`, "🏥");
  }

  if (data.kind === "voice_clip") {
    if (currentState) currentState.voiceDataUri = data.voiceDataUri;
    if (data.adviceText) {
      document.getElementById("localizedAdviceText").textContent = data.adviceText;
    }
  }

  if (data.kind === "camp_saved") {
    document.getElementById("actionStatusText").textContent = "✓ Saved patient & referral record to camp log.";
    showToast("Saved screening record to camp log", "✓");
    if (data.campSummary) renderCampSummary(data.campSummary);
  }

  if (data.kind === "pdf_generated") {
    setActiveStep(5);
    const statusEl = document.getElementById("actionStatusText");
    if (data.pdfUrl) {
      statusEl.innerHTML = `✓ 1-Page PDF Ready: <a href="${data.pdfUrl}" target="_blank" download style="color:var(--blue); text-decoration:underline;">Open / Download PDF Report</a>`;
      window.open(data.pdfUrl, "_blank");
    } else {
      statusEl.textContent = `✓ 1-Page PDF saved: ${data.pdfPath}`;
    }
  }

  if (data.kind === "camp_summary" && data.campSummary) {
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
    selBanner.textContent = `Selected for Referral & PDF: ${selectedOphthalmologist}`;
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
            ${isSel ? "✓ Selected" : "Select for Referral"}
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
// Camp Summary Rendering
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
    tbody.innerHTML = '<tr><td colspan="10" style="color:var(--text-muted);">No records saved yet.</td></tr>';
    return;
  }
  tbody.innerHTML = recs.map((r) => `
    <tr>
      <td><strong class="table-patient-name">${escHtml(r.patientName || "Not Provided")}</strong></td>
      <td>${escHtml(r.patientId)}</td>
      <td>${escHtml(r.age || "--")}</td>
      <td>${escHtml(r.phcLocation || "--")}</td>
      <td>${escHtml(r.qualityStatus)}</td>
      <td>${escHtml(r.gradeName)}</td>
      <td>${((r.confidence || 0) * 100).toFixed(1)}%</td>
      <td>${escHtml(r.triageTier)}</td>
      <td>${escHtml(r.recommendedOphthalmologist || "--")}</td>
      <td>${escHtml(r.clinicianStatus)}</td>
    </tr>
  `).join("");
}
