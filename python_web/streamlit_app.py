import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import streamlit as st
import dr_engine as eng

st.set_page_config(page_title="DR Screening", layout="wide")
st.title("Explainable Diabetic Retinopathy Screening")
st.caption("Screening support prototype. Not a certified medical diagnostic device.")

backbone = st.selectbox("Model", ["efficientnet_b0", "resnet18"])
lang = st.selectbox("Advice language", ["en", "kn", "hi"])
file = st.file_uploader("Upload retinal fundus image", type=["jpg", "jpeg", "png"])

if file:
    img = eng.load_rgb_float(file.getvalue())
    quality = eng.check_fundus_quality(img)

    st.subheader(f"Image quality: {quality['status']}")
    for r in quality["reasons"]:
        st.write("•", r)

    if quality["status"] == "REJECT":
        st.warning(quality["recaptureAdvice"])
        st.stop()

    with st.spinner("Analysing..."):
        prep = eng.preprocess_fundus(img)
        pred = eng.predict_dr_grade(prep, backbone=backbone)
        xai = eng.compute_xai_and_lesions(prep, pred)
        triage = eng.evaluate_triage(quality, pred, xai["lesions"])

    box = {"red": st.error, "amber": st.warning, "green": st.success}[triage["colorState"]]
    box(triage["label"])
    st.write(f"**Grade {pred['gradeIndex']} ({pred['gradeName']})**, confidence {pred['confidence']*100:.1f}%")
    st.write(triage["advice"][lang])
    for r in triage["reviewReasons"]:
        st.write("•", r)

    c1, c2, c3, c4 = st.columns(4)
    c1.image(prep["enhancedRGB"], caption="Enhanced fundus")
    c2.image(xai["blendedForPdf"]["gradcam"], caption=xai["gradcamLabel"])
    c3.image(xai["blendedForPdf"]["lime"], caption=xai["limeLabel"])
    c4.image(xai["blendedForPdf"]["lesions"], caption="Possible lesions")

    if not pred["isTrainedModel"]:
        st.info("Trained weights not found, so the demo fallback scorer was used.")
