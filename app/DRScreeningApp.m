classdef DRScreeningApp < handle
% DRSCREENINGAPP  Main MATLAB uifigure + uihtml Desktop App Controller.
%
%   app = DRScreeningApp()
%
%   Hosts the "Inside the Retina" HTML/CSS/JS frontend inside a MATLAB
%   uihtml component and connects user clicks to Modules 1-7:
%     Module 1: checkFundusQuality (blur, illumination, visibility gate)
%     Module 2: preprocessFundus   (FOV crop, aspect pad/resize, CLAHE)
%     Module 3: predictDRGrade     (ResNet-18 / EfficientNet-B0 / Demo mode)
%     Module 4: computeGradCAM, computeLIME, detectCandidateLesions
%     Module 5: evaluateTriage & campLogManager
%     Module 6: getVoiceClipForTriage & playVoiceResult (EN / KN / HI)
%     Module 7: generateScreeningReport (1-page A4 PDF)

    properties (Access = private)
        RootDir   char
        Fig       matlab.ui.Figure
        HtmlComp  matlab.ui.control.HTML
        LastRun   struct = struct()
    end

    methods (Access = public)
        function app = DRScreeningApp()
            if isempty(which('uihtml'))
                error('DRScreeningApp:RequiresR2019bOrNewer', ...
                    'uihtml is required (MATLAB R2019b or newer).');
            end

            appDir = fileparts(mfilename('fullpath'));
            app.RootDir = fullfile(appDir, '..');
            addpath(genpath(fullfile(app.RootDir, 'src')));

            % Ensure offline demo images & offline voice clips are ready
            generateDemoFundusSamples(fullfile(app.RootDir, 'assets', 'demo_cases'));
            generateOfflineVoiceClips(fullfile(app.RootDir, 'assets', 'audio'), false);

            % Build desktop window (light cream backdrop to match theme)
            app.Fig = uifigure( ...
                'Name', 'Inside the Retina — Explainable DR Screening Support', ...
                'Position', [80, 50, 1280, 820], ...
                'Color', [1.0, 0.98, 0.95]);

            htmlPath = fullfile(app.RootDir, 'ui', 'index.html');
            app.HtmlComp = uihtml(app.Fig, ...
                'Position', [1, 1, 1280, 820], ...
                'HTMLSource', htmlPath, ...
                'DataChangedFcn', @(src, evt) app.onHtmlDataChanged(src, evt));

            % Keep uihtml full-bleed on window resize
            app.Fig.SizeChangedFcn = @(~, ~) app.onResize();
        end
    end

    methods (Access = private)
        function onResize(app)
            if isvalid(app.Fig) && isvalid(app.HtmlComp)
                pos = app.Fig.Position;
                app.HtmlComp.Position = [1, 1, max(100, pos(3)), max(100, pos(4))];
            end
        end

        function onHtmlDataChanged(app, src, ~)
            d = src.Data;
            if ~isstruct(d) || ~isfield(d, 'source') || ~strcmp(d.source, 'js')
                return;
            end

            action = char(string(d.action));
            payload = struct();
            if isfield(d, 'payload') && isstruct(d.payload)
                payload = d.payload;
            end

            switch action
                case 'init'
                    app.sendCampSummary();

                case 'upload_and_screen'
                    [file, path] = uigetfile( ...
                        {'*.png;*.jpg;*.jpeg;*.tif;*.bmp', 'Retinal Fundus Images'}, ...
                        'Select Retinal Fundus Image');
                    if isequal(file, 0)
                        app.pushToHtml(struct('source', 'matlab', 'kind', 'cancelled'));
                        return;
                    end
                    app.runScreeningPipeline(fullfile(path, file), payload);

                case 'run_demo_case'
                    demoDir = fullfile(app.RootDir, 'assets', 'demo_cases');
                    switch char(string(payload.demoCase))
                        case 'good',       f = 'demo_good_normal.png';
                        case 'borderline', f = 'demo_borderline_dim.png';
                        case 'blurry',     f = 'demo_bad_blurry.png';
                        case 'dark',       f = 'demo_bad_dark.png';
                        case 'lesions',    f = 'demo_referable_lesions.png';
                        otherwise,         f = 'demo_good_normal.png';
                    end
                    imgPath = fullfile(demoDir, f);
                    if strcmp(f, 'demo_referable_lesions.png') && ~exist(imgPath, 'file')
                        app.createReferableDemoIfMissing(imgPath);
                    end
                    app.runScreeningPipeline(imgPath, payload);

                case 'fetch_voice_clip'
                    if isfield(app.LastRun, 'triage')
                        vi = getVoiceClipForTriage(app.LastRun.triage, payload.language, true);
                        app.pushToHtml(struct('source', 'matlab', 'kind', 'voice_clip', ...
                            'voiceDataUri', vi.dataUri, 'adviceText', vi.text));
                    end

                case 'play_voice_matlab'
                    if isfield(app.LastRun, 'triage')
                        playVoiceResult(app.LastRun.triage, payload.language);
                    end

                case 'save_camp_record'
                    if isfield(app.LastRun, 'triage')
                        rec = app.buildCampRecord(payload);
                        sumOut = campLogManager('append', rec, fullfile(app.RootDir, 'camp_logs'));
                        app.pushToHtml(struct('source', 'matlab', 'kind', 'camp_saved', ...
                            'campSummary', app.formatSummaryForJS(sumOut)));
                    end

                case 'generate_pdf'
                    if isfield(app.LastRun, 'triage')
                        rep = app.buildReportStruct(payload);
                        pdfPath = generateScreeningReport(rep, fullfile(app.RootDir, 'reports'));
                        app.pushToHtml(struct('source', 'matlab', 'kind', 'pdf_generated', ...
                            'pdfPath', pdfPath));
                    end

                case 'get_camp_summary'
                    app.sendCampSummary();
            end
        end

        function runScreeningPipeline(app, imgPath, meta)
            % Module 1: Image Quality Gate
            qRes = checkFundusQuality(imgPath);

            if ~qRes.isGradable
                raw = imread(imgPath);
                app.LastRun = struct('patientMeta', meta, 'quality', qRes, 'triage', ...
                    evaluateTriage(qRes, struct('gradeIndex',0,'gradeName','Ungraded','confidence',0,'top2Margin',0), []));
                app.pushToHtml(struct( ...
                    'source', 'matlab', ...
                    'kind', 'screening_result', ...
                    'isGradable', false, ...
                    'qualityReasons', {qRes.reasons}, ...
                    'recaptureAdvice', qRes.recaptureAdvice, ...
                    'originalUri', encodeRGBToPngUri(double(raw)/255, [])));
                return;
            end

            % Module 2: Preprocessing
            prep = preprocessFundus(imgPath, [224, 224], qRes);

            % Module 3: Grading (trained CNN if present, else explicit Demo Mode)
            backbone = char(string(meta.backbone));
            pred = predictDRGrade(prep, backbone, true);

            % Module 4: Explainability + Candidate Lesion Detection
            camOut  = computeGradCAM(prep, pred, 0.50);
            limeOut = computeLIME(prep, pred, 8, 40, 0.50);
            lesions = detectCandidateLesions(prep);

            % Module 5: Triage & Safety Review Rules
            triage = evaluateTriage(qRes, pred, lesions);

            % Module 6: Voice Clip for selected language
            lang = 'en';
            if isfield(meta, 'language'), lang = char(string(meta.language)); end
            voiceInfo = getVoiceClipForTriage(triage, lang, true);

            % Save current session run for PDF / Camp Logging
            app.LastRun = struct( ...
                'patientMeta', meta, ...
                'quality', qRes, ...
                'prep', prep, ...
                'pred', pred, ...
                'camOut', camOut, ...
                'limeOut', limeOut, ...
                'lesions', lesions, ...
                'triage', triage);

            % Build transparent RGBA overlay layers so JS opacity slider is 60fps
            origUri    = encodeRGBToPngUri(prep.enhancedRGB, []);
            camLayer   = encodeHeatmapLayerUri(camOut.heatmap, 'jet');
            limeLayer  = encodeHeatmapLayerUri(limeOut.heatmap, 'hot');
            lesLayer   = encodeLesionLayerUri(lesions);

            outStruct = struct( ...
                'source',          'matlab', ...
                'kind',            'screening_result', ...
                'isGradable',      true, ...
                'colorState',      triage.colorState, ...
                'triageLabel',     triage.label, ...
                'gradeIndex',      pred.gradeIndex, ...
                'gradeName',       pred.gradeName, ...
                'modelName',       pred.modelName, ...
                'confidence',      pred.confidence, ...
                'probabilities',   pred.probabilities, ...
                'reviewReasons',   {triage.reviewReasons}, ...
                'originalUri',     origUri, ...
                'gradcamLayerUri', camLayer, ...
                'gradcamLabel',    camOut.methodLabel, ...
                'limeLayerUri',    limeLayer, ...
                'limeLabel',       limeOut.methodLabel, ...
                'lesionLayerUri',  lesLayer, ...
                'adviceByLang',    triage.advice, ...
                'voiceDataUri',    voiceInfo.dataUri);

            app.pushToHtml(outStruct);
        end

        function rec = buildCampRecord(app, payload)
            m = app.LastRun.patientMeta;
            rec.patientId        = m.patientId;
            rec.age              = m.age;
            rec.diabetesYears    = m.diabetesYears;
            rec.qualityStatus    = app.LastRun.quality.status;
            rec.gradeIndex       = app.LastRun.pred.gradeIndex;
            rec.gradeName        = app.LastRun.pred.gradeName;
            rec.confidence       = app.LastRun.pred.confidence;
            rec.triageTier       = app.LastRun.triage.tier;
            rec.clinicianStatus  = payload.clinicianStatus;
            rec.clinicianComment = payload.clinicianComment;
        end

        function rep = buildReportStruct(app, payload)
            m = app.LastRun.patientMeta;
            rep.patientId        = m.patientId;
            rep.age              = m.age;
            rep.diabetesYears    = m.diabetesYears;
            rep.quality          = app.LastRun.quality;
            rep.pred             = app.LastRun.pred;
            rep.triage           = app.LastRun.triage;
            rep.originalRGB      = app.LastRun.prep.enhancedRGB;
            rep.clinicianStatus  = payload.clinicianStatus;
            rep.clinicianComment = payload.clinicianComment;

            switch char(string(payload.overlayMode))
                case 'lime'
                    rep.overlayRGB   = app.LastRun.limeOut.overlayRGB;
                    rep.overlayLabel = app.LastRun.limeOut.methodLabel;
                case 'lesions'
                    rep.overlayRGB   = app.LastRun.lesions.overlayRGB;
                    rep.overlayLabel = 'Candidate Lesions Overlay';
                otherwise
                    rep.overlayRGB   = app.LastRun.camOut.overlayRGB;
                    rep.overlayLabel = app.LastRun.camOut.methodLabel;
            end
        end

        function sendCampSummary(app)
            sumOut = campLogManager('summary', fullfile(app.RootDir, 'camp_logs'));
            app.pushToHtml(struct('source', 'matlab', 'kind', 'camp_summary', ...
                'campSummary', app.formatSummaryForJS(sumOut)));
        end

        function jsSum = formatSummaryForJS(~, sumOut)
            jsSum = sumOut;
            if isempty(sumOut.recentRecords)
                jsSum.recentRecords = {};
            else
                jsSum.recentRecords = num2cell(sumOut.recentRecords);
            end
        end

        function pushToHtml(app, st)
            app.HtmlComp.Data = st;
        end

        function createReferableDemoIfMissing(~, outPath)
            demoDir = fileparts(outPath);
            samplePaths = generateDemoFundusSamples(demoDir);
            baseRGB = double(imread(samplePaths{1})) / 255.0;
            [X, Y] = meshgrid(1:512, 1:512);
            ex = ((X - 310).^2 + (Y - 210).^2 <= 7^2) | ((X - 335).^2 + (Y - 225).^2 <= 6^2);
            he = ((X - 240).^2 + (Y - 330).^2 <= 11^2);
            exVals = [0.95, 0.88, 0.35];
            for c = 1:3
                ch = baseRGB(:,:,c); ch(ex) = exVals(c); baseRGB(:,:,c) = ch;
            end
            baseRGB(:,:,1) = baseRGB(:,:,1) .* (~he) + 0.28 * he;
            baseRGB(:,:,2) = baseRGB(:,:,2) .* (~he) + 0.07 * he;
            baseRGB(:,:,3) = baseRGB(:,:,3) .* (~he) + 0.05 * he;
            imwrite(uint8(round(baseRGB * 255)), outPath);
        end
    end
