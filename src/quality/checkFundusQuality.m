function result = checkFundusQuality(imgInput, cfg)
% CHECKFUNDUSQUALITY  Module 1: Image Quality Gate for retinal fundus screening.
%
%   result = checkFundusQuality(imgInput)
%   result = checkFundusQuality(imgInput, cfg)
%
%   Evaluates whether a retinal fundus image is gradable BEFORE passing it
%   to the deep-learning DR grading pipeline. Checks three rural-camp failure
%   modes:
%     1. Poor retinal visibility / field-of-view (cropped, off-center, non-retina)
%     2. Blur / out-of-focus capture (Laplacian variance + Sobel Tenengrad)
%     3. Poor illumination (underexposure, shadows, flash glare, uneven light)
%
%   Inputs:
%     imgInput - File path (char/string) OR RGB image matrix (H x W x 3).
%     cfg      - (Optional) Threshold struct from qualityConfig(). If omitted,
%                loads models/quality_thresholds.mat if present, else defaults.
%
%   Output struct 'result':
%     .status          - 'PASS' | 'BORDERLINE' | 'REJECT'
%     .isGradable      - true for PASS/BORDERLINE, false for REJECT
%     .needsReviewFlag - true if BORDERLINE (forwarded to Module 5 Triage)
%     .reasons         - cell array of plain-language issue descriptions
%     .recaptureAdvice - actionable instruction for the rural health worker
%     .metrics         - struct of raw measurements (blur, illumination, FOV)
%     .fovMask         - logical retinal mask at canonical analysis resolution
%
%   Viva Note:
%     We erode the retinal FOV mask before measuring blur because the sharp
%     circular boundary between the black frame and bright retina creates an
%     artificial high-frequency edge even when the retina itself is blurry.

    % --- 0. Load configuration ---
    if nargin < 2 || isempty(cfg)
        matCfgPath = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'models', 'quality_thresholds.mat');
        if exist(matCfgPath, 'file')
            loaded = load(matCfgPath, 'cfg');
            cfg = loaded.cfg;
        else
            cfg = qualityConfig();
        end
    end

    % --- 1. Load and validate input image ---
    if ischar(imgInput) || isstring(imgInput)
        imgPath = char(imgInput);
        if ~exist(imgPath, 'file')
            error('checkFundusQuality:FileNotFound', 'Image file not found: %s', imgPath);
        end
        rawImg = imread(imgPath);
    else
        rawImg = imgInput;
    end

    if isempty(rawImg) || ndims(rawImg) < 2
        error('checkFundusQuality:InvalidImage', 'Input must be a non-empty 2D or RGB image.');
    end

    % Handle grayscale or RGBA (4-channel PNG) safely
    if size(rawImg, 3) == 1
        rawImg = repmat(rawImg, [1, 1, 3]);
    elseif size(rawImg, 3) > 3
        rawImg = rawImg(:, :, 1:3);
    end

    % Convert to double in [0, 1] without requiring Image Processing Toolbox
    img = toDoubleRGB(rawImg);
    [origH, origW, ~] = size(img);

    % Resize to canonical scale (max dimension = 512 px) so blur thresholds
    % remain consistent across smartphone cameras, APTOS, and IDRiD.
    imgWork = resizeMaxSide(img, cfg.canonicalMaxSide);
    [H, W, ~] = size(imgWork);

    % --- 2. Extract luminance and green channel ---
    % Rec.601 perceptual luminance Y for exposure/illumination checks
    R = imgWork(:, :, 1);
    G = imgWork(:, :, 2);
    B = imgWork(:, :, 3);
    L = 0.2989 * R + 0.5870 * G + 0.1140 * B;

    % --- 3. Segment retinal Field-of-View (FOV) mask ---
    % Any channel above fovIntensityThresh distinguishes retinal tissue from
    % the black circular camera aperture.
    maxChannel = max(imgWork, [], 3);
    rawMask = maxChannel > cfg.fovIntensityThresh;

    % Fill small dark spots inside the retina (macula/lesions)
    fovMask = fillMaskHoles(rawMask);

    % Keep only a clean interior mask by eroding away the aperture rim (~6%).
    % This prevents the sharp black-border ring from inflating blur scores.
    erodeRadius = max(3, round(cfg.erodeFraction * min(H, W)));
    interiorMask = erodeBinaryMask(fovMask, erodeRadius);

    % Fallback if erosion removes everything (very small/fragmented FOV)
    if nnz(interiorMask) < 50
        interiorMask = fovMask;
    end

    % --- 4. Compute Retinal Visibility & Color Validity Metrics ---
    fovAreaRatio = nnz(fovMask) / numel(fovMask);

    % Check coverage inside the central 50%-radius circular zone of the frame
    [xx, yy] = meshgrid(1:W, 1:H);
    cx = (W + 1) / 2;
    cy = (H + 1) / 2;
    centralZone = ((xx - cx).^2 + (yy - cy).^2) <= (0.25 * min(H, W))^2;
    centerCoverage = nnz(fovMask & centralZone) / max(1, nnz(centralZone));

    if nnz(interiorMask) > 0
        meanR = mean(R(interiorMask));
        meanG = mean(G(interiorMask));
        meanB = mean(B(interiorMask));
        retinalRedRatio = meanR / max(meanB, 1e-4);
        % Normalize green channel to a reference 0.35 brightness so mild
        % dimming does not falsely trigger blur or low-structure rejections.
        Gnorm = G * (0.35 / max(meanG, 0.10));
        interiorStd = std(Gnorm(interiorMask));
    else
        retinalRedRatio = 0;
        Gnorm = G;
        interiorStd = 0;
    end

    % --- 5. Compute Focus / Blur Metrics (on normalized Green channel) ---
    % Green channel provides peak contrast for retinal capillaries and exudates
    % because haemoglobin absorbs green wavelengths strongly.
    lapKernel = [0 1 0; 1 -4 1; 0 1 0];
    lapMap = conv2(Gnorm, lapKernel, 'same');

    % Normalized Sobel kernels (divide by 8 so gradient magnitude stays in [0,1])
    sobelX = [-1 0 1; -2 0 2; -1 0 1] / 8;
    sobelY = sobelX';
    gx = conv2(Gnorm, sobelX, 'same');
    gy = conv2(Gnorm, sobelY, 'same');
    gradEnergyMap = gx.^2 + gy.^2;

    if nnz(interiorMask) >= 50
        lapVar = var(lapMap(interiorMask));
        tenengrad = mean(gradEnergyMap(interiorMask));
    else
        lapVar = 0;
        tenengrad = 0;
    end

    % --- 6. Compute Illumination Metrics (on Luminance inside fovMask) ---
    if nnz(fovMask) >= 50
        lumVals = L(fovMask);
        meanLum = mean(lumVals);
        darkFrac = mean(lumVals < cfg.darkPixelCutoff);
        brightFrac = mean(lumVals > cfg.brightPixelCutoff);

        % Smooth luminance heavily to measure macro-scale uneven lighting
        % (e.g., crescent shadow on one side) rather than vessel texture.
        smoothL = gaussianBlur2D(L, 12);
        smoothVals = sort(smoothL(fovMask));
        nVals = numel(smoothVals);
        p10 = smoothVals(max(1, round(0.10 * nVals)));
        p90 = smoothVals(min(nVals, round(0.90 * nVals)));
        unevenDrop = p90 - p10;
    else
        meanLum = 0;
        darkFrac = 1;
        brightFrac = 0;
        unevenDrop = 1;
    end

    % --- 7. Rule-based Quality Decision (PASS / BORDERLINE / REJECT) ---
    rejectReasons = {};
    borderReasons = {};
    adviceList = {};

    % A. Retinal visibility checks
    if fovAreaRatio < cfg.minFovAreaRatio || centerCoverage < cfg.minCenterCoverage
        rejectReasons{end+1} = sprintf('Poor retinal visibility (FOV coverage %.0f%%, center %.0f%%).', ...
            100 * fovAreaRatio, 100 * centerCoverage);
        adviceList{end+1} = 'Center the eye in the lens, move closer until the retina fills the frame, and recapture.';
    elseif fovAreaRatio < cfg.borderlineFovRatio
        borderReasons{end+1} = sprintf('Small retinal field of view (%.0f%% coverage).', 100 * fovAreaRatio);
        adviceList{end+1} = 'Try moving slightly closer to capture a wider retinal field.';
    end

    if nnz(interiorMask) >= 50 && (retinalRedRatio < cfg.minRetinalRedRatio || interiorStd < cfg.minInteriorStdReject)
        rejectReasons{end+1} = 'Retinal structures not clearly visible (possible non-retinal frame, lens obstruction, or severe haze).';
        adviceList{end+1} = 'Verify patient alignment, clean the lens, and ensure the fundus disc is clearly visible.';
    end

    % B. Illumination checks
    if meanLum < cfg.minMeanLumReject || darkFrac > cfg.maxDarkFracReject
        rejectReasons{end+1} = sprintf('Image too dark / underexposed (mean brightness %.2f, %.0f%% dark area).', ...
            meanLum, 100 * darkFrac);
        adviceList{end+1} = 'Increase illumination gently or check pupil dilation, then recapture.';
    elseif meanLum < cfg.minMeanLumBorder || darkFrac > cfg.maxDarkFracBorder
        borderReasons{end+1} = sprintf('Dim illumination (mean brightness %.2f).', meanLum);
        adviceList{end+1} = 'Slightly brighter lighting could improve clarity.';
    end

    if meanLum > cfg.maxMeanLumReject || brightFrac > cfg.maxBrightFracReject
        rejectReasons{end+1} = sprintf('Severe overexposure or flash glare (%.0f%% saturated pixels).', 100 * brightFrac);
        adviceList{end+1} = 'Dim ambient room light and tilt the camera slightly to avoid corneal flash reflection.';
    elseif meanLum > cfg.maxMeanLumBorder || brightFrac > cfg.maxBrightFracBorder
        borderReasons{end+1} = sprintf('Mild glare / bright region detected (%.0f%% bright pixels).', 100 * brightFrac);
    end

    if unevenDrop > cfg.maxUnevenDropReject
        rejectReasons{end+1} = sprintf('Highly uneven illumination across the retina (lighting swing %.2f).', unevenDrop);
        adviceList{end+1} = 'Align camera axis straight with the pupil to remove crescent shadows.';
    elseif unevenDrop > cfg.maxUnevenDropBorder
        borderReasons{end+1} = sprintf('Moderately uneven illumination (lighting swing %.2f).', unevenDrop);
    end

    % C. Blur / Focus checks (only meaningful if enough retinal area exists)
    if fovAreaRatio >= cfg.minFovAreaRatio
        isDefiniteBlur = (lapVar < cfg.minLapVarReject) && (tenengrad < cfg.minTenengradBorder);
        isSoftBlur = (lapVar < cfg.minLapVarBorderline) || (tenengrad < cfg.minTenengradReject);

        if isDefiniteBlur || (tenengrad < cfg.minTenengradReject && lapVar < cfg.minLapVarBorderline)
            rejectReasons{end+1} = sprintf('Image is out of focus / blurry (focus score %.2e).', lapVar);
            adviceList{end+1} = 'Stabilize the camera, tap to focus on retinal vessels, and ask the patient not to blink.';
        elseif isSoftBlur
            borderReasons{end+1} = sprintf('Slightly soft focus (focus score %.2e).', lapVar);
            adviceList{end+1} = 'Hold steady; recapturing sharper image is recommended if time permits.';
        end
    end

    % Combine final status
    if ~isempty(rejectReasons)
        status = 'REJECT';
        isGradable = false;
        needsReviewFlag = true;
        allReasons = [rejectReasons, borderReasons];
    elseif ~isempty(borderReasons)
        status = 'BORDERLINE';
        isGradable = true;
        needsReviewFlag = true;
        allReasons = borderReasons;
    else
        status = 'PASS';
        isGradable = true;
        needsReviewFlag = false;
        allReasons = {'Good focus, balanced illumination, and full retinal visibility.'};
        adviceList = {'Image quality is suitable for AI screening.'};
    end

    % Deduplicate recapture advice into one clean string
    uniqueAdvice = unique(adviceList, 'stable');
    recaptureAdvice = strjoin(uniqueAdvice, ' ');

    % Pack output struct
    result.status          = status;
    result.isGradable      = isGradable;
    result.needsReviewFlag = needsReviewFlag;
    result.reasons         = allReasons;
    result.recaptureAdvice = recaptureAdvice;
    result.fovMask         = fovMask;
    result.metrics = struct( ...
        'origSize',        [origH, origW], ...
        'workSize',        [H, W], ...
        'fovAreaRatio',    fovAreaRatio, ...
        'centerCoverage',  centerCoverage, ...
        'retinalRedRatio', retinalRedRatio, ...
        'interiorStd',     interiorStd, ...
        'lapVar',          lapVar, ...
        'tenengrad',       tenengrad, ...
        'meanLum',         meanLum, ...
        'darkFrac',        darkFrac, ...
        'brightFrac',      brightFrac, ...
        'unevenDrop',      unevenDrop);
