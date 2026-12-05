function limeOut = computeLIME(prep, pred, gridSize, numSamples, alpha)
% COMPUTELIME  Module 4: LIME local superpixel explanation for retinal DR grading.
%
%   limeOut = computeLIME(prep, pred)
%   limeOut = computeLIME(prep, pred, 10, 60, 0.45)
%
%   Explains the predicted grade by perturbing local retinal regions (grid
%   patches or superpixels), observing how the model's probability for the
%   predicted class changes, and fitting a weighted linear surrogate model.
%   Works with BOTH trained MATLAB CNNs (uses imageLIME if available, else
%   patch-occlusion ridge LIME) and Demo Mode scoring.
%
%   Clinical Caveat:
%     LIME shows regional contribution to model score — NOT confirmed lesions.

    if nargin < 3 || isempty(gridSize),   gridSize   = 8;    end
    if nargin < 4 || isempty(numSamples), numSamples = 50;   end
    if nargin < 5 || isempty(alpha),      alpha      = 0.45; end

    img = prep.enhancedRGB;
    [H, W, ~] = size(img);
    fov = prep.fovMask;

    usedBuiltinLIME = false;
    rawMap = zeros(H, W);

    if pred.isTrainedModel && ~isempty(pred.netObject) && ~isempty(which('imageLIME'))
        try
            net = pred.netObject;
            inSize = net.Layers(1).InputSize(1:2);
            imgIn = prep.enhancedUint8;
            if ~isequal(size(imgIn, 1:2), inSize)
                imgIn = imresize(imgIn, inSize);
            end
            classLabel = categorical(cellstr(strrep(pred.gradeName, ' ', '_')));
            rawMap = imageLIME(net, imgIn, classLabel, 'NumSamples', numSamples);
            if ~isequal(size(rawMap), [H, W])
                rawMap = imresize(rawMap, [H, W], 'bilinear');
            end
            usedBuiltinLIME = true;
        catch ME
            warning('computeLIME:Fallback', 'imageLIME unavailable (%s); running patch LIME.', ME.message);
        end
    end

    if ~usedBuiltinLIME
        % Pure-MATLAB Grid-Patch Occlusion LIME (fast for basic laptops)
        rng(7);
        patchMap = zeros(H, W);
        rEdges = round(linspace(1, H + 1, gridSize + 1));
        cEdges = round(linspace(1, W + 1, gridSize + 1));

        activePatches = [];
        pId = 0;
        for r = 1:gridSize
            for c = 1:gridSize
                pId = pId + 1;
                patchMap(rEdges(r):rEdges(r+1)-1, cEdges(c):cEdges(c+1)-1) = pId;
                subFov = fov(rEdges(r):rEdges(r+1)-1, cEdges(c):cEdges(c+1)-1);
                if mean(subFov(:)) > 0.25
                    activePatches(end+1) = pId; %#ok<AGROW>
                end
            end
        end

        nActive = numel(activePatches);
        if nActive == 0
            limeOut = struct('heatmap', zeros(H,W), 'overlayRGB', img, ...
                'usedBuiltinLIME', false, 'methodLabel', 'LIME', ...
                'disclaimer', 'Model attention only — not confirmed lesions.');
            return;
        end

        % Mean retinal baseline color for occluding turned-off patches
        meanColor = zeros(1, 1, 3);
        for ch = 1:3
            vals = img(:, :, ch);
            meanColor(ch) = mean(vals(fov));
        end
        occludeImg = repmat(meanColor, [H, W, 1]) .* repmat(double(fov), [1, 1, 3]);

        Z = ones(numSamples, nActive);
        y = zeros(numSamples, 1);
        targetClassCol = pred.gradeIndex + 1;

        for s = 1:numSamples
            % Keep ~60% of patches active per sample
            maskRow = rand(1, nActive) > 0.4;
            if s == 1, maskRow(:) = true; end % Include unperturbed sample
            Z(s, :) = double(maskRow);

            keepImgMask = true(H, W);
            offIds = activePatches(~maskRow);
            if ~isempty(offIds)
                keepImgMask = ~ismember(patchMap, offIds);
            end
            keep3 = repmat(double(keepImgMask), [1, 1, 3]);
            pertRGB = keep3 .* img + (1 - keep3) .* occludeImg;

            prepPert = prep;
            prepPert.enhancedRGB   = pertRGB;
            prepPert.enhancedUint8 = uint8(round(pertRGB * 255));
            prepPert.claheGreen    = pertRGB(:, :, 2);

            pRes = predictDRGrade(prepPert, pred.netObject, ~pred.isTrainedModel);
            y(s) = pRes.probabilities(targetClassCol);
        end

        % Exponential proximity kernel weights + Ridge regression: w = (X'WX + lam I)\(X'Wy)
        dists = sqrt(sum((1 - Z).^2, 2)) / sqrt(nActive);
        wSample = exp(-(dists.^2) / (0.4^2));
        X = [ones(numSamples, 1), Z];
        Wmat = diag(wSample);
        lam = 0.5 * eye(nActive + 1);
        lam(1, 1) = 0; % Do not regularize intercept
        beta = (X' * Wmat * X + lam) \ (X' * Wmat * y);
        patchWeights = max(beta(2:end), 0); % Positive support for predicted grade

        for k = 1:nActive
            rawMap(patchMap == activePatches(k)) = patchWeights(k);
        end
        rawMap = gaussianBlur2D(rawMap, 5);
    end

    rawMap = max(double(rawMap), 0) .* double(fov);
    mx = max(rawMap(:));
    heatmap = rawMap / max(mx, eps);

    % Build warm purple-gold-red LIME overlay visually distinct from Grad-CAM
    cmap = hotPalette(256);
    idx = min(256, max(1, round(heatmap * 255) + 1));
    heatRGB = reshape(cmap(idx, :), [H, W, 3]);
    effAlpha = repmat(alpha * heatmap .* double(fov), [1, 1, 3]);
    overlayRGB = ((1 - effAlpha) .* img + effAlpha .* heatRGB) .* repmat(double(fov), [1, 1, 3]);

    limeOut.heatmap         = heatmap;
    limeOut.overlayRGB      = min(max(overlayRGB, 0), 1);
    limeOut.usedBuiltinLIME = usedBuiltinLIME;
    limeOut.methodLabel     = ternary(usedBuiltinLIME, 'LIME (imageLIME)', 'LIME (Patch Surrogate)');
    limeOut.disclaimer      = 'Regional contribution map only — not confirmed clinical lesions.';
end

function cmap = hotPalette(n)
    x = linspace(0, 1, n)';
    r = min(max(2.5 * x, 0), 1);
    g = min(max(2.5 * (x - 0.35), 0), 1);
    b = min(max(3.0 * (x - 0.70), 0), 1);
    cmap = [r, g, b];
end

function out = gaussianBlur2D(img2D, sigma)
    hw = max(1, ceil(2.5 * sigma));
    x = -hw:hw;
    k = exp(-(x.^2) / (2 * sigma^2)); k = k / sum(k);
    out = conv2(k, k', img2D, 'same');
end

function out = ternary(c, a, b)
    if c, out = a; else, out = b; end
end
