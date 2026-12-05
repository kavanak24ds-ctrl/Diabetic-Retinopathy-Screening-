function samplePaths = generateDemoFundusSamples(outputDir)
% GENERATEDEMOFUNDUSSAMPLES  Create offline synthetic fundus demo images.
%
%   samplePaths = generateDemoFundusSamples(outputDir)
%
%   Generates 5 self-contained 512x512 RGB retinal fundus sample images so
%   Module 1 (and the Demo Mode later) run completely offline even before
%   APTOS 2019 / IDRiD datasets are placed in data/.
%
%   Generated files:
%     1. demo_good_normal.png       - Sharp, well-lit retinal disc (PASS)
%     2. demo_borderline_dim.png    - Mild haze & dim lighting (BORDERLINE)
%     3. demo_bad_blurry.png        - Out-of-focus / motion blur (REJECT)
%     4. demo_bad_dark.png          - Underexposed + shadow (REJECT)
%     5. demo_bad_visibility.png    - Off-center, clipped FOV + glare (REJECT)

    if nargin < 1 || isempty(outputDir)
        outputDir = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'assets', 'demo_cases');
    end
    if ~exist(outputDir, 'dir')
        mkdir(outputDir);
    end

    rng(42); % Deterministic output for repeatable tests and demos
    N = 512;

    % --- Build baseline sharp synthetic fundus image ---
    goodImg = makeSyntheticRetina(N, N/2, N/2, 225, true);

    % 1. Good quality image
    p1 = fullfile(outputDir, 'demo_good_normal.png');
    imwrite(uint8(round(goodImg * 255)), p1);

    % 2. Borderline image (dim illumination + mild defocus haze)
    blurredSoft = gaussianBlurRGB(goodImg, 2.5);
    borderImg = (0.45 * goodImg + 0.55 * blurredSoft) * 0.43;
    p2 = fullfile(outputDir, 'demo_borderline_dim.png');
    imwrite(uint8(round(min(max(borderImg, 0), 1) * 255)), p2);

    % 3. Bad quality: Severe blur (out-of-focus capture)
    blurryImg = gaussianBlurRGB(goodImg, 6.0);
    p3 = fullfile(outputDir, 'demo_bad_blurry.png');
    imwrite(uint8(round(min(max(blurryImg, 0), 1) * 255)), p3);

    % 4. Bad quality: Poor illumination (underexposed + uneven shadow)
    [xx, ~] = meshgrid(linspace(0.08, 0.28, N), 1:N);
    darkImg = goodImg .* repmat(xx, [1, 1, 3]);
    p4 = fullfile(outputDir, 'demo_bad_dark.png');
    imwrite(uint8(round(min(max(darkImg, 0), 1) * 255)), p4);

    % 5. Bad quality: Poor retinal visibility (off-center clipped + flash glare)
    visImg = makeSyntheticRetina(N, 420, 405, 130, false);
    [X, Y] = meshgrid(1:N, 1:N);
    glare = exp(-((X - 380).^2 + (Y - 375).^2) / (2 * 28^2));
    visImg = min(1, visImg + 0.85 * repmat(glare, [1, 1, 3]));
    p5 = fullfile(outputDir, 'demo_bad_visibility.png');
    imwrite(uint8(round(visImg * 255)), p5);

    samplePaths = {p1, p2, p3, p4, p5};
end

% =========================================================================
% Local Helpers
% =========================================================================

function img = makeSyntheticRetina(N, cx, cy, rad, addTexture)
    [X, Y] = meshgrid(1:N, 1:N);
    dist2 = (X - cx).^2 + (Y - cy).^2;
    fov = dist2 <= rad^2;

    % Smooth limb darkening from retina center to edge
    normR = sqrt(dist2) / max(1, rad);
    shading = max(0, 1 - 0.35 * (normR.^2));

    R = 0.76 * shading;
    G = 0.40 * shading;
    B = 0.16 * shading;

    % Optic disc (nasal bright yellow-orange circular region)
    odX = cx - 0.38 * rad;
    odY = cy - 0.04 * rad;
    odMap = exp(-((X - odX).^2 + (Y - odY).^2) / (2 * (0.11 * rad)^2));
    R = R + 0.22 * odMap;
    G = G + 0.34 * odMap;
    B = B + 0.22 * odMap;

    % Macula / fovea (darker central avascular zone)
    macX = cx + 0.14 * rad;
    macY = cy + 0.03 * rad;
    macMap = exp(-((X - macX).^2 + (Y - macY).^2) / (2 * (0.14 * rad)^2));
    R = R - 0.10 * macMap;
    G = G - 0.11 * macMap;
    B = B - 0.04 * macMap;

    % Branching vascular arcades originating near the optic disc
    vesselMask = zeros(N, N);
    angles = [-2.5, -1.9, -1.1, -0.5, 0.45, 1.15, 1.85, 2.55];
    t = linspace(0, rad * 1.15, 450);
    for aIdx = 1:numel(angles)
        ang = angles(aIdx);
        for s = 1:numel(t)
            rStep = t(s);
            curve = 0.18 * sin(rStep / (0.28 * rad) + aIdx);
            vx = round(odX + rStep * cos(ang + curve));
            vy = round(odY + rStep * sin(ang + curve));
            width = max(1, round(2.5 * (1 - rStep / (1.3 * rad))));
            if vx > width && vx <= N - width && vy > width && vy <= N - width
                vesselMask(vy-width:vy+width, vx-width:vx+width) = 1;
            end
        end
    end
    vesselMask = gaussianBlur2D(vesselMask, 0.8);
    R = R - 0.16 * vesselMask;
    G = G - 0.24 * vesselMask;
    B = B - 0.06 * vesselMask;

    % Subtle microvascular / retina texture
    if addTexture
        tex = 0.014 * randn(N, N);
        R = R + 0.8 * tex;
        G = G + 1.0 * tex;
        B = B + 0.5 * tex;
    end

    img = cat(3, R, G, B);
    img = img .* repmat(double(fov), [1, 1, 3]);
    img = min(max(img, 0), 1);
end

function out = gaussianBlurRGB(img, sigma)
    out = zeros(size(img));
    for c = 1:size(img, 3)
        out(:, :, c) = gaussianBlur2D(img(:, :, c), sigma);
    end
end

function blurred = gaussianBlur2D(img2D, sigma)
    hw = max(1, ceil(2.5 * sigma));
    x = -hw:hw;
    k = exp(-(x.^2) / (2 * sigma^2));
    k = k / sum(k);
    blurred = conv2(k, k', img2D, 'same');
end