end

% =========================================================================
% Local Helper Functions (Base-MATLAB compatible; use IPT when available)
% =========================================================================

function out = toDoubleRGB(img)
    if isa(img, 'double')
        out = img;
    elseif isa(img, 'single')
        out = double(img);
    elseif isa(img, 'uint8')
        out = double(img) / 255.0;
    elseif isa(img, 'uint16')
        out = double(img) / 65535.0;
    else
        out = double(img);
        mx = max(out(:));
        if mx > 1
            out = out / mx;
        end
    end
    out = min(max(out, 0), 1);
end

function out = resizeMaxSide(img, maxSide)
    [H, W, C] = size(img);
    curMax = max(H, W);
    if curMax <= maxSide
        out = img;
        return;
    end
    scale = maxSide / curMax;
    newH = max(16, round(H * scale));
    newW = max(16, round(W * scale));

    if ~isempty(which('imresize'))
        out = imresize(img, [newH, newW], 'bilinear');
    else
        % Pure-MATLAB bilinear interpolation fallback
        xq = linspace(1, W, newW);
        yq = linspace(1, H, newH);
        [XQ, YQ] = meshgrid(xq, yq);
        out = zeros(newH, newW, C);
        for c = 1:C
            out(:, :, c) = interp2(img(:, :, c), XQ, YQ, 'linear');
        end
    end
    out = min(max(out, 0), 1);
