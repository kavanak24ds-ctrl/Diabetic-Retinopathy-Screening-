function prep = preprocessFundus(imgInput, targetSize, qualityRes)
% PREPROCESSFUNDUS  Module 2: Retina FOV crop, aspect-preserving resize & CLAHE.
%
%   prep = preprocessFundus(imgInput)
%   prep = preprocessFundus(imgInput, targetSize, qualityRes)
%
%   Prepares a gradable retinal fundus image for CNN grading and XAI overlays:
%     1. Crops tightly to the retinal Field-of-View (FOV) bounding box to
%        remove useless black camera borders.
%     2. Pads to a square (preserving aspect ratio so the optic disc and
%        vessels are never stretched/distorted) and resizes to targetSize
%        (default [224 224] for ResNet-18 and EfficientNet-B0).
%     3. Applies Contrast Limited Adaptive Histogram Equalization (CLAHE)
%        to the perceptual lightness channel (CIE L*a*b* L*) so microaneurysms,
%        haemorrhages, and exudates stand out without distorting hue.
%     4. Also extracts the CLAHE-enhanced green channel for Module 4 lesion
%        detection.
%
%   Inputs:
%     imgInput   - File path (char/string) OR RGB image matrix
%     targetSize - (Optional) [H W] output size, default [224 224]
%     qualityRes - (Optional) struct from checkFundusQuality (unused except
%                  for optional metadata/logging)
%
%   Output struct 'prep':
%     .croppedRGB     - Tightly cropped original RGB (double [0,1])
%     .resizedRGB     - Square-padded & resized RGB before CLAHE (double [0,1])
%     .enhancedRGB    - Final CLAHE-enhanced RGB ready for CNN (double [0,1])
%     .enhancedUint8  - uint8 version of enhancedRGB for display / CNN input
%     .claheGreen     - CLAHE-enhanced green channel (double [0,1])
%     .fovMask        - Logical FOV mask at targetSize
%     .cropBox        - [rowMin, rowMax, colMin, colMax] in original image
%
%   Viva Note:
%     Why CLAHE in L*a*b* instead of RGB histogram equalization?
%     Equalizing R, G, B independently shifts color balance (turning orange
%     retina bluish/pink). Enhancing only the L* (lightness) channel preserves
%     natural retinal color while boosting local vessel and lesion contrast.

    if nargin < 2 || isempty(targetSize)
        targetSize = [224, 224];
    end
    if numel(targetSize) == 1
        targetSize = [targetSize, targetSize];
    end

    % --- 1. Load & normalize image to double [0, 1] ---
    if ischar(imgInput) || isstring(imgInput)
        raw = imread(char(imgInput));
    else
        raw = imgInput;
    end
    if size(raw, 3) == 1
        raw = repmat(raw, [1, 1, 3]);
    elseif size(raw, 3) > 3
        raw = raw(:, :, 1:3);
    end
    img = toDoubleRGB(raw);
    [H, W, ~] = size(img);

    % --- 2. Detect retinal FOV bounding box and crop black borders ---
    fovFull = max(img, [], 3) > 0.045;
    fovFull = fillMaskHoles(fovFull);

    [rows, cols] = find(fovFull);
    if isempty(rows)
        % Safety fallback: keep whole image if mask is empty
        rMin = 1; rMax = H; cMin = 1; cMax = W;
    else
        % Add a small 2% margin around the retinal circle
        padPx = round(0.02 * min(H, W));
        rMin = max(1, min(rows) - padPx);
        rMax = min(H, max(rows) + padPx);
        cMin = max(1, min(cols) - padPx);
        cMax = min(W, max(cols) + padPx);
    end

    croppedRGB  = img(rMin:rMax, cMin:cMax, :);
    croppedMask = fovFull(rMin:rMax, cMin:cMax);

    % --- 3. Aspect-preserving square pad + resize ---
    [cH, cW, ~] = size(croppedRGB);
    side = max(cH, cW);
    sqRGB  = zeros(side, side, 3);
    sqMask = false(side, side);

    rOff = floor((side - cH) / 2);
    cOff = floor((side - cW) / 2);
    sqRGB(rOff + (1:cH), cOff + (1:cW), :) = croppedRGB;
    sqMask(rOff + (1:cH), cOff + (1:cW))   = croppedMask;

    resizedRGB  = resizeImageRGB(sqRGB, targetSize);
    fovMask     = resizeMask(sqMask, targetSize);

    % Keep background outside FOV strictly black so border artifacts stay zero
    resizedRGB = resizedRGB .* repmat(double(fovMask), [1, 1, 3]);

    % --- 4. Contrast Enhancement (CLAHE on Lightness / Green channel) ---
    enhancedRGB = applyRetinalCLAHE(resizedRGB, fovMask);
    enhancedRGB = enhancedRGB .* repmat(double(fovMask), [1, 1, 3]);
    enhancedRGB = min(max(enhancedRGB, 0), 1);

    claheGreen = applyChannelCLAHE(resizedRGB(:, :, 2), fovMask);
    claheGreen = claheGreen .* double(fovMask);

    % Store outputs
    prep.croppedRGB    = croppedRGB;
    prep.resizedRGB    = resizedRGB;
    prep.enhancedRGB   = enhancedRGB;
    prep.enhancedUint8 = uint8(round(enhancedRGB * 255));
    prep.claheGreen    = claheGreen;
    prep.fovMask       = fovMask;
    prep.cropBox       = [rMin, rMax, cMin, cMax];
    if nargin >= 3
        prep.qualityStatus = qualityRes.status;
    else
        prep.qualityStatus = 'UNCHECKED';
    end
