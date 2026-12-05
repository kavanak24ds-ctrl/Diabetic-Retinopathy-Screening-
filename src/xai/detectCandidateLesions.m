function lesions = detectCandidateLesions(prep)
% DETECTCANDIDATELESIONS  Module 4: Classical candidate lesion detection on retina.
%
%   lesions = detectCandidateLesions(prep)
%
%   Detects candidate regions for three key Diabetic Retinopathy markers:
%     1. Hard Exudates (EX)   - bright yellow-white deposits (excluding optic disc!)
%     2. Haemorrhages (HE)    - medium/large dark red blotches
%     3. Microaneurysms (MA)  - tiny isolated circular dark red dots
%
%   IMPORTANT CLINICAL DISCLAIMER:
%     These are algorithmic CANDIDATE regions used to cross-check CNN
%     explanations and trigger review flags — NOT confirmed clinical lesions.
%
%   Viva Note:
%     Why exclude the optic disc before detecting hard exudates?
%     The normal optic nerve head is also bright yellow-white. Without
%     optic-disc masking, every healthy retina would falsely report exudates!

    img = prep.enhancedRGB;
    R   = img(:, :, 1);
    G   = prep.claheGreen;
    B   = img(:, :, 3);
    fov = prep.fovMask;
    [H, W] = size(G);

    % Erode FOV to exclude false responses along the circular rim
    interior = erodeMask(fov, max(5, round(0.04 * min(H, W))));

    % --- 1. Estimate & exclude Optic Disc (brightest smooth circular zone) ---
    brightScore = gaussianBlur2D((0.5 * R + 0.5 * G) .* double(interior), 10);
    vals = brightScore(interior);
    opticDiscMask = false(H, W);
    if ~isempty(vals)
        odThresh = quantileLocal(sort(vals), 0.965);
        odCand = (brightScore >= odThresh) & interior;
        opticDiscMask = dilateMask(keepLargestRegion(odCand), max(6, round(0.04 * min(H, W))));
    end
    searchMask = interior & ~opticDiscMask;

    % --- 2. Candidate Hard Exudates (bright sharp yellow-white spots) ---
    % Top-hat style difference: local bright peaks above smooth retinal background
    bgLight = gaussianBlur2D(G, 6);
    exScore = (G - bgLight) .* double(searchMask);
    % Exudates are bright in both R and G and contrast strongly against neighbors
    exMask = (exScore > 0.14) & (R > 0.55) & (G > 0.40) & (B < 0.75) & searchMask;
    exMask = filterRegionsByArea(exMask, 2, 1200);

    % --- 3. Candidate Dark Lesions (Haemorrhages & Microaneurysms) ---
    % Haemoglobin absorbs green light, so blood spots appear dark in G.
    invG = (1 - G) .* double(interior);
    bgDark = gaussianBlur2D(invG, 7);
    darkDetail = max(invG - bgDark, 0) .* double(searchMask);

    % Suppress elongated vessels via directional linear minimum/maximum filter
    vesselSuppressed = suppressLinearVessels(darkDetail);
    darkCand = (vesselSuppressed > 0.11) & searchMask;

    % Split dark candidates into Microaneurysms (tiny, circular) vs Haemorrhages (larger)
    [maMask, heMask] = classifyDarkCandidates(darkCand);

    % Combined mask & annotated overlay
    anyMask = exMask | heMask | maMask;
    overlayRGB = drawLesionOverlay(img, fov, opticDiscMask, exMask, heMask, maMask);

    fovPixels = max(1, nnz(interior));
    lesions.exudateMask       = exMask;
    lesions.haemorrhageMask   = heMask;
    lesions.maMask            = maMask;
    lesions.combinedMask      = anyMask;
    lesions.opticDiscMask     = opticDiscMask;
    lesions.overlayRGB        = overlayRGB;

    lesions.counts = struct( ...
        'exudateClusters',     countRegions(exMask), ...
        'haemorrhageClusters', countRegions(heMask), ...
        'maCandidates',        countRegions(maMask));

    lesions.areaFractions = struct( ...
        'exudateFrac',     nnz(exMask) / fovPixels, ...
        'haemorrhageFrac', nnz(heMask) / fovPixels, ...
        'maFrac',          nnz(maMask) / fovPixels, ...
        'totalLesionFrac', nnz(anyMask) / fovPixels);

    lesions.hasSignificantFindings = (lesions.areaFractions.totalLesionFrac > 0.0025) || ...
        (lesions.counts.exudateClusters + lesions.counts.haemorrhageClusters >= 3) || ...
        (lesions.counts.maCandidates >= 5);

    lesions.disclaimer = 'Candidate algorithmic regions only — NOT confirmed clinical lesions.';
end

% =========================================================================
% Helper Functions (IPT optional; clean pure-MATLAB fallbacks included)
% =========================================================================