end

function filled = fillMaskHoles(mask)
    if ~isempty(which('imfill'))
        filled = imfill(mask, 'holes');
    else
        % Pure-MATLAB fallback: pixels enclosed from all 4 cardinal borders
        m = double(mask);
        leftSeen  = cummax(m, 2) > 0;
        rightSeen = cummax(m(:, end:-1:1), 2) > 0;
        rightSeen = rightSeen(:, end:-1:1);
        topSeen   = cummax(m, 1) > 0;
        botSeen   = cummax(m(end:-1:1, :), 1) > 0;
        botSeen   = botSeen(end:-1:1, :);
        filled = mask | (leftSeen & rightSeen & topSeen & botSeen);
    end
end

function eroded = erodeBinaryMask(mask, radius)
    % Exact binary disk erosion using 2D convolution (zero toolbox dependency)
    [dx, dy] = meshgrid(-radius:radius, -radius:radius);
    disk = double((dx.^2 + dy.^2) <= radius^2);
    convMap = conv2(double(mask), disk, 'same');
    eroded = convMap >= (sum(disk(:)) - 1e-6);
end

function blurred = gaussianBlur2D(img2D, sigma)
    % Separable 2D Gaussian filter using base MATLAB conv2
    halfWidth = max(1, ceil(2.5 * sigma));
    x = -halfWidth:halfWidth;
    k = exp(-(x.^2) / (2 * sigma^2));
    k = k / sum(k);
    blurred = conv2(k, k', img2D, 'same');
end
