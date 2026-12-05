function triage = evaluateTriage(qualityRes, pred, lesions, cfg)
% EVALUATETRIAGE  Module 5: Clinical referral triage & review-flagging rules.
%
%   triage = evaluateTriage(qualityRes, pred, lesions)
%   triage = evaluateTriage(qualityRes, pred, lesions, cfg)
%
%   Implements conservative rural-screening safety logic:
%     - Grade >= 2 (Moderate, Severe, Proliferative) -> REFERABLE (Coral Red)
%     - Grade <= 1 (No DR, Mild) with NO flags       -> NOT_REFERABLE (Soft Green)
%     - Grade <= 1 WITH any review flag              -> NEEDS_REVIEW (Amber)
%     - Quality REJECT                               -> RECAPTURE (Amber/Alert)
%
%   Triggers 'needsReview = true' when ANY of these safety conditions hold:
%     1. Low model confidence (< 0.65) or narrow top-2 margin (< 0.15)
%     2. Borderline image quality from Module 1
%     3. Model vs candidate lesion conflict:
%          - Model says No DR / Mild, but significant candidate lesions exist
%          - Model says Severe / Proliferative, but zero candidate lesions exist

    if nargin < 4 || isempty(cfg)
        cfg.minConfidence = 0.65;
        cfg.minMargin     = 0.15;
    end

    % Default return if quality gate rejected the image
    if strcmpi(qualityRes.status, 'REJECT')
        triage.tier           = 'RECAPTURE';
        triage.label          = 'Recapture Required';
        triage.isReferable    = false;
        triage.needsReview    = true;
        triage.reviewReasons  = qualityRes.reasons;
        triage.colorState     = 'amber';
        triage.advice         = buildLocalizedAdvice('RECAPTURE', 0);
        triage.disclaimer     = 'Screening support tool only — not a diagnostic device.';
        return;
    end

    reviewReasons = {};

    % 1. Confidence & margin check
    if pred.confidence < cfg.minConfidence
        reviewReasons{end+1} = sprintf('Low model confidence (%.0f%% < %.0f%% threshold).', ...
            100 * pred.confidence, 100 * cfg.minConfidence);
    elseif pred.top2Margin < cfg.minMargin
        reviewReasons{end+1} = sprintf('Close probability between top two grades (margin %.0f%%).', ...
            100 * pred.top2Margin);
    end

    % 2. Borderline quality check
    if strcmpi(qualityRes.status, 'BORDERLINE') || qualityRes.needsReviewFlag
        reviewReasons{end+1} = ['Borderline image quality: ' strjoin(qualityRes.reasons, ' ')];
    end

    % 3. Model vs Candidate Lesion conflict check
    hasLesions = ~isempty(lesions) && lesions.hasSignificantFindings;
    if pred.gradeIndex <= 1 && hasLesions
        reviewReasons{end+1} = sprintf( ...
            'Model-lesion conflict: AI predicted %s, but candidate lesion detector found suspicious regions (EX=%d, HE=%d, MA=%d).', ...
            pred.gradeName, lesions.counts.exudateClusters, ...
            lesions.counts.haemorrhageClusters, lesions.counts.maCandidates);
    elseif pred.gradeIndex >= 3 && ~isempty(lesions) && ...
           (lesions.counts.exudateClusters + lesions.counts.haemorrhageClusters + lesions.counts.maCandidates == 0)
        reviewReasons{end+1} = sprintf( ...
            'Model-lesion conflict: AI predicted %s, but no clear candidate lesions were segmented.', ...
            pred.gradeName);
    end

    isReferable = (pred.gradeIndex >= 2);
    needsReview = ~isempty(reviewReasons);

    if isReferable
        tier       = 'REFERABLE';
        label      = 'Referable DR — Refer to Ophthalmologist';
        colorState = 'red';
    elseif needsReview
        tier       = 'NEEDS_REVIEW';
        label      = 'Needs Ophthalmologist Review';
        colorState = 'amber';
    else
        tier       = 'NOT_REFERABLE';
        label      = 'Not Referable — Routine Follow-up';
        colorState = 'green';
    end

    triage.tier          = tier;
    triage.label         = label;
    triage.isReferable   = isReferable;
    triage.needsReview   = needsReview;
    triage.reviewReasons = reviewReasons;
    triage.colorState    = colorState;
    triage.advice        = buildLocalizedAdvice(tier, pred.gradeIndex);
    triage.disclaimer    = 'Screening support tool only — NOT a medical diagnostic device.';
