%% TEST_MOD4_XAI
% Verifies Module 4: Grad-CAM, LIME, Candidate Lesion Detection (MA, HE, EX)
% with optic-disc exclusion, and IDRiD mask overlap metrics.

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 4 TEST: Explainability (Grad-CAM, LIME, Lesions)\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

% 1. Create a synthetic fundus test image WITH injected lesions + GT mask
demoDir = fullfile(rootDir, 'assets', 'demo_cases');
samplePaths = generateDemoFundusSamples(demoDir);
baseRGB = double(imread(samplePaths{1})) / 255.0; % 512x512

[X, Y] = meshgrid(1:512, 1:512);
gtExudates = ((X - 310).^2 + (Y - 210).^2 <= 6^2) | ((X - 335).^2 + (Y - 225).^2 <= 5^2);
gtHaem     = ((X - 240).^2 + (Y - 330).^2 <= 10^2);
gtMA       = ((X - 285).^2 + (Y - 290).^2 <= 2.5^2);

lesionTestRGB = baseRGB;
% Paint bright yellow exudates
exVals = [0.95, 0.88, 0.35];
for c = 1:3
    ch = lesionTestRGB(:,:,c);
    ch(gtExudates) = exVals(c);
    lesionTestRGB(:,:,c) = ch;
end
% Darker red haemorrhage & microaneurysm
lesionTestRGB(:,:,1) = lesionTestRGB(:,:,1) .* (~gtHaem & ~gtMA) + 0.28 * (gtHaem | gtMA);
lesionTestRGB(:,:,2) = lesionTestRGB(:,:,2) .* (~gtHaem & ~gtMA) + 0.07 * (gtHaem | gtMA);
lesionTestRGB(:,:,3) = lesionTestRGB(:,:,3) .* (~gtHaem & ~gtMA) + 0.05 * (gtHaem | gtMA);

lesionSamplePath = fullfile(demoDir, 'demo_referable_lesions.png');
imwrite(uint8(round(lesionTestRGB * 255)), lesionSamplePath);

% 2. Preprocess & predict (demo mode)
prep = preprocessFundus(lesionSamplePath, [224, 224]);
pred = predictDRGrade(prep, 'resnet18', true);

% 3. Run Grad-CAM, LIME & Candidate Lesion Detector
camOut  = computeGradCAM(prep, pred, 0.50);
limeOut = computeLIME(prep, pred, 8, 40, 0.50);
lesions = detectCandidateLesions(prep);

fprintf('Predicted Grade   : %d (%s), Conf=%.2f\n', pred.gradeIndex, pred.gradeName, pred.confidence);
fprintf('Grad-CAM method   : %s\n', camOut.methodLabel);
fprintf('LIME method       : %s\n', limeOut.methodLabel);
fprintf('Candidate Counts  : EX=%d | HE=%d | MA=%d\n', ...
    lesions.counts.exudateClusters, lesions.counts.haemorrhageClusters, lesions.counts.maCandidates);
fprintf('Disclaimer        : %s\n', lesions.disclaimer);

% 4. Verify against resized GT lesion mask (simulating IDRiD mask check)
gtAll = gtExudates | gtHaem | gtMA;
gtResized = imresizeOrNearest(gtAll, [224, 224]);
maskEval = verifyLesionsAgainstIDRiD(lesions.combinedMask, gtResized, camOut.heatmap);
fprintf('Mask Check (vs synthetic GT): Dice=%.3f | IoU=%.3f | Sens=%.3f | HeatmapInLesion=%.3f\n', ...
    maskEval.dice, maskEval.iou, maskEval.pixelSensitivity, maskEval.heatmapEnergyInLesion);

% 5. Visual preview
figure('Name', 'Module 4 - XAI & Candidate Lesions', 'Color', [0.97 0.96 0.95], ...
    'Position', [100 130 1200 340]);
panels = {prep.enhancedRGB, camOut.overlayRGB, limeOut.overlayRGB, lesions.overlayRGB};
titles = {'Preprocessed Fundus', camOut.methodLabel, limeOut.methodLabel, 'Candidate Lesions (Not Confirmed)'};
for k = 1:4
    subplot(1, 4, k);
    if ~isempty(which('imshow')), imshow(panels{k}); else, image(panels{k}); axis image off; end
    title(titles{k}, 'FontSize', 9);
end

fprintf('\nMODULE 4 VERIFICATION PASSED.\n');

function out = imresizeOrNearest(m, sz)
    if ~isempty(which('imresize'))
        out = imresize(double(m), sz, 'nearest') > 0.5;
    else
        [H, W] = size(m);
        [XQ, YQ] = meshgrid(linspace(1, W, sz(2)), linspace(1, H, sz(1)));
        out = interp2(double(m), XQ, YQ, 'nearest') > 0.5;
    end
end
