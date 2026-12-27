# Explainable AI for Diabetic Retinopathy Screening in Rural India (MATLAB Prototype)

> **Clinical Disclaimer:** This prototype is a **screening support tool**, **not** a certified medical diagnostic device. Referable or flagged cases must be reviewed and confirmed by a qualified ophthalmologist.

---

## 1. Quick Start (Two Ways to Run)

### Option A: Zero-License Local Web App (Runs Immediately on This Laptop!)
Uses **Python 3.11 + NumPy + Pillow + Matplotlib** (already installed—no MATLAB license needed) and serves the exact **"Inside the Retina"** web dashboard in your browser:
- Double-click [run_web_demo.bat](file:///d:/DR_Explainable_Screening/run_web_demo.bat), **or** run:
  ```powershell
  python d:\DR_Explainable_Screening\python_web\server.py
  ```
- Open `http://127.0.0.1:8765/` in Chrome/Edge.

### Option B: MATLAB Desktop App (For College Lab / 30-Day MathWorks Trial)
In MATLAB (R2020b–R2024b recommended):

```matlab
cd('d:\DR_Explainable_Screening')

% 1. Verify all 7 modules end-to-end
run('tests\test_end_to_end_pipeline.m')

% 2. Launch the "Inside the Retina" Dashboard
run('app\launchApp.m')
```

---

## 2. Manual Downloads Needed (Team Setup Checklist)

1. **MATLAB + Toolboxes** (install via your university/MathWorks license):
   - **MATLAB** (R2022b–R2024b recommended; works down to R2020b)
   - **Image Processing Toolbox**
   - **Deep Learning Toolbox**
   - **Statistics and Machine Learning Toolbox**
   - *(Free Add-Ons in MATLAB Add-On Explorer)*:
     - `Deep Learning Toolbox Model for ResNet-18 Network`
     - `Deep Learning Toolbox Model for EfficientNet-B0 Network`
   - *(Note: MATLAB Report Generator is **NOT** required — PDFs export via built-in `exportgraphics` / `print -dpdf`.)*
2. **APTOS 2019 Blindness Detection Dataset** (Kaggle sign-in required):
   - Place `train.csv` and `train_images/` inside `data\aptos2019\`.
3. **IDRiD Dataset** (IEEE DataPort sign-in required):
   - Place grading CSV & images inside `data\idrid\grading\` and lesion masks (`_EX`, `_HE`, `_MA`) inside `data\idrid\segmentation\`.
4. **Optional Real Voice Recordings (Kannada, Hindi, English):**
   - Replace the generated `.wav` files in `assets\audio\en\`, `kn\`, and `hi\` following `assets\audio\RECORDING_SCRIPT.txt`.

---

## 3. Training & Separate Evaluation on APTOS + IDRiD

```matlab
addpath(genpath('src'))

% 1. Stratified split (70/15/15) + dampened class weights
[tr, va, te, cWeights, info] = splitAptosDataset( ...
    'data\aptos2019\train.csv', 'data\aptos2019\train_images', [0.70 0.15 0.15], 42);

% 2. Train & compare two lightweight CNNs
opts = struct('backbone', 'resnet18', 'maxEpochs', 12, 'miniBatchSize', 16, 'initialLR', 1e-4);
trainDRModel(tr, va, cWeights, opts);

opts.backbone = 'efficientnetb0';
trainDRModel(tr, va, cWeights, opts);

% 3. Evaluate on APTOS test split and IDRiD separately (never mixed)
compTable = runSeparateEvaluations(te, ...
    'data\idrid\grading\a. IDRiD_Disease Grading_Training Labels.csv', ...
    'data\idrid\grading\images', {'resnet18', 'efficientnetb0'});
```

---

## 4. Folder Map

- `app/` — `DRScreeningApp.m` (`uifigure` + `uihtml` controller) & `launchApp.m`
- `ui/` — `"Inside the Retina"` light HTML/CSS/JS frontend (`index.html`, `theme_retina.css`, `bridge.js`)
- `src/quality/` — Module 1: Blur, illumination, FOV visibility gate + threshold tuner
- `src/preprocess/` — Module 2: FOV crop, aspect-preserving resize, Lab-L CLAHE
- `src/grading/` — Module 3: Stratified split, class weights, ResNet-18 / EfficientNet-B0
- `src/xai/` — Module 4: Grad-CAM, LIME, candidate lesion detection + IDRiD mask check
- `src/triage/` — Module 5: Referable DR rules, conflict/review flags, offline camp log
- `src/voice/` — Module 6: Offline EN / KN / HI audio playback
- `src/report/` — Module 7: Single-page A4 PDF report generator
- `src/eval/` — Evaluation metrics (QWK, Per-Class P/R/F1, Confusion Matrix, Sens/Spec)
- `tests/` — Standalone verification scripts for Modules 1–7 (`test_mod1_...` to `test_end_to_end_pipeline.m`)
- `docs/` — Web hosting requirements & limitations, 5-minute demo script, and Viva Q&A

Demonstrated for SEPM tool activity.
