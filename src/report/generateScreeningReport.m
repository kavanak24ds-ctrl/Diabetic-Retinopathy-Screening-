function pdfPath = generateScreeningReport(reportData, outputDir)
% GENERATESCREENINGREPORT  Module 7: Generate a clean 1-page A4 PDF report.
%
%   pdfPath = generateScreeningReport(reportData, outputDir)
%
%   Generates a crisp one-page A4 PDF WITHOUT requiring MATLAB Report
%   Generator (uses built-in figure PDF export via exportgraphics / print).
%
%   Required fields in 'reportData':
%     .patientId, .age, .diabetesYears
%     .originalRGB    - Preprocessed RGB image [0,1]
%     .overlayRGB     - Active XAI/lesion overlay RGB [0,1]
%     .overlayLabel   - e.g. 'Grad-CAM Overlay' or 'Candidate Lesions'
%     .pred           - Struct from predictDRGrade()
%     .triage         - Struct from evaluateTriage()
%     .quality        - Struct from checkFundusQuality()
%     .clinicianStatus, .clinicianComment (optional)

    if nargin < 2 || isempty(outputDir)
        outputDir = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'reports');
    end
    if ~exist(outputDir, 'dir'), mkdir(outputDir); end

    pid = regexprep(char(string(getFieldOr(reportData, 'patientId', 'CAMP-001'))), '[^A-Za-z0-9_-]', '_');
    tsFile = datestr(now, 'yyyymmdd_HHMMSS');
    pdfPath = fullfile(outputDir, sprintf('DR_Report_%s_%s.pdf', pid, tsFile));

    % Create hidden A4 figure (light theme, crisp typography)
    fig = figure('Visible', 'off', 'Color', [1 1 1], ...
        'Units', 'inches', 'Position', [0.5 0.5 8.27 11.69], ...
        'PaperUnits', 'inches', 'PaperSize', [8.27 11.69], ...
        'PaperPosition', [0 0 8.27 11.69]);

    cleanupObj = onCleanup(@() closeIfValid(fig));

    % Background canvas axis for structured layout
    axBg = axes(fig, 'Position', [0 0 1 1], 'Visible', 'off');
    xlim(axBg, [0 1]); ylim(axBg, [0 1]); hold(axBg, 'on');

    % Soft teal top banner
    rectangle(axBg, 'Position', [0.05 0.90 0.90 0.065], 'FaceColor', [0.89 0.96 0.95], ...
        'EdgeColor', [0.55 0.80 0.78], 'LineWidth', 1);
    text(axBg, 0.07, 0.942, 'Explainable Diabetic Retinopathy Screening Report', ...
        'FontSize', 14, 'FontWeight', 'bold', 'Color', [0.08 0.25 0.27]);
    text(axBg, 0.07, 0.916, 'Rural Eye Screening Support Prototype  |  Not a Medical Diagnostic Device', ...
        'FontSize', 9, 'Color', [0.22 0.42 0.44]);
    text(axBg, 0.93, 0.928, datestr(now, 'dd-mmm-yyyy HH:MM'), ...
        'FontSize', 9, 'HorizontalAlignment', 'right', 'Color', [0.25 0.35 0.36]);

    % Patient metadata box
    rectangle(axBg, 'Position', [0.05 0.815 0.90 0.070], 'FaceColor', [0.98 0.97 0.96], ...
        'EdgeColor', [0.86 0.84 0.82]);
    pname  = char(string(getFieldOr(reportData, 'patientName', 'Not Provided')));
    ageVal = getFieldOr(reportData, 'age', '--');
    dmVal  = getFieldOr(reportData, 'diabetesYears', '--');
    qStat  = reportData.quality.status;
    text(axBg, 0.07, 0.860, sprintf('Patient: %s   |   ID: %s   |   Age: %s yrs   |   Diabetes: %s yrs', ...
        pname, pid, string(ageVal), string(dmVal)), 'FontSize', 10, 'FontWeight', 'bold', 'Color', [0.15 0.18 0.20]);
    text(axBg, 0.07, 0.832, sprintf('Image Quality Gate: %s', qStat), ...
        'FontSize', 9, 'Color', [0.30 0.34 0.36]);

    % Triage color badge
    switch lower(char(reportData.triage.colorState))
        case 'red',   badgeFace = [0.99 0.88 0.87]; badgeEdge = [0.82 0.24 0.24]; badgeTxt = [0.65 0.10 0.12];
        case 'amber', badgeFace = [1.00 0.95 0.84]; badgeEdge = [0.85 0.56 0.10]; badgeTxt = [0.58 0.34 0.02];
        otherwise,    badgeFace = [0.88 0.97 0.91]; badgeEdge = [0.18 0.62 0.36]; badgeTxt = [0.09 0.42 0.22];
    end
    rectangle(axBg, 'Position', [0.05 0.725 0.90 0.075], 'FaceColor', badgeFace, ...
        'EdgeColor', badgeEdge, 'LineWidth', 1.4);
    text(axBg, 0.07, 0.775, sprintf('TRIAGE DECISION: %s', upper(reportData.triage.label)), ...
        'FontSize', 11.5, 'FontWeight', 'bold', 'Color', badgeTxt);
    text(axBg, 0.07, 0.744, sprintf('Predicted ICDR Grade: %d - %s   |   Confidence: %.1f%%   |   Ophthalmologist Review: %s', ...
        reportData.pred.gradeIndex, reportData.pred.gradeName, ...
        100 * reportData.pred.confidence, ternary(reportData.triage.needsReview, 'FLAGGED', 'Not Triggered')), ...
        'FontSize', 9.5, 'Color', [0.18 0.20 0.22]);

    % Side-by-side Fundus Images on neutral gray panels
    rectangle(axBg, 'Position', [0.05 0.42 0.43 0.285], 'FaceColor', [0.95 0.95 0.96], 'EdgeColor', [0.82 0.83 0.85]);
    rectangle(axBg, 'Position', [0.52 0.42 0.43 0.285], 'FaceColor', [0.95 0.95 0.96], 'EdgeColor', [0.82 0.83 0.85]);

    axImg1 = axes(fig, 'Position', [0.07 0.445 0.39 0.23]);
    showImageCompat(axImg1, reportData.originalRGB);
    title(axImg1, 'Enhanced Retinal Fundus', 'FontSize', 9.5, 'Color', [0.18 0.20 0.22]);

    axImg2 = axes(fig, 'Position', [0.54 0.445 0.39 0.23]);
    showImageCompat(axImg2, reportData.overlayRGB);
    title(axImg2, 'AI Attention Heatmap', 'FontSize', 9.5, 'Color', [0.18 0.20 0.22]);
    text(axBg, 0.735, 0.432, 'Visual attention / highlighted regions only — NOT confirmed lesions', ...
        'FontSize', 7.5, 'HorizontalAlignment', 'center', 'Color', [0.40 0.42 0.45]);

    % Single-bar chart representing ONLY the predicted DR grade
    axBars = axes(fig, 'Position', [0.20 0.255 0.60 0.13]);
    predPct = 100 * double(reportData.pred.confidence);
    bar(axBars, 1, predPct, 0.38, 'FaceColor', [0.06 0.46 0.43], 'EdgeColor', 'none');
    gradeLabelStr = sprintf('Grade %d: %s', reportData.pred.gradeIndex, reportData.pred.gradeName);
    set(axBars, 'XTick', 1, 'XTickLabel', {gradeLabelStr}, ...
        'FontSize', 9, 'YGrid', 'on', 'Box', 'off', 'Color', [0.99 0.99 0.99]);
    xlim(axBars, [0.4 1.6]);
    ylim(axBars, [0 112]);
    ylabel(axBars, 'Confidence (%)', 'FontSize', 8.5);
    title(axBars, 'Predicted DR Grade & Confidence', 'FontSize', 9.5, 'FontWeight', 'bold');
    text(axBars, 1, predPct + 3.5, sprintf('%.1f%%', predPct), ...
        'HorizontalAlignment', 'center', 'FontSize', 9.5, 'FontWeight', 'bold');

    % Advice & Clinician Review Section
    rectangle(axBg, 'Position', [0.05 0.105 0.90 0.125], 'FaceColor', [0.98 0.98 0.99], 'EdgeColor', [0.82 0.84 0.86]);
    text(axBg, 0.07, 0.210, 'Recommended Action & Review Notes:', 'FontSize', 9.5, 'FontWeight', 'bold', 'Color', [0.15 0.20 0.22]);
    adviceLines = wrapTextLines(reportData.triage.advice.en, 96);
    for li = 1:min(2, numel(adviceLines))
        text(axBg, 0.07, 0.186 - (li-1)*0.020, adviceLines{li}, 'FontSize', 8.5, 'Color', [0.20 0.22 0.24]);
    end

    cStat = char(string(getFieldOr(reportData, 'clinicianStatus', 'Pending Ophthalmologist Review')));
    cNote = char(string(getFieldOr(reportData, 'clinicianComment', 'None recorded')));
    text(axBg, 0.07, 0.125, sprintf('Clinician Decision: %s   |   Notes: %s', cStat, cNote), ...
        'FontSize', 8.5, 'FontWeight', 'bold', 'Color', [0.25 0.28 0.32]);

    % Mandatory Disclaimer Footer (wrapped neatly inside box)
    rectangle(axBg, 'Position', [0.05 0.024 0.90 0.062], 'FaceColor', [1.00 0.96 0.95], 'EdgeColor', [0.85 0.60 0.58]);
    text(axBg, 0.50, 0.055, ...
        sprintf('DISCLAIMER: This prototype is a screening support tool for rural health camps,\nNOT a certified medical diagnostic device. Referable cases require ophthalmologist review.'), ...
        'FontSize', 7.6, 'FontWeight', 'bold', 'HorizontalAlignment', 'center', 'VerticalAlignment', 'middle', 'Color', [0.58 0.15 0.15]);

    % Export 1-page PDF (R2020a+ exportgraphics; fallback to print -dpdf)
    if ~isempty(which('exportgraphics'))
        exportgraphics(fig, pdfPath, 'ContentType', 'vector');
    else
        print(fig, pdfPath, '-dpdf', '-bestfit');
    end
end

function showImageCompat(ax, img)
    if ~isempty(which('imshow'))
        imshow(img, 'Parent', ax);
    else
        image(ax, img);
        axis(ax, 'image', 'off');
    end
end

function lines = wrapTextLines(str, maxChars)
    words = strsplit(char(str), ' ');
    lines = {};
    cur = '';
    for i = 1:numel(words)
        if isempty(cur)
            cur = words{i};
        elseif length(cur) + 1 + length(words{i}) <= maxChars
            cur = [cur ' ' words{i}]; %#ok<AGROW>
        else
            lines{end+1} = cur; %#ok<AGROW>
            cur = words{i};
        end
    end
    if ~isempty(cur), lines{end+1} = cur; end
end

function val = getFieldOr(st, field, def)
    if isstruct(st) && isfield(st, field) && ~isempty(st.(field))
        val = st.(field);
    else
        val = def;
    end
end

function out = ternary(c, a, b)
    if c, out = a; else, out = b; end
end

function closeIfValid(fig)
    if isgraphics(fig), close(fig); end
end
