%% TEST_MOD2_PREPROCESS
% Standalone verification script for Module 2 (Retinal Preprocessing).

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 2 TEST: Retinal Crop, Resize & CLAHE Preprocessing\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

% Ensure demo image exists
demoDir = fullfile(rootDir, 'assets', 'demo_cases');
samplePaths = generateDemoFundusSamples(demoDir);
imgPath = samplePaths{1}; % demo_good_normal.png

% Run quality check then preprocessing
qRes = checkFundusQuality(imgPath);
prep = preprocessFundus(imgPath, [224, 224], qRes);

fprintf('Input image   : %s\n', imgPath);
fprintf('Quality status: %s\n', qRes.status);
fprintf('Crop box      : [rMin=%d, rMax=%d, cMin=%d, cMax=%d]\n', prep.cropBox);
fprintf('Output size   : %dx%dx%d (uint8 range [%d, %d])\n', ...
    size(prep.enhancedUint8, 1), size(prep.enhancedUint8, 2), size(prep.enhancedUint8, 3), ...
    min(prep.enhancedUint8(:)), max(prep.enhancedUint8(:)));

% Verify contrast actually increased inside retinal FOV
fov = prep.fovMask;
origStd = std(prep.resizedRGB(:,:,2) .* double(fov), 0, 'all');
enhStd  = std(prep.enhancedRGB(:,:,2) .* double(fov), 0, 'all');
fprintf('Green-channel contrast (std): Before CLAHE=%.4f -> After CLAHE=%.4f\n', origStd, enhStd);

assert(isequal(size(prep.enhancedUint8), [224, 224, 3]), 'Unexpected output size');
assert(enhStd >= origStd * 0.95, 'CLAHE should preserve or boost contrast');

% Side-by-side comparison plot
figure('Name', 'Module 2 - Preprocessing Comparison', 'Color', [0.97 0.96 0.95], ...
    'Position', [120 140 1100 340]);
titles = {'1. Cropped Original', '2. Resized (224x224)', '3. CLAHE Enhanced RGB', '4. CLAHE Green Channel'};
imgs   = {prep.croppedRGB, prep.resizedRGB, prep.enhancedRGB, repmat(prep.claheGreen, [1 1 3])};
for k = 1:4
    subplot(1, 4, k);
    if ~isempty(which('imshow')), imshow(imgs{k}); else, image(imgs{k}); axis image off; end
    title(titles{k}, 'FontSize', 10);
end

fprintf('\nMODULE 2 VERIFICATION PASSED.\n');