end

% =========================================================================
% Helper Functions (IPT primary, pure-MATLAB fallback if IPT unavailable)
% =========================================================================

function out = applyRetinalCLAHE(rgbImg, fovMask)
    hasIPT = ~isempty(which('adapthisteq')) && ~isempty(which('rgb2lab'));
    if hasIPT
        lab = rgb2lab(rgbImg);
        % L* is in [0, 100]; normalize to [0, 1] for adapthisteq
        Lnorm = min(max(lab(:, :, 1) / 100.0, 0), 1);
        Lclahe = adapthisteq(Lnorm, 'ClipLimit', 0.015, 'NumTiles', [8 8]);
        % Blend 75% CLAHE + 25% original L* to prevent over-amplifying noise
        lab(:, :, 1) = (0.75 * Lclahe + 0.25 * Lnorm) * 100.0;
        out = lab2rgb(lab);
        out = min(max(out, 0), 1);
    else
        % Pure-MATLAB fallback: local contrast normalization on luminance Y
        R = rgbImg(:, :, 1); G = rgbImg(:, :, 2); B = rgbImg(:, :, 3);
        Y = 0.2989 * R + 0.5870 * G + 0.1140 * B;
        Yenh = applyChannelCLAHE(Y, fovMask);
        scale = Yenh ./ max(Y, 1e-3);
        scale = min(max(scale, 0.5), 2.0);
        out = min(max(rgbImg .* repmat(scale, [1, 1, 3]), 0), 1);
    end
end

function enh = applyChannelCLAHE(ch, fovMask)
    if ~isempty(which('adapthisteq'))
        enh = adapthisteq(min(max(ch, 0), 1), 'ClipLimit', 0.015, 'NumTiles', [8 8]);
    else
        % Pure-MATLAB fallback: local unsharp + contrast stretch inside FOV
        hw = 12; x = -hw:hw;
        k = exp(-(x.^2) / (2 * 5^2)); k = k / sum(k);
        localMean = conv2(k, k', ch, 'same');
        detail = ch - localMean;
        enh = min(max(ch + 1.2 * detail, 0), 1);
        if any(fovMask(:))
            vals = enh(fovMask);
            lo = min(vals); hi = max(vals);
            if hi > lo
                enh = (enh - lo) / (hi - lo);
            end
        end
    end
end

function out = toDoubleRGB(img)
    if isa(img, 'double'), out = img;
    elseif isa(img, 'single'), out = double(img);
    elseif isa(img, 'uint8'), out = double(img) / 255.0;
    elseif isa(img, 'uint16'), out = double(img) / 65535.0;
    else
        out = double(img);
        mx = max(out(:));
        if mx > 1, out = out / mx; end
    end
    out = min(max(out, 0), 1);
end

function out = resizeImageRGB(img, targetSize)
    if ~isempty(which('imresize'))
        out = imresize(img, targetSize, 'bilinear');
    else
        [H, W, C] = size(img);
        [XQ, YQ] = meshgrid(linspace(1, W, targetSize(2)), linspace(1, H, targetSize(1)));
        out = zeros(targetSize(1), targetSize(2), C);
        for c = 1:C
            out(:, :, c) = interp2(img(:, :, c), XQ, YQ, 'linear');
        end
    end
    out = min(max(out, 0), 1);
end

function outMask = resizeMask(mask, targetSize)
    if ~isempty(which('imresize'))
        outMask = imresize(double(mask), targetSize, 'nearest') > 0.5;
    else
        [H, W] = size(mask);
        [XQ, YQ] = meshgrid(linspace(1, W, targetSize(2)), linspace(1, H, targetSize(1)));
        outMask = interp2(double(mask), XQ, YQ, 'nearest') > 0.5;
    end
end

function filled = fillMaskHoles(mask)
    if ~isempty(which('imfill'))
        filled = imfill(mask, 'holes');
    else
        m = double(mask);
        leftSeen  = cummax(m, 2) > 0;
        rightSeen = cummax(m(:, end:-1:1), 2) > 0; rightSeen = rightSeen(:, end:-1:1);
        topSeen   = cummax(m, 1) > 0;
        botSeen   = cummax(m(end:-1:1, :), 1) > 0; botSeen = botSeen(end:-1:1, :);
        filled = mask | (leftSeen & rightSeen & topSeen & botSeen);
    end
end