end

% =========================================================================
% Helper Encoders (Base64 PNGs for seamless offline uihtml display)
% =========================================================================

function uri = encodeRGBToPngUri(rgb, alphaMap)
    tmpFile = [tempname '.png'];
    c = onCleanup(@() deleteIfExists(tmpFile));
    u8 = uint8(round(min(max(rgb, 0), 1) * 255));
    if isempty(alphaMap)
        imwrite(u8, tmpFile);
    else
        imwrite(u8, tmpFile, 'Alpha', uint8(round(min(max(alphaMap, 0), 1) * 255)));
    end
    fid = fopen(tmpFile, 'rb');
    bytes = fread(fid, Inf, '*uint8');
    fclose(fid);
    uri = ['data:image/png;base64,' char(matlab.net.base64encode(bytes))];
end

function uri = encodeHeatmapLayerUri(heatmap, paletteName)
    x = linspace(0, 1, 256)';
    if strcmp(paletteName, 'hot')
        cmap = [min(max(2.5*x,0),1), min(max(2.5*(x-0.35),0),1), min(max(3*(x-0.70),0),1)];
    else
        cmap = [min(max(1.5-abs(4*x-3),0),1), min(max(1.5-abs(4*x-2),0),1), min(max(1.5-abs(4*x-1),0),1)];
    end
    idx = min(256, max(1, round(heatmap * 255) + 1));
    rgb = reshape(cmap(idx, :), [size(heatmap, 1), size(heatmap, 2), 3]);
    uri = encodeRGBToPngUri(rgb, heatmap);
