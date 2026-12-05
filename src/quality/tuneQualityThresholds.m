function [summaryTable, suggestedCfg] = tuneQualityThresholds(goodDir, badDir, saveToModels)
% TUNEQUALITYTHRESHOLDS  Measure quality metrics on sample images and suggest cutoffs.
%
%   [summaryTable, suggestedCfg] = tuneQualityThresholds(goodDir, badDir)
%   [summaryTable, suggestedCfg] = tuneQualityThresholds(goodDir, badDir, true)
%
%   Use this helper when calibrating Module 1 on your own APTOS 2019, IDRiD,
%   or smartphone camera samples. It computes all focus, illumination, and
%   visibility metrics for images in 'goodDir' (gradable) and 'badDir'
%   (ungradable), prints a comparison table, and derives midpoint thresholds.
%
%   Inputs:
%     goodDir      - Folder containing known good/gradable fundus images
%     badDir       - Folder containing known blurry/dark/bad fundus images
%     saveToModels - (Optional, default false) Save suggestedCfg to
%                    models/quality_thresholds.mat for automatic use.

    if nargin < 3
        saveToModels = false;
    end

    baseCfg = qualityConfig();

    goodFiles = listImageFiles(goodDir);
    badFiles  = listImageFiles(badDir);

    if isempty(goodFiles)
        error('tuneQualityThresholds:NoGoodImages', 'No images found in goodDir: %s', goodDir);
    end

    allFiles  = [goodFiles(:); badFiles(:)];
    trueLabel = [repmat({'GOOD'}, numel(goodFiles), 1); repmat({'BAD'}, numel(badFiles), 1)];

    n = numel(allFiles);
    fileNames      = strings(n, 1);
    predStatus     = strings(n, 1);
    fovAreaRatio   = zeros(n, 1);
    lapVar         = zeros(n, 1);
    tenengrad      = zeros(n, 1);
    meanLum        = zeros(n, 1);
    darkFrac       = zeros(n, 1);
    brightFrac     = zeros(n, 1);
    unevenDrop     = zeros(n, 1);

    for i = 1:n
        res = checkFundusQuality(allFiles{i}, baseCfg);
        [~, nm, ext] = fileparts(allFiles{i});
        fileNames(i)    = string([nm ext]);
        predStatus(i)   = string(res.status);
        fovAreaRatio(i) = res.metrics.fovAreaRatio;
        lapVar(i)       = res.metrics.lapVar;
        tenengrad(i)    = res.metrics.tenengrad;
        meanLum(i)      = res.metrics.meanLum;
        darkFrac(i)     = res.metrics.darkFrac;
        brightFrac(i)   = res.metrics.brightFrac;
        unevenDrop(i)   = res.metrics.unevenDrop;
    end

    summaryTable = table(fileNames, string(trueLabel), predStatus, ...
        fovAreaRatio, lapVar, tenengrad, meanLum, darkFrac, brightFrac, unevenDrop, ...
        'VariableNames', {'File','Expected','GateStatus','FOVRatio','LapVar', ...
        'Tenengrad','MeanLum','DarkFrac','BrightFrac','UnevenDrop'});

    disp('=== Quality Metric Calibration Table ===');
    disp(summaryTable);

    % Compute data-driven suggested thresholds using good-image percentiles
    isGood = strcmp(trueLabel, 'GOOD');
    suggestedCfg = baseCfg;

    if any(isGood)
        goodLap = sort(lapVar(isGood));
        goodTen = sort(tenengrad(isGood));
        goodLum = sort(meanLum(isGood));

        % Set borderline near the 5th percentile of good images, reject at 50% of that
        p05Lap = quantileLocal(goodLap, 0.05);
        p05Ten = quantileLocal(goodTen, 0.05);
        suggestedCfg.minLapVarBorderline = p05Lap * 0.85;
        suggestedCfg.minLapVarReject     = p05Lap * 0.45;
        suggestedCfg.minTenengradBorder  = p05Ten * 0.85;
        suggestedCfg.minTenengradReject  = p05Ten * 0.45;

        p05Lum = quantileLocal(goodLum, 0.05);
        p95Lum = quantileLocal(goodLum, 0.95);
        suggestedCfg.minMeanLumBorder = max(0.12, p05Lum * 0.85);
        suggestedCfg.minMeanLumReject = max(0.08, p05Lum * 0.60);
        suggestedCfg.maxMeanLumBorder = min(0.85, p95Lum * 1.10);
        suggestedCfg.maxMeanLumReject = min(0.92, p95Lum * 1.25);
    end

    if saveToModels
        modelsDir = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'models');
        if ~exist(modelsDir, 'dir')
            mkdir(modelsDir);
        end
        cfg = suggestedCfg; %#ok<NASGU>
        savePath = fullfile(modelsDir, 'quality_thresholds.mat');
        save(savePath, 'cfg');
        fprintf('Saved tuned thresholds to: %s\n', savePath);
    end
end

function files = listImageFiles(folderPath)
    files = {};
    if isempty(folderPath) || ~exist(folderPath, 'dir')
        return;
    end
    exts = {'*.png', '*.jpg', '*.jpeg', '*.tif', '*.tiff', '*.bmp'};
    for k = 1:numel(exts)
        d = dir(fullfile(folderPath, exts{k}));
        for j = 1:numel(d)
            files{end+1} = fullfile(d(j).folder, d(j).name); %#ok<AGROW>
        end
    end
end

function q = quantileLocal(sortedVec, p)
    % Simple linear-interpolated quantile (no Statistics Toolbox required)
    n = numel(sortedVec);
    if n == 1
        q = sortedVec(1);
        return;
    end
    pos = 1 + p * (n - 1);
    lo = floor(pos);
    hi = ceil(pos);
    frac = pos - lo;
    q = sortedVec(lo) * (1 - frac) + sortedVec(hi) * frac;
end
