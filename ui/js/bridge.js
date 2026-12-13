/* =========================================================================
   Dual-Mode Bridge: Works in BOTH MATLAB uihtml AND Local Browser Web App
   Includes Patient Name, Upload Confirmation, Nearby Ophthalmologists,
   and APTOS/IDRiD Model Benchmark Display.
   ========================================================================= */

let matlabComponent = null;
let currentState = null;
let activeOverlayMode = "gradcam";
let activeLang = "en";
let phcPresets = [];
let userGpsCoords = null; // { lat, lon }
let selectedOphthalmologist = "";
let lastSpecialistsData = null;
let toastTimer = null;

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Called automatically by MATLAB uihtml when mounted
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
    return;
  }

  try {
    const resp = await fetch("/api/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const data = await resp.json();
    handleBackendPayload(data);
  } catch (err) {
    console.error("Backend error:", err);
    setAppState("amber", "⚠", "Backend Error — Check Server");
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
// UI Navigation, Toast & State
// =========================================================================

function showToast(msg, icon = "✓") {
  const banner = document.getElementById("toastBanner");
  document.getElementById("toastIcon").textContent = icon;
  document.getElementById("toastText").textContent = msg;
  banner.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => banner.classList.add("hidden"), 4000);
}

function goHome() {
  document.body.classList.add("on-welcome");
  document.getElementById("welcomeView").classList.remove("hidden");
  document.getElementById("screeningView").classList.add("hidden");
  document.getElementById("specialistsView").classList.add("hidden");
  document.getElementById("campView").classList.add("hidden");
  const homeBtn = document.getElementById("tabHomeBtn");
  if (homeBtn) homeBtn.classList.add("active");
  document.getElementById("tabScreenBtn").classList.remove("active");
  document.getElementById("tabSpecialistsBtn").classList.remove("active");
  document.getElementById("tabCampBtn").classList.remove("active");
  setAppState("idle", "●", "Ready");
}

function enterScreening() {
  document.body.classList.remove("on-welcome");
  document.getElementById("welcomeView").classList.add("hidden");
  document.getElementById("specialistsView").classList.add("hidden");
  document.getElementById("campView").classList.add("hidden");
  document.getElementById("screeningView").classList.remove("hidden");
  const homeBtn = document.getElementById("tabHomeBtn");
  if (homeBtn) homeBtn.classList.remove("active");
  document.getElementById("tabScreenBtn").classList.add("active");
  document.getElementById("tabSpecialistsBtn").classList.remove("active");
  document.getElementById("tabCampBtn").classList.remove("active");
  setAppState("idle", "●", "Ready • Upload or Select Demo");
}

function switchMainTab(tab) {
  document.body.classList.remove("on-welcome");
  document.getElementById("welcomeView").classList.add("hidden");

  const isScreen = tab === "screening";
  const isSpec = tab === "specialists";
  const isCamp = tab === "camp";

  const homeBtn = document.getElementById("tabHomeBtn");
  if (homeBtn) homeBtn.classList.remove("active");
  document.getElementById("tabScreenBtn").classList.toggle("active", isScreen);
  document.getElementById("tabSpecialistsBtn").classList.toggle("active", isSpec);
  document.getElementById("tabCampBtn").classList.toggle("active", isCamp);

  document.getElementById("screeningView").classList.toggle("hidden", !isScreen);
  document.getElementById("specialistsView").classList.toggle("hidden", !isSpec);
  document.getElementById("campView").classList.toggle("hidden", !isCamp);

  if (isCamp) refreshCampSummary();
  if (isSpec) searchSpecialistsTab(false);
}

function toggleReduceMotion(isReduced) {
  document.body.classList.toggle("reduce-motion", Boolean(isReduced));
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
  const meta = {
    patientName: (document.getElementById("patientNameInput").value || "").trim() || "Walk-in Patient",
    patientId: (document.getElementById("patientIdInput").value || "").trim() || "PHC-2026-001",
    age: Number(document.getElementById("ageInput").value || 0),
    diabetesYears: Number(document.getElementById("dmInput").value || 0),
    phcId: customPhc ? "" : selPhc,
    phcLocation: getSelectedPhcText(),
    backbone: document.getElementById("backboneSelect").value,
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
// Fundus Upload (Click + Drag & Drop + Explicit "Uploaded" Status)
// =========================================================================

function triggerUpload() {
  if (matlabComponent) {
    setAppState("analyzing", "◌", "Analyzing • Running Quality & AI...");
    setActiveStep(2);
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
  const file = evt.dataTransfer && evt.dataTransfer.files && evt.dataTransfer.files[0];
  if (file) processUploadedFile(file);
}

function handleBrowserFileUpload(evt) {
  const file = evt.target.files && evt.target.files[0];
  if (!file) return;
  processUploadedFile(file);
  evt.target.value = "";
}

function processUploadedFile(file) {
  const sizeKb = Math.max(1, Math.round(file.size / 1024));
  const dropzone = document.getElementById("uploadDropzone");
  dropzone.classList.add("is-uploaded");
  document.getElementById("uploadZoneTitle").textContent = "✓ Fundus Image Uploaded";
  document.getElementById("uploadZoneSub").textContent = `${file.name} (${sizeKb} KB) — Click to replace`;
  document.getElementById("step1Label").textContent = "Uploaded ✓";

  showToast(`Uploaded: ${file.name} (${sizeKb} KB)`, "✓");
  setAppState("analyzing", "✓", `Uploaded (${file.name}) • Analyzing...`);
  setActiveStep(2);

  const reader = new FileReader();
  reader.onload = () => {
    document.getElementById("uploadThumbImg").src = reader.result;
    document.getElementById("uploadedFileMeta").textContent = `${file.name} (${sizeKb} KB)`;
    document.getElementById("uploadConfirmBox").classList.remove("hidden");

    const meta = getPatientMeta();
    meta.imageDataUri = reader.result;
    meta.filename = file.name;
    meta.uploadSource = "upload";
    sendToBackend("upload_and_screen", meta);
  };
  reader.readAsDataURL(file);
}

function runDemoCase(caseKey) {
  document.getElementById("uploadDropzone").classList.remove("is-uploaded");
  document.getElementById("uploadZoneTitle").textContent = "Upload Retinal Fundus Image";
  document.getElementById("uploadZoneSub").textContent = "Click or drag & drop PNG, JPG, BMP, TIFF";
  document.getElementById("uploadConfirmBox").classList.add("hidden");
  document.getElementById("step1Label").textContent = "Demo Loaded";

  setAppState("analyzing", "◌", "Analyzing • Processing Demo Case...");
  setActiveStep(2);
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
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value,
    recommendedOphthalmologist: selectedOphthalmologist
  });
}

function generatePdfReport() {
  setActiveStep(5);
  sendToBackend("generate_pdf", {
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
    titleEl.textContent = currentState.gradcamLabel || "Grad-CAM Attention Overlay";
  } else if (mode === "lime") {
    heatEl.src = currentState.limeLayerUri || "";
    titleEl.textContent = currentState.limeLabel || "LIME Regional Contribution";
  } else {
    heatEl.src = currentState.lesionLayerUri || "";
    titleEl.textContent = "Candidate Lesions (Yellow=EX, Red=HE, Cyan=MA)";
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
  if (data.kind === "cancelled") {
    setAppState("idle", "●", "Ready • Upload Cancelled");
    setActiveStep(1);
    return;
  }

  if (data.phcPresets && Array.isArray(data.phcPresets)) {
    populatePhcSelects(data.phcPresets);
  }
  if (data.modelMetrics) {
    renderModelBenchmarks(data.modelMetrics);
  }

  if (data.kind === "screening_result") {
    currentState = data;
    document.getElementById("emptyStateBox").classList.add("hidden");
    document.getElementById("actionStatusText").textContent = "";

    const isUpload = data.uploadSource === "upload";
    const metaHtml = `
      <span>Patient: <strong>${escHtml(data.patientName || "Walk-in Patient")}</strong></span>
      <span>ID: <strong>${escHtml(data.patientId || "--")}</strong></span>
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
      setActiveStep(2);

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
      `Predicted Grade: ${data.gradeIndex} (${data.gradeName})  •  Model: ${data.modelName}`;
    document.getElementById("confBigText").textContent = `${Math.round((data.confidence || 0) * 100)}%`;
    document.getElementById("modelOriginTag").textContent = data.isTrainedModel ? "Trained APTOS CNN" : "Demo Mode";
    document.getElementById("qualityBadgeTag").textContent = `Quality ${data.qualityStatus || "PASS"}`;

    const flags = data.reviewReasons || [];
    document.getElementById("reviewFlagsText").textContent =
      flags.length > 0 ? "Review Trigger(s): " + flags.join(" | ") : "No safety review flags triggered.";

    document.getElementById("origImgEl").src = data.originalUri || "";
    document.getElementById("overlayBaseImgEl").src = data.originalUri || "";
    setOverlayMode(activeOverlayMode);

    renderQualityLesionPills(data.qualityMetrics || {}, data.lesionCounts || {});
    renderConfidenceBars(data.probabilities || [0,0,0,0,0], data.gradeIndex);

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
  const ids = ["phcSelect", "specPhcSelect"];
  ids.forEach((id) => {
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
  if (typeof qm.fovAreaRatio === "number") pills.push(`FOV ${(qm.fovAreaRatio * 100).toFixed(0)}%`);
  if (typeof qm.meanLum === "number") pills.push(`Brightness ${qm.meanLum.toFixed(2)}`);
  if (typeof qm.lapVar === "number") pills.push(`Focus ${qm.lapVar.toExponential(1)}`);
  if (typeof lc.exudateClusters === "number") pills.push(`EX: ${lc.exudateClusters}`);
  if (typeof lc.haemorrhageClusters === "number") pills.push(`HE: ${lc.haemorrhageClusters}`);
  if (typeof lc.maCandidates === "number") pills.push(`MA: ${lc.maCandidates}`);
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

  // Default selected ophthalmologist to closest match if none picked yet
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

function renderConfidenceBars(probs, activeGrade) {
  const labels = [
    "Grade 0 — No DR",
    "Grade 1 — Mild DR",
    "Grade 2 — Moderate DR",
    "Grade 3 — Severe DR",
    "Grade 4 — Proliferative DR"
  ];
  const descriptions = [
    "No apparent diabetic retinopathy detected. Routine annual screening advised.",
    "Early mild microaneurysm signs. Monitor glycemic control and review if flagged.",
    "Moderate non-proliferative DR (Referable). Ophthalmologist evaluation within 2 weeks.",
    "Severe non-proliferative DR (Referable). Priority retina specialist referral required.",
    "Proliferative DR (Referable). Urgent vitreo-retinal specialist consultation required."
  ];
  const idx = Math.max(0, Math.min(4, Number(activeGrade || 0)));
  const pct = Math.round((Number(probs[idx] || 0)) * 1000) / 10;

  const box = document.getElementById("confBarsContainer");
  box.innerHTML = `
    <div class="single-grade-card">
      <div class="single-grade-top">
        <div class="single-grade-name">${escHtml(labels[idx])}</div>
        <div class="single-grade-pct">${pct.toFixed(1)}%</div>
      </div>
      <div class="bar-track" style="height:14px;">
        <div class="bar-fill" style="width:0%; background:var(--state-accent);"></div>
      </div>
      <div class="single-grade-desc">${escHtml(descriptions[idx])}</div>
    </div>
  `;
  requestAnimationFrame(() => {
    const fill = box.querySelector(".bar-fill");
    if (fill) fill.style.width = `${Math.max(4, pct)}%`;
  });
}

function renderModelBenchmarks(metrics) {
  const tag = document.getElementById("benchStatusTag");
  const body = document.getElementById("modelBenchmarksBody");
  const modelTag = document.getElementById("modelStatusTag");
  if (!tag || !body) return;

  const models = metrics.models || {};
  const keys = Object.keys(models);
  if (keys.length === 0) {
    tag.textContent = "Awaiting Training";
    if (modelTag) modelTag.textContent = "Demo Fallback";
    body.innerHTML = "Run <code>train_dr_model.py</code> to train ResNet-18 &amp; EfficientNet-B0 on APTOS 2019 &amp; evaluate on IDRiD.";
    return;
  }

  tag.textContent = "APTOS + IDRiD Verified";
  if (modelTag) modelTag.textContent = "APTOS Trained ✓";

  const ds = metrics.datasets || {};
  const apt = ds.aptos2019 || {};
  const idr = ds.idrid || {};
  let html = `<div style="margin-bottom:8px;">
    <strong>APTOS 2019:</strong> ${apt.total || 0} images (Train ${apt.train || 0} / Val ${apt.val || 0} / Test ${apt.test || 0})<br/>
    <strong>IDRiD External:</strong> ${idr.total || 0} images (completely held out)
  </div>`;

  keys.forEach((k) => {
    const m = models[k];
    const t = m.aptosTest || {};
    const id = m.idridExternal || {};
    html += `
      <div class="bench-item">
        <strong class="bench-item-title">${escHtml(k)}</strong> (${m.epochs} epochs)<br/>
        APTOS Test: Acc <strong>${((t.accuracy || 0) * 100).toFixed(1)}%</strong> | QWK <strong>${t.qwk ?? "--"}</strong> | Ref AUC <strong>${t.referableAuc ?? "--"}</strong><br/>
        IDRiD Ext: Acc <strong>${((id.accuracy || 0) * 100).toFixed(1)}%</strong> | QWK <strong>${id.qwk ?? "--"}</strong> | Ref AUC <strong>${id.referableAuc ?? "--"}</strong>
      </div>
    `;
  });
  body.innerHTML = html;
}

function renderCampSummary(summary) {
  document.getElementById("kpiTotal").textContent     = summary.totalScreened || 0;
  document.getElementById("kpiReferable").textContent = summary.referableCount || 0;
  document.getElementById("kpiReview").textContent    = summary.needsReviewCount || 0;
  document.getElementById("kpiNotRef").textContent    = summary.notReferableCount || 0;

  const dist = summary.gradeDistribution || [0,0,0,0,0];
  const maxVal = Math.max(1, ...dist);
  const labels = ["0: No DR", "1: Mild", "2: Moderate", "3: Severe", "4: Proliferative"];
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
    tbody.innerHTML = '<tr><td colspan="9" style="color:var(--text-muted);">No records saved yet.</td></tr>';
    return;
  }
  tbody.innerHTML = recs.map((r) => `
    <tr>
      <td><strong class="table-patient-name">${escHtml(r.patientName || "Walk-in Patient")}</strong></td>
      <td>${escHtml(r.patientId)}</td>
      <td>${escHtml(r.phcLocation || "--")}</td>
      <td>${escHtml(r.qualityStatus)}</td>
      <td>${escHtml(r.gradeName)}</td>
      <td>${Math.round((r.confidence || 0) * 100)}%</td>
      <td>${escHtml(r.triageTier)}</td>
      <td>${escHtml(r.recommendedOphthalmologist || "--")}</td>
      <td>${escHtml(r.clinicianStatus)}</td>
    </tr>
  `).join("");
}
