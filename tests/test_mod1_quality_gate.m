%% TEST_MOD1_QUALITY_GATE
% Standalone verification script for Module 1 (Image Quality Gate).
% Run from the project root (d:\DR_Explainable_Screening) or from tests\.

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 1 TEST: Fundus Image Quality Gate\n');
fprintf('=============================================================\n\n');

% Add source folders to MATLAB path
thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

% 1. Generate offline synthetic demo cases (self-contained, no internet needed)
demoDir = fullfile(rootDir, 'assets', 'demo_cases');
samplePaths = generateDemoFundusSamples(demoDir);
fprintf('Demo images ready in: %s\n\n', demoDir);

% 2. Run Module 1 on every demo image
expectedStatuses = {'PASS', 'BORDERLINE', 'REJECT', 'REJECT', 'REJECT'};
allPassed = true;

figure('Name', 'Module 1 - Quality Gate Verification', 'Color', [0.97 0.96 0.95], ...
    'Position', [80 120 1280 380]);

for i = 1:numel(samplePaths)
    res = checkFundusQuality(samplePaths{i});
    [~, fname, ext] = fileparts(samplePaths{i});

    matched = strcmp(res.status, expectedStatuses{i});
    if ~matched
        allPassed = false;
    end

    fprintf('[%d] %s%s\n', i, fname, ext);
    fprintf('    Status         : %s (Expected: %s) [%s]\n', ...
        res.status, expectedStatuses{i}, ternary(matched, 'OK', 'CHECK'));
    fprintf('    Gradable?      : %d | Needs Review Flag? : %d\n', ...
        res.isGradable, res.needsReviewFlag);
    fprintf('    Metrics        : FOV=%.2f | Center=%.2f | LapVar=%.2e | Ten=%.2e | Lum=%.2f\n', ...
        res.metrics.fovAreaRatio, res.metrics.centerCoverage, ...
        res.metrics.lapVar, res.metrics.tenengrad, res.metrics.meanLum);
    fprintf('    Reason(s)      : %s\n', strjoin(res.reasons, ' | '));
    fprintf('    Recapture Tip  : %s\n\n', res.recaptureAdvice);

    % Visual inspection subplot (works with or without Image Processing Toolbox)
    subplot(1, numel(samplePaths), i);
    imgShow = imread(samplePaths{i});
    if ~isempty(which('imshow'))
        imshow(imgShow);
    else
        image(imgShow);
        axis image off;
    end
    title(sprintf('%s\n%s (Lap=%.1e)', strrep([fname ext], '_', '\_'), ...
        res.status, res.metrics.lapVar), 'FontSize', 9);
end

% 3. Demonstrate threshold calibration helper on good vs bad folders
goodTmp = fullfile(demoDir, '_calib_good');
badTmp  = fullfile(demoDir, '_calib_bad');
if ~exist(goodTmp, 'dir'), mkdir(goodTmp); end
if ~exist(badTmp,  'dir'), mkdir(badTmp);  end
copyfile(samplePaths{1}, fullfile(goodTmp, 'demo_good_normal.png'));
copyfile(samplePaths{3}, fullfile(badTmp,  'demo_bad_blurry.png'));
copyfile(samplePaths{4}, fullfile(badTmp,  'demo_bad_dark.png'));
copyfile(samplePaths{5}, fullfile(badTmp,  'demo_bad_visibility.png'));

[calibTbl, ~] = tuneQualityThresholds(goodTmp, badTmp, false); %#ok<NASGU>

% Clean up temporary calibration folders
rmdir(goodTmp, 's');
rmdir(badTmp, 's');

fprintf('=============================================================\n');
if allPassed
    fprintf('  ALL 5 MODULE 1 DEMO CHECKS MATCHED EXPECTED OUTCOMES.\n');
else
    fprintf('  ONE OR MORE CHECKS DIFFERED - INSPECT METRICS ABOVE.\n');
end
fprintf('=============================================================\n');

function out = ternary(cond, a, b)
    if cond, out = a; else, out = b; end
end
