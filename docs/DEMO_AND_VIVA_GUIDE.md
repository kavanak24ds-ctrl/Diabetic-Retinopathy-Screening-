# 5-Minute Live Demo Script & Viva Preparation Guide

## Part A: 5-Minute Live Demo Script (4 Team Members)

### 0:00 – 0:50 | Member 1: Problem & Quality Gate (Welcome + Bad-Quality Demo)
1. Launch `app\launchApp.m` showing the **"Inside the Retina"** light animated welcome screen.
2. Click **Start Screening**. Point out the state indicator (*Ready • Calm Idle*) and the **Reduce motion** switch.
3. Click **`✕ Bad Blurry (Reject)`** in Demo Mode.
   - Show how **Module 1** catches out-of-focus capture *inside* the eroded retinal FOV, displays the plain-language reason, and prompts for recapture—preventing garbage-in, garbage-out.

### 0:50 – 2:10 | Member 2: Preprocessing & 5-Class DR Grading
1. Click **`★ Sample With Lesions (Referable Demo)`** (or upload a real APTOS/IDRiD image).
2. Point out the 5-step progress bar (`Upload → Quality → Result → Explanation → Report`) and scanning sweep.
3. Explain **Module 2** (black-border crop, square aspect-preserving resize to `224x224`, and `L*a*b*` CLAHE contrast enhancement).
4. Explain **Module 3** (stratified APTOS split, dampened inverse class weights, ResNet-18 vs EfficientNet-B0 comparison, and the animated 5-class confidence bars).

### 2:10 – 3:30 | Member 3: Explainability, Candidate Lesions & Triage
1. Show the **Side-by-Side Neutral Panels** (explain why fundus images sit on still flat gray, never tinted backgrounds).
2. Move the **Overlay Opacity Slider** smoothly and switch between **Grad-CAM**, **LIME**, and **Candidate Lesions** (yellow exudates, red haemorrhages, cyan microaneurysms, with optic-disc exclusion).
3. Emphasize: *"Heatmaps and candidate markers support visual review — they are NOT confirmed lesions."*
4. Show the **Coral Red / Amber / Soft Green** triage card and explain the 3 review-flag rules (low confidence, borderline quality, or model-lesion conflict).

### 3:30 – 5:00 | Member 4: Local-Language Voice, PDF Report & Camp Summary
1. Switch the language selector to **Kannada** (or **Hindi**) and click **▶ Play Result** to show offline audio + animated sound wave.
2. Select Clinician Review (`Accepted`), enter a note, click **Save to Camp Log**, and click **Generate 1-Page PDF** (open the generated A4 PDF showing the disclaimer).
3. Switch to the **Camp Summary** tab to show live camp statistics (patients screened, 5-grade distribution, referrals) stored completely offline.

---

## Part B: Likely Viva Questions & Crisp Answers

1. **Why did you erode the retinal FOV mask before measuring blur in Module 1?**
   *Because the circular boundary between the black camera frame and the bright retina creates a very sharp artificial edge. Even a blurry fundus image has a high Laplacian response on that rim; eroding by 6% ensures we measure focus strictly on retinal vessels.*

2. **Why apply CLAHE to the `L*` channel of CIE `L*a*b*` instead of RGB channels?**
   *Equalizing R, G, and B separately distorts color balance and creates unnatural tints. Enhancing only perceptual lightness `L*` boosts vessel and lesion contrast while preserving true retinal hues.*

3. **Why is Accuracy misleading on APTOS 2019, and why do you report Quadratic Weighted Kappa (QWK)?**
   *APTOS is heavily imbalanced (~49% No DR). A naive model predicting No DR gets high accuracy but misses severe cases. QWK measures agreement across ordinal grades 0–4 and penalizes predicting 0 for a 4 much more heavily than predicting 3 for a 4.*

4. **How did you handle class imbalance during CNN training?**
   *Using stratified 70/15/15 train/val/test splits and square-root dampened inverse-frequency class weights (`1 / sqrt(N_c)`) in the classification layer, plus rotation/flip augmentation.*

5. **Why test on IDRiD separately instead of mixing IDRiD into APTOS training?**
   *APTOS and IDRiD come from different cameras and populations. Keeping IDRiD completely held out tests true cross-domain generalization on Indian clinical data without data leakage.*

6. **What is the difference between Grad-CAM and LIME, and why add Candidate Lesion Detection?**
   *Grad-CAM uses gradients flowing into the last convolutional layer (fast, architecture-tied), while LIME perturbs local image patches and fits a linear surrogate (model-agnostic). Classical candidate lesion detection (with optic-disc exclusion) provides an independent anatomical cross-check so conflicts trigger ophthalmologist review.*

7. **How does the `uihtml` frontend communicate with MATLAB without external internet libraries?**
   *MATLAB loads local `ui/index.html`, CSS, and JS inside a `uihtml` component. JavaScript writes action payloads to `htmlComponent.Data` (triggering MATLAB's `DataChangedFcn`), and MATLAB pushes Base64 PNG/WAV URIs and JSON triage states back to JS.*

8. **Can this tool replace an ophthalmologist?**
   *No. It is an offline screening support tool for rural camps that filters ungradable captures, flags uncertain/conflicting cases for specialist review, and assists timely referral.*