end

function uri = encodeLesionLayerUri(lesions)
    [H, W] = size(lesions.exudateMask);
    rgb   = zeros(H, W, 3);
    alpha = zeros(H, W);

    ex = lesions.exudateMask;
    he = lesions.haemorrhageMask;
    ma = lesions.maMask;

    if any(ex(:))
        rgb(:,:,1) = rgb(:,:,1) + 1.00 * ex;
        rgb(:,:,2) = rgb(:,:,2) + 0.86 * ex;
        rgb(:,:,3) = rgb(:,:,3) + 0.15 * ex;
        alpha = max(alpha, 0.90 * double(ex));
    end
    if any(he(:))
        rgb(:,:,1) = rgb(:,:,1) .* (~he) + 0.95 * he;
        rgb(:,:,2) = rgb(:,:,2) .* (~he) + 0.18 * he;
        rgb(:,:,3) = rgb(:,:,3) .* (~he) + 0.22 * he;
        alpha = max(alpha, 0.90 * double(he));
    end
    if any(ma(:))
        rgb(:,:,1) = rgb(:,:,1) .* (~ma) + 0.10 * ma;
        rgb(:,:,2) = rgb(:,:,2) .* (~ma) + 0.92 * ma;
        rgb(:,:,3) = rgb(:,:,3) .* (~ma) + 0.95 * ma;
        alpha = max(alpha, 0.95 * double(ma));
    end

    uri = encodeRGBToPngUri(rgb, alpha);
end

function deleteIfExists(p)
    if exist(p, 'file'), delete(p); end
end
