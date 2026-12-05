function cfg = qualityConfig()
% QUALITYCONFIG  Default tunable thresholds for Module 1 (Image Quality Gate).
%
%   cfg = qualityConfig() returns a struct containing all thresholds used by
%   checkFundusQuality.m. Keeping thresholds in one central file makes it
%   easy for the team to tune parameters on APTOS 2019, IDRiD, or rural camp
%   smartphone images without modifying the core algorithm.
%
%   Note: Images are resized internally to a canonical size (maxSide = 512)
%   before measuring blur so thresholds remain consistent across cameras.
%
%   See also: checkFundusQuality, tuneQualityThresholds

    % --- Canonical analysis size (keeps blur metrics resolution-invariant) ---
    cfg.canonicalMaxSide = 512;

    % --- 1. Retinal Field-of-View (FOV) / Visibility thresholds ---
    cfg.fovIntensityThresh = 0.045;  % Pixels above this are part of retinal disc
    cfg.minFovAreaRatio    = 0.22;   % Reject if retina covers < 22% of frame
    cfg.borderlineFovRatio = 0.30;   % Borderline if retina covers < 30% of frame
    cfg.maxFovAreaRatio    = 0.96;   % Warn/check if no dark aperture border (e.g. non-fundus)
    cfg.minCenterCoverage  = 0.45;   % At least 45% of central 50%-radius disc must be visible
    cfg.erodeFraction      = 0.06;   % Erode FOV by 6% of min(H,W) to ignore aperture rim
    cfg.minRetinalRedRatio = 1.05;   % Retina has warm red/orange tone (mean R / mean B >= 1.05)

    % --- 2. Blur / Focus thresholds (measured on interior green channel) ---
    % Laplacian variance & Tenengrad (Sobel gradient energy) at 512px scale.
    % Tune these using tuneQualityThresholds.m on your dataset sample.
    cfg.minLapVarReject     = 1.2e-4; % Below this -> definitively blurry (REJECT)
    cfg.minLapVarBorderline = 2.6e-4; % Between reject & this -> slightly soft (BORDERLINE)
    cfg.minTenengradReject  = 2.2e-4; % Secondary focus check (Sobel/8 gradient energy)
    cfg.minTenengradBorder  = 5.0e-4;

    % --- 3. Illumination thresholds (measured on luminance Y inside FOV) ---
    cfg.minMeanLumReject    = 0.14;   % Too dark / severe underexposure (REJECT)
    cfg.minMeanLumBorder    = 0.20;   % Dim image (BORDERLINE)
    cfg.maxMeanLumReject    = 0.82;   % Washed out / overexposed (REJECT)
    cfg.maxMeanLumBorder    = 0.72;   % Bright / mild washout (BORDERLINE)
    cfg.maxDarkFracReject   = 0.45;   % >45% near-black pixels inside FOV (shadow/crescent)
    cfg.maxDarkFracBorder   = 0.28;   % >28% dark pixels inside FOV (BORDERLINE)
    cfg.maxBrightFracReject = 0.18;   % >18% saturated glare pixels (>0.92 luminance)
    cfg.maxBrightFracBorder = 0.08;   % >8% glare pixels (BORDERLINE)
    cfg.darkPixelCutoff     = 0.08;   % Luminance below this counts as shadow inside FOV
    cfg.brightPixelCutoff   = 0.92;   % Luminance above this counts as glare inside FOV
    cfg.maxUnevenDropReject = 0.42;   % Max P90-P10 smoothed illumination swing (REJECT)
    cfg.maxUnevenDropBorder = 0.30;   % Mild uneven lighting (BORDERLINE)

    % --- 4. Structural contrast inside FOV (catches blank/lens-cap/foggy frames) ---
    cfg.minInteriorStdReject = 0.035; % Green-channel std inside eroded FOV
end
