/* =========================================================================
   Dual-Mode Bridge: Works in BOTH MATLAB uihtml AND Local Browser Web App
   ========================================================================= */

let matlabComponent = null;
let currentState = null;
let activeOverlayMode = "gradcam";
let activeLang = "en";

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
  // 1. MATLAB uihtml mode
  if (matlabComponent) {
    matlabComponent.Data = {
      source: "js",
      action: action,
      payload: payload || {},
      nonce: Date.now()
    };
    return;
  }

  // 2. Local Python Web App mode (browser fetch API)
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
  // If running in a normal browser (not MATLAB uihtml), fetch initial camp summary
  if (!matlabComponent) {
    setTimeout(() => {
      if (!matlabComponent) sendToBackend("get_camp_summary", {});
    }, 150);
  }
});

// =========================================================================
// UI Navigation & Controls
// =========================================================================

function enterScreening() {
  document.getElementById("welcomeView").classList.add("hidden");
  document.getElementById("screeningView").classList.remove("hidden");
  setAppState("idle", "●", "Ready • Upload or Select Demo");
}

function switchMainTab(tab) {
  const isScreen = tab === "screening";
  document.getElementById("tabScreenBtn").classList.toggle("active", isScreen);
  document.getElementById("tabCampBtn").classList.toggle("active", !isScreen);

  document.getElementById("welcomeView").classList.add("hidden");
  document.getElementById("screeningView").classList.toggle("hidden", !isScreen);
  document.getElementById("campView").classList.toggle("hidden", isScreen);

  if (!isScreen) refreshCampSummary();
}

function toggleReduceMotion(isReduced) {
  document.body.classList.toggle("reduce-motion", Boolean(isReduced));
}

function setAppState(stateName, iconChar, textLabel) {
  document.body.setAttribute("data-state", stateName);
  document.getElementById("stateIcon").textContent = iconChar;
  document.getElementById("stateText").textContent = textLabel;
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
// Actions Sent to Backend (MATLAB or Python)
// =========================================================================

function getPatientMeta() {
  return {
    patientId: document.getElementById("patientIdInput").value || "PHC-2026-001",
    age: Number(document.getElementById("ageInput").value || 0),
    diabetesYears: Number(document.getElementById("dmInput").value || 0),
    backbone: document.getElementById("backboneSelect").value,
    language: activeLang
  };
}

function triggerUpload() {
  if (matlabComponent) {
    setAppState("analyzing", "◌", "Analyzing • Running Quality & AI...");
    setActiveStep(2);
    sendToBackend("upload_and_screen", getPatientMeta());
  } else {
    document.getElementById("browserFileInput").click();
  }
}

function handleBrowserFileUpload(evt) {
  const file = evt.target.files && evt.target.files[0];
  if (!file) return;
  setAppState("analyzing", "◌", "Analyzing • Running Quality & AI...");
  setActiveStep(2);

  const reader = new FileReader();
  reader.onload = () => {
    const meta = getPatientMeta();
    meta.imageDataUri = reader.result;
    meta.filename = file.name;
    sendToBackend("upload_and_screen", meta);
  };
  reader.readAsDataURL(file);
  evt.target.value = "";
}

function runDemoCase(caseKey) {
  setAppState("analyzing", "◌", "Analyzing • Processing Demo Case...");
  setActiveStep(2);
  const meta = getPatientMeta();
  meta.demoCase = caseKey;
  sendToBackend("run_demo_case", meta);
}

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

  // Use local WAV clip first; if browser Web Speech API exists in browser mode, speak text clearly too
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
    } catch (_) {
      // Fall through to WAV audio playback
    }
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
    clinicianComment: document.getElementById("clinicianComment").value
  });
}

function generatePdfReport() {
  setActiveStep(5);
  sendToBackend("generate_pdf", {
    overlayMode: activeOverlayMode,
    clinicianStatus: document.getElementById("clinicianDecision").value,
    clinicianComment: document.getElementById("clinicianComment").value
  });
}

function refreshCampSummary() {
  sendToBackend("get_camp_summary", {});
}

// =========================================================================
// Overlay Mode & Live Opacity Slider (Instantaneous 60fps in JS)
// =========================================================================

