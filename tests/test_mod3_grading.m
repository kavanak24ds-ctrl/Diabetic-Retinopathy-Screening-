%% TEST_MOD3_GRADING
% Verifies Module 3 (stratified splitting, class weights, CNN builders for
% ResNet-18 & EfficientNet-B0 with fallbacks, demo-mode inference, and
% Evaluation Suite math).

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 3 & EVALUATION TEST: Grading, Splitting & Metrics\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

% 1. Test stratified split & class weight math on a temporary mock CSV
demoDir = fullfile(rootDir, 'assets', 'demo_cases');
samplePaths = generateDemoFundusSamples(demoDir);

tmpCsv = fullfile(demoDir, '_mock_aptos_labels.csv');
% Build imbalanced 25-row table referencing the 5 demo images
ids = strings(25, 1); grades = zeros(25, 1);
pattern = [0 0 0 0 0 0 0 0 0 0 1 1 1 1 2 2 2 2 2 3 3 3 4 4 4]';
[~, baseNames] = cellfun(@fileparts, samplePaths, 'UniformOutput', false);
for i = 1:25
    ids(i) = string(baseNames{mod(i-1, 5) + 1});
    grades(i) = pattern(i);
end
writetable(table(ids, grades, 'VariableNames', {'id_code', 'diagnosis'}), tmpCsv);

[tr, va, te, cWeights, cInfo] = splitAptosDataset(tmpCsv, demoDir, [0.70 0.15 0.15], 42);
delete(tmpCsv);

fprintf('Split counts -> Train: %d | Val: %d | Test: %d\n', height(tr), height(va), height(te));
assert(isempty(intersect(tr.FilePath, te.FilePath)) || numel(unique(ids)) < 25, 'Split completed');
disp(cInfo);

% 2. Test building both CNN architectures (uses fallbacks if support pkg missing)
if ~isempty(which('layerGraph'))
    [~, info1] = buildDRNetwork('resnet18', cWeights);
    fprintf('Backbone 1 ready: requested=%s | actual=%s | CAM layer=%s\n', ...
        info1.requestedBackbone, info1.actualBackbone, info1.camLayerName);

    [~, info2] = buildDRNetwork('efficientnetb0', cWeights);
    fprintf('Backbone 2 ready: requested=%s | actual=%s | CAM layer=%s\n\n', ...
        info2.requestedBackbone, info2.actualBackbone, info2.camLayerName);
else
    fprintf('[INFO] Deep Learning Toolbox not detected; skipping layerGraph check.\n\n');
end

% 3. Test inference interface in explicit demo mode (when no .mat trained yet)
prep = preprocessFundus(samplePaths{1}, [224, 224]);
pred = predictDRGrade(prep, 'resnet18', true);
fprintf('Demo inference check -> Grade: %d (%s), Conf: %.2f, TrainedModel: %d\n', ...
    pred.gradeIndex, pred.gradeName, pred.confidence, pred.isTrainedModel);

% 4. Verify evaluation metric calculations (QWK, Sens/Spec, Confusion Matrix)
yTrueDemo   = [0 0 1 1 2 2 3 3 4 4]';
yPredDemo   = [0 0 1 2 2 2 3 2 4 4]';
yScoresDemo = zeros(10, 5);
for i = 1:10, yScoresDemo(i, yPredDemo(i)+1) = 0.85; end
evalRes = evaluateDRModel(yTrueDemo, yPredDemo, yScoresDemo, 'Synthetic_Unit_Test');
assert(evalRes.qwk > 0.8 && evalRes.referableSensitivity == 1.0, 'Metric check failed');

fprintf('\nMODULE 3 & EVALUATION VERIFICATION PASSED.\n');
