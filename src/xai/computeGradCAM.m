function camOut = computeGradCAM(prep, pred, alpha)
% COMPUTEGRADCAM  Module 4: Generate Grad-CAM heatmap & retinal overlay.
%
%   camOut = computeGradCAM(prep, pred)
%   camOut = computeGradCAM(prep, pred, 0.45)
%
%   Computes Class Activation Mapping highlighting regions that most
%   influenced the predicted DR grade. Masks out the black border outside
%   the retina so aperture edges never create misleading hotspots.
%
%   Clinical Caveat:
%     Grad-CAM heatmaps show model attention only — NOT confirmed lesions.
%
%   Fallback:
%     Uses MATLAB's gradCAM() when a trained CNN is loaded (R2020b+).
%     In untrained Demo Mode, generates an explicit lesion-salience proxy
%     heatmap so UI overlays can still be demonstrated cleanly.

    if nargin < 3 || isempty(alpha)
        alpha = 0.45;
    end

    img = prep.enhancedRGB;
    [H, W, ~] = size(img);
    fov = prep.fovMask;

    usedTrueGradCAM = false;
    rawMap = zeros(H, W);

    if pred.isTrainedModel && ~isempty(pred.netObject) && ~isempty(which('gradCAM'))
        try
            net = pred.netObject;
            inSize = net.Layers(1).InputSize(1:2);
            imgIn = prep.enhancedUint8;
            if ~isequal(size(imgIn, 1:2), inSize)
                imgIn = imresize(imgIn, inSize);
            end
            classLabel = categorical(cellstr(strrep(pred.gradeName, ' ', '_')));
            camLayer = '';
            if isfield(pred.netInfo, 'camLayerName')
                camLayer = pred.netInfo.camLayerName;
            end
            if ~isempty(camLayer)
                rawMap = gradCAM(net, imgIn, classLabel, 'FeatureLayer', camLayer);
            else
                rawMap = gradCAM(net, imgIn, classLabel);
            end
            if ~isequal(size(rawMap), [H, W])
                rawMap = imresize(rawMap, [H, W], 'bilinear');
            end
            usedTrueGradCAM = true;
        catch ME
            warning('computeGradCAM:Fallback', 'gradCAM failed (%s); using proxy salience.', ME.message);
        end
    end

    if ~usedTrueGradCAM
        % Demo-mode salience proxy (bright exudates + dark haemorrhages inside FOV)
        G = prep.claheGreen;
        medG = gaussianBlur2D(G, 8);
        salience = abs(G - medG);
        % Erode FOV slightly to suppress rim response
        erodedFov = erodeMask(fov, 8);
        rawMap = gaussianBlur2D(salience .* double(erodedFov), 6);
    end

    % Mask to retinal FOV & normalize to [0, 1]
    rawMap = double(rawMap) .* double(fov);
    rawMap = max(rawMap, 0);
    mx = max(rawMap(:));
    if mx > 0
        heatmap = rawMap / mx;
    else
        heatmap = rawMap;
    end

    overlayRGB = blendHeatmapOnRGB(img, heatmap, fov, alpha);

    camOut.heatmap         = heatmap;
    camOut.overlayRGB      = overlayRGB;
    camOut.usedTrueGradCAM = usedTrueGradCAM;
    camOut.methodLabel     = ternary(usedTrueGradCAM, 'Grad-CAM (CNN)', 'Attention Proxy (Demo Mode)');
    camOut.disclaimer      = 'Model attention heatmap only — not confirmed clinical lesions.';
end

function overlay = blendHeatmapOnRGB(baseRGB, heatmap, fov, alpha)
    cmap = jetPalette(256);
    idx = min(256, max(1, round(heatmap * 255) + 1));
    heatRGB = reshape(cmap(idx, :), [size(heatmap, 1), size(heatmap, 2), 3]);

    % Weight alpha by heatmap intensity so cold blue areas remain transparent
    effAlpha = alpha * heatmap .* double(fov);
    effAlpha3 = repmat(effAlpha, [1, 1, 3]);
    overlay = (1 - effAlpha3) .* baseRGB + effAlpha3 .* heatRGB;
    overlay = overlay .* repmat(double(fov), [1, 1, 3]);
    overlay = min(max(overlay, 0), 1);
end

function cmap = jetPalette(n)
    % Pure-MATLAB jet-like colormap (zero toolbox dependency)
    x = linspace(0, 1, n)';
    r = min(max(1.5 - abs(4 * x - 3), 0), 1);
    g = min(max(1.5 - abs(4 * x - 2), 0), 1);
    b = min(max(1.5 - abs(4 * x - 1), 0), 1);
    cmap = [r, g, b];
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

function out = ternary(c, a, b)
    if c, out = a; else, out = b; end
end