function setOverlayMode(mode) {
  activeOverlayMode = mode;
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

  if (data.kind === "screening_result") {
    currentState = data;
    document.getElementById("emptyStateBox").classList.add("hidden");
    document.getElementById("actionStatusText").textContent = "";

    if (!data.isGradable) {
      document.getElementById("analysisResultBox").classList.add("hidden");
      document.getElementById("rejectBox").classList.remove("hidden");
      setAppState("amber", "⚠", "Rejected • Recapture Needed");
      setActiveStep(2);

      document.getElementById("rejectReasonsText").textContent = (data.qualityReasons || []).join(" ");
      document.getElementById("rejectAdviceText").textContent = data.recaptureAdvice || "";
      document.getElementById("rejectPreviewImg").src = data.originalUri || "";
      return;
    }

    document.getElementById("rejectBox").classList.add("hidden");
    document.getElementById("analysisResultBox").classList.remove("hidden");

    const colorMap = {
      green: { icon: "✓", text: "Not Referable" },
      amber: { icon: "⚠", text: "Needs Ophthalmologist Review" },
      red:   { icon: "!", text: "Referable DR" }
    };
    const st = colorMap[data.colorState] || colorMap.amber;
    setAppState(data.colorState, st.icon, st.text);
    setActiveStep(4);

    document.getElementById("triageHeading").textContent = `${st.icon} ${data.triageLabel}`;
    document.getElementById("triageSubline").textContent =
      `Predicted Grade: ${data.gradeIndex} (${data.gradeName})  •  Model: ${data.modelName}`;
    document.getElementById("confBigText").textContent = `${Math.round((data.confidence || 0) * 100)}%`;

    const flags = data.reviewReasons || [];
    document.getElementById("reviewFlagsText").textContent =
      flags.length > 0 ? "Review Trigger(s): " + flags.join(" | ") : "No safety review flags triggered.";

    document.getElementById("origImgEl").src = data.originalUri || "";
    document.getElementById("overlayBaseImgEl").src = data.originalUri || "";
    setOverlayMode(activeOverlayMode);

    renderConfidenceBars(data.probabilities || [0,0,0,0,0], data.gradeIndex);

    const lang = document.getElementById("langSelect").value;
    if (data.adviceByLang) {
      document.getElementById("localizedAdviceText").textContent =
        data.adviceByLang[lang] || data.adviceByLang.en;
    }
  }

  if (data.kind === "voice_clip") {
    if (currentState) currentState.voiceDataUri = data.voiceDataUri;
    if (data.adviceText) {
      document.getElementById("localizedAdviceText").textContent = data.adviceText;
    }
  }

  if (data.kind === "camp_saved") {
    document.getElementById("actionStatusText").textContent = "✓ Saved screening record to camp log.";
    if (data.campSummary) renderCampSummary(data.campSummary);
  }

  if (data.kind === "pdf_generated") {
    setActiveStep(5);
    const statusEl = document.getElementById("actionStatusText");
    if (data.pdfUrl) {
      statusEl.innerHTML = `✓ 1-Page PDF Ready: <a href="${data.pdfUrl}" target="_blank" download style="color:#0F766E; text-decoration:underline;">Open / Download PDF Report</a>`;
      window.open(data.pdfUrl, "_blank");
    } else {
      statusEl.textContent = `✓ 1-Page PDF saved: ${data.pdfPath}`;
    }
  }

  if (data.kind === "camp_summary" && data.campSummary) {
    renderCampSummary(data.campSummary);
  }
}

function renderConfidenceBars(probs, activeGrade) {
  const labels = ["0: No DR", "1: Mild", "2: Moderate", "3: Severe", "4: Proliferative"];
  const box = document.getElementById("confBarsContainer");
  box.innerHTML = "";
  probs.forEach((p, idx) => {
    const pct = Math.round(p * 1000) / 10;
    const row = document.createElement("div");
    row.className = "conf-row";
    row.innerHTML = `
      <span style="font-weight:${idx === activeGrade ? '800' : '600'};">${labels[idx]}</span>
      <div class="bar-track"><div class="bar-fill" style="width:0%;"></div></div>
      <span>${pct.toFixed(1)}%</span>
    `;
    box.appendChild(row);
    requestAnimationFrame(() => {
      row.querySelector(".bar-fill").style.width = `${Math.max(2, pct)}%`;
    });
  });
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
    tbody.innerHTML = '<tr><td colspan="6" style="color:#64748B;">No records saved yet.</td></tr>';
    return;
  }
  tbody.innerHTML = recs.map((r) => `
    <tr>
      <td><strong>${r.patientId}</strong></td>
      <td>${r.qualityStatus}</td>
      <td>${r.gradeName}</td>
      <td>${Math.round((r.confidence || 0) * 100)}%</td>
      <td>${r.triageTier}</td>
      <td>${r.clinicianStatus}</td>
    </tr>
  `).join("");
}