end

function adv = buildLocalizedAdvice(tier, gradeIdx)
    switch tier
        case 'REFERABLE'
            adv.en = sprintf(['Moderate or higher DR signs detected (Grade %d). ', ...
                'Refer patient to a district eye hospital / ophthalmologist for dilated eye examination within 2 weeks.'], gradeIdx);
            adv.kn = 'ಮಧ್ಯಮ ಅಥವಾ ಹೆಚ್ಚಿನ ಮಧುಮೇಹ ರೆಟಿನೋಪತಿ ಲಕ್ಷಣಗಳು ಕಂಡುಬಂದಿವೆ. ದಯವಿಟ್ಟು 2 ವಾರಗಳೊಳಗೆ ನೇತ್ರ ತಜ್ಞರನ್ನು ಭೇಟಿ ಮಾಡಿ.';
            adv.hi = 'मॉडरेट या उससे अधिक डायबिटिक रेटिनोपैथी के संकेत मिले हैं। कृपया 2 सप्ताह के भीतर नेत्र विशेषज्ञ को दिखाएं।';
        case 'NEEDS_REVIEW'
            adv.en = ['Screening result requires ophthalmologist review due to borderline quality, low AI confidence, ', ...
                'or mismatch with candidate lesion regions. Forward image and heatmap to reviewing specialist.'];
            adv.kn = 'ಚಿತ್ರದ ಸ್ಪಷ್ಟತೆ ಅಥವಾ AI ವಿಶ್ವಾಸಾರ್ಹತೆ ಕಡಿಮೆಯಿರುವುದರಿಂದ ನೇತ್ರ ತಜ್ಞರ ಪರಿಶೀಲನೆ ಅಗತ್ಯವಿದೆ.';
            adv.hi = 'छवि की गुणवत्ता या एआई विश्वास कम होने के कारण इस रिपोर्ट की नेत्र विशेषज्ञ द्वारा समीक्षा आवश्यक है।';
        case 'RECAPTURE'
            adv.en = 'Image quality is not gradable. Please clean the lens, adjust lighting/focus, and capture the retinal image again.';
            adv.kn = 'ಚಿತ್ರವು ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. ದಯವಿಟ್ಟು ಬೆಳಕು ಮತ್ತು ಫೋಕಸ್ ಸರಿಪಡಿಸಿ ಮತ್ತೆ ಫೋಟೋ ತೆಗೆಯಿರಿ.';
            adv.hi = 'छवि स्पष्ट नहीं है। कृपया रोशनी और फोकस ठीक करके दोबारा फोटो लें।';
        otherwise % NOT_REFERABLE
            adv.en = ['No referable Diabetic Retinopathy detected at this screening. ', ...
                'Maintain blood sugar control and schedule routine annual retinal screening.'];
            adv.kn = 'ತುರ್ತು ರೆಫರಲ್ ಅಗತ್ಯವಿಲ್ಲ. ರಕ್ತದ ಸಕ್ಕರೆ ಪ್ರಮಾಣವನ್ನು ನಿಯಂತ್ರಣದಲ್ಲಿಡಿ ಮತ್ತು ವಾರ್ಷಿಕ ಕಣ್ಣಿನ ತಪಾಸಣೆ ಮಾಡಿಸಿ.';
            adv.hi = 'तत्काल रेफरल की आवश्यकता नहीं है। रक्त शर्करा नियंत्रित रखें और वार्षिक नेत्र जांच कराएं।';
    end
end
