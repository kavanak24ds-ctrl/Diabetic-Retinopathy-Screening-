function compTable = runSeparateEvaluations(aptosTestTbl, idridCsvPath, idridImgDir, backbones)
% RUNSEPARATEEVALUATIONS  Evaluate trained models separately on APTOS & IDRiD.
%
%   compTable = runSeparateEvaluations(aptosTestTbl, idridCsvPath, idridImgDir, {'resnet18','efficientnetb0'})
%
%   Evaluates each trained backbone separately on:
%     1. Held-out APTOS 2019 test split
%     2. External IDRiD Indian clinical dataset (never mixed into APTOS!)

    if nargin < 4 || isempty(backbones)
        backbones = {'resnet18', 'efficientnetb0'};
    end

    % Load IDRiD grading labels using the same flexible CSV resolver
    [~, ~, ~, ~, ~] = deal([]); %#ok<ASGLU>
    idridTbl = loadIDRiDTable(idridCsvPath, idridImgDir);

    rows = {};
    for b = 1:numel(backbones)
        bk = backbones{b};
        % 1. APTOS held-out test set
        [yT_A, yP_A, sA] = inferDataset(aptosTestTbl, bk);
        resA = evaluateDRModel(yT_A, yP_A, sA, sprintf('%s_APTOS_Test', bk));
        rows(end+1, :) = {string(bk), "APTOS_Test", resA.numSamples, ...
            resA.accuracy, resA.qwk, resA.referableSensitivity, ...
            resA.referableSpecificity, resA.referableAUC}; %#ok<AGROW>

        % 2. IDRiD external Indian dataset
        [yT_I, yP_I, sI] = inferDataset(idridTbl, bk);
        resI = evaluateDRModel(yT_I, yP_I, sI, sprintf('%s_IDRiD_External', bk));
        rows(end+1, :) = {string(bk), "IDRiD_External", resI.numSamples, ...
            resI.accuracy, resI.qwk, resI.referableSensitivity, ...
            resI.referableSpecificity, resI.referableAUC}; %#ok<AGROW>
    end

    compTable = cell2table(rows, 'VariableNames', ...
        {'Backbone','Dataset','N','Accuracy','QWK','RefSensitivity','RefSpecificity','RefAUC'});
    disp('=== Model Comparison (APTOS Test vs IDRiD External) ===');
    disp(compTable);
end

function tbl = loadIDRiDTable(csvPath, imgDir)
    rawTbl = readtable(csvPath, 'TextType', 'string', 'VariableNamingRule', 'preserve');
    vNames = rawTbl.Properties.VariableNames;
    idCol  = vNames{find(contains(lower(vNames), 'image'), 1)};
    lblCol = vNames{find(contains(lower(vNames), 'grade') | contains(lower(vNames), 'retinopathy'), 1)};

    ids = strtrim(string(rawTbl.(idCol)));
    y   = double(rawTbl.(lblCol));
    paths = strings(numel(ids), 1);
    keep  = true(numel(ids), 1);
    exts  = {'', '.jpg', '.png', '.tif'};

    for i = 1:numel(ids)
        found = "";
        for e = 1:numel(exts)
            cand = fullfile(imgDir, char(ids(i) + exts{e}));
            if exist(cand, 'file'), found = string(cand); break; end
        end
        if found == "", keep(i) = false; else, paths(i) = found; end
    end
    tbl = table(paths(keep), y(keep), 'VariableNames', {'FilePath', 'GradeNum'});
end

function [yTrue, yPred, yScores] = inferDataset(tbl, backbone)
    n = height(tbl);
    yTrue   = tbl.GradeNum;
    yPred   = zeros(n, 1);
    yScores = zeros(n, 5);
    for i = 1:n
        prep = preprocessFundus(tbl.FilePath(i), [224, 224]);
        p = predictDRGrade(prep, backbone, false);
        yPred(i)      = p.gradeIndex;
        yScores(i, :) = p.probabilities;
    end
end