function sup = suppressLinearVessels(img2D)
    % Morphological-like directional opening approximation at 4 angles:
    % Elongated vessels survive directional min-along-line; isolated dots do not.
    if ~isempty(which('imopen')) && ~isempty(which('strel'))
        maxLine = zeros(size(img2D));
        for ang = [0, 45, 90, 135]
            se = strel('line', 11, ang);
            opened = imopen(img2D, se);
            maxLine = max(maxLine, opened);
        end
        sup = max(img2D - maxLine, 0);
    else
        % Pure-MATLAB fallback: difference from 9x9 smoothed background
        sup = max(img2D - gaussianBlur2D(img2D, 3.5), 0);
    end
end

function [maMask, heMask] = classifyDarkCandidates(darkCand)
    [H, W] = size(darkCand);
    maMask = false(H, W);
    heMask = false(H, W);

    if ~any(darkCand(:)), return; end

    if ~isempty(which('bwconncomp')) && ~isempty(which('regionprops'))
        cc = bwconncomp(darkCand, 8);
        stats = regionprops(cc, 'Area', 'Perimeter', 'Solidity');
        for i = 1:cc.NumObjects
            a = stats(i).Area;
            p = max(stats(i).Perimeter, 1);
            circ = 4 * pi * a / (p^2);
            if a >= 2 && a <= 24 && circ >= 0.45
                maMask(cc.PixelIdxList{i}) = true;
            elseif a > 24 && a <= 2000 && stats(i).Solidity >= 0.40
                heMask(cc.PixelIdxList{i}) = true;
            end
        end
    else
        % Simple pure-MATLAB size fallback via local box pixel count
        boxCnt = conv2(double(darkCand), ones(7), 'same');
        maMask = darkCand & (boxCnt <= 18);
        heMask = darkCand & (boxCnt > 18);
    end
end

function out = filterRegionsByArea(mask, minA, maxA)
    if ~any(mask(:))
        out = mask; return;
    end
    if ~isempty(which('bwconncomp')) && ~isempty(which('regionprops'))
        cc = bwconncomp(mask, 8);
        stats = regionprops(cc, 'Area');
        out = false(size(mask));
        for i = 1:cc.NumObjects
            if stats(i).Area >= minA && stats(i).Area <= maxA
                out(cc.PixelIdxList{i}) = true;
            end
        end
    else
        out = mask;
    end
end

function n = countRegions(mask)
    if ~any(mask(:)), n = 0; return; end
    if ~isempty(which('bwconncomp'))
        cc = bwconncomp(mask, 8);
        n = cc.NumObjects;
    else
        % Fallback approximate count using peak density
        n = max(1, round(nnz(mask) / 15));
    end
end

function big = keepLargestRegion(mask)
    if ~any(mask(:)), big = mask; return; end
    if ~isempty(which('bwconncomp'))
        cc = bwconncomp(mask, 8);
        [~, idx] = max(cellfun(@numel, cc.PixelIdxList));
        big = false(size(mask));
        big(cc.PixelIdxList{idx}) = true;
    else
        big = mask;
    end
end

function overlay = drawLesionOverlay(img, fov, odMask, exMask, heMask, maMask)
    overlay = img;
    % Subtle cyan ring around excluded optic disc
    odEdge = dilateMask(odMask, 1) & ~odMask;
    overlay = paintMask(overlay, odEdge, [0.45, 0.85, 0.90], 0.65);

    % Candidate lesion colors:
    %   Exudates = Warm Gold/Yellow, Haemorrhages = Crimson Red, MAs = Bright Cyan
    overlay = paintMask(overlay, dilateMask(exMask, 1), [1.00, 0.86, 0.15], 0.85);
    overlay = paintMask(overlay, dilateMask(heMask, 1), [0.95, 0.18, 0.22], 0.85);
    overlay = paintMask(overlay, dilateMask(maMask, 1), [0.10, 0.92, 0.95], 0.90);
    overlay = overlay .* repmat(double(fov), [1, 1, 3]);
end

function img = paintMask(img, mask, colorRGB, opacity)
    if ~any(mask(:)), return; end
    for c = 1:3
        ch = img(:, :, c);
        ch(mask) = (1 - opacity) * ch(mask) + opacity * colorRGB(c);
        img(:, :, c) = ch;
    end
end

function out = gaussianBlur2D(img2D, sigma)
    hw = max(1, ceil(2.5 * sigma));
    x = -hw:hw;
    k = exp(-(x.^2) / (2 * sigma^2)); k = k / sum(k);
    out = conv2(k, k', img2D, 'same');
end

function er = erodeMask(mask, r)
    [dx, dy] = meshgrid(-r:r, -r:r);
    d = double((dx.^2 + dy.^2) <= r^2);
    er = conv2(double(mask), d, 'same') >= (sum(d(:)) - 1e-6);
end

function dl = dilateMask(mask, r)
    [dx, dy] = meshgrid(-r:r, -r:r);
    d = double((dx.^2 + dy.^2) <= r^2);
    dl = conv2(double(mask), d, 'same') > 0;
end

function q = quantileLocal(sortedVec, p)
    n = numel(sortedVec);
    pos = 1 + p * (n - 1);
    lo = floor(pos); hi = ceil(pos);
    q = sortedVec(lo) * (1 - (pos - lo)) + sortedVec(hi) * (pos - lo);
end
