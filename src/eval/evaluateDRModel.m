function evalRes = evaluateDRModel(yTrue, yPred, yScores, datasetLabel)
% EVALUATEDRMODEL  Compute clinical & ML evaluation metrics for 5-class DR grading.
%
%   evalRes = evaluateDRModel(yTrue, yPred, yScores, 'APTOS-Test')
%   evalRes = evaluateDRModel(yTrue, yPred, yScores, 'IDRiD-External')
%
%   NEVER invents or hard-codes results: computes everything directly from
%   your actual predictions on held-out APTOS test data and IDRiD separately.
%
%   Inputs:
%     yTrue        - Ground truth integer grades 0..4 (N x 1)
%     yPred        - Predicted integer grades 0..4 (N x 1)
%     yScores      - N x 5 softmax probability matrix (optional; pass [] if unavailable)
%     datasetLabel - String label, e.g. 'APTOS_2019_Test' or 'IDRiD_External'
%
%   Metrics returned in 'evalRes':
%     .accuracy             - Overall 5-class accuracy
%     .confusionMatrix      - 5x5 confusion matrix (rows=true, cols=predicted)
%     .perClassTable        - Table with Precision, Recall, F1, Support per grade
%     .qwk                  - Quadratic Weighted Kappa (standard DR agreement)
%     .referableSensitivity - Sensitivity for Referable DR (Grade >= 2)
%     .referableSpecificity - Specificity for Referable DR (Grade >= 2)
%     .referablePrecision   - PPV for Referable DR
%     .referableAUC         - ROC AUC for Referable DR (if yScores provided)

    if nargin < 4 || isempty(datasetLabel)
        datasetLabel = 'Dataset';
    end

    yTrue = double(yTrue(:));
    yPred = double(yPred(:));
    assert(numel(yTrue) == numel(yPred), 'yTrue and yPred must have the same length.');

    N = numel(yTrue);
    K = 5;
    classNames = {'No_DR', 'Mild', 'Moderate', 'Severe', 'Proliferative'};

    % 1. 5x5 Confusion matrix (pure MATLAB, no Statistics Toolbox required)
    confMat = zeros(K, K);
    for i = 1:N
        r = min(max(round(yTrue(i)) + 1, 1), K);
        c = min(max(round(yPred(i)) + 1, 1), K);
        confMat(r, c) = confMat(r, c) + 1;
    end

    % 2. Overall accuracy
    accuracy = sum(diag(confMat)) / max(1, N);

    % 3. Per-class Precision, Recall, F1
    precision = zeros(K, 1);
    recall    = zeros(K, 1);
    f1        = zeros(K, 1);
    support   = sum(confMat, 2);

    for k = 1:K
        tp = confMat(k, k);
        fp = sum(confMat(:, k)) - tp;
        fn = sum(confMat(k, :)) - tp;
        precision(k) = tp / max(1, tp + fp);
        recall(k)    = tp / max(1, tp + fn);
        if (precision(k) + recall(k)) > 0
            f1(k) = 2 * precision(k) * recall(k) / (precision(k) + recall(k));
        end
    end

    perClassTable = table((0:4)', string(classNames)', support, precision, recall, f1, ...
        'VariableNames', {'GradeID', 'ClassName', 'Support', 'Precision', 'Recall', 'F1'});

    % 4. Quadratic Weighted Kappa (QWK)
    % Penalizes predictions far from true grade quadratically: w_ij = (i-j)^2 / (K-1)^2
    [I, J] = ndgrid(1:K, 1:K);
    W = ((I - J).^2) / ((K - 1)^2);
    histTrue = sum(confMat, 2);
    histPred = sum(confMat, 1);
    expectedMat = (histTrue * histPred) / max(1, N);

    denom = sum(sum(W .* expectedMat));
    if denom > 0
        qwk = 1 - sum(sum(W .* confMat)) / denom;
    else
        qwk = 0;
    end

    % 5. Binary Referable DR (Grade >= 2: Moderate, Severe, Proliferative)
    refTrue = (yTrue >= 2);
    refPred = (yPred >= 2);
    TP = sum(refTrue & refPred);
    TN = sum(~refTrue & ~refPred);
    FP = sum(~refTrue & refPred);
    FN = sum(refTrue & ~refPred);

    refSens = TP / max(1, TP + FN);
    refSpec = TN / max(1, TN + FP);
    refPPV  = TP / max(1, TP + FP);

    % Optional AUC for referable DR using sum of P(Moderate..Proliferative)
    refAUC = NaN;
    if nargin >= 3 && ~isempty(yScores) && size(yScores, 2) == 5 && any(refTrue) && any(~refTrue)
        refProb = sum(yScores(:, 3:5), 2);
        refAUC = computeBinaryAUC(refTrue, refProb);
    end

    evalRes.datasetLabel         = char(datasetLabel);
    evalRes.numSamples           = N;
    evalRes.accuracy             = accuracy;
    evalRes.qwk                  = qwk;
    evalRes.confusionMatrix      = confMat;
    evalRes.perClassTable        = perClassTable;
    evalRes.referableSensitivity = refSens;
    evalRes.referableSpecificity = refSpec;
    evalRes.referablePrecision   = refPPV;
    evalRes.referableAUC         = refAUC;

    % Pretty summary printout
    fprintf('\n=== Evaluation Report: %s (N = %d) ===\n', evalRes.datasetLabel, N);
    fprintf('5-Class Accuracy          : %.2f%%\n', 100 * accuracy);
    fprintf('Quadratic Weighted Kappa  : %.4f\n', qwk);
    fprintf('Referable DR Sensitivity  : %.2f%% (TP=%d, FN=%d)\n', 100 * refSens, TP, FN);
    fprintf('Referable DR Specificity  : %.2f%% (TN=%d, FP=%d)\n', 100 * refSpec, TN, FP);
    if ~isnan(refAUC)
        fprintf('Referable DR ROC AUC      : %.4f\n', refAUC);
    end
    disp(perClassTable);
    disp('Confusion Matrix (Rows = True 0..4, Cols = Pred 0..4):');
    disp(array2table(confMat, 'RowNames', classNames, 'VariableNames', classNames));
end

function auc = computeBinaryAUC(yTrueBin, scores)
    [sortedScores, order] = sort(scores(:), 'descend');
    y = yTrueBin(order);
    nPos = sum(y);
    nNeg = sum(~y);
    tpr = [0; cumsum(y) / nPos];
    fpr = [0; cumsum(~y) / nNeg];
    % Handle ties cleanly with trapezoidal rule
    [~, uniqEnd] = unique(sortedScores, 'last');
    uniqEnd = sort(uniqEnd);
    fprU = [0; fpr(uniqEnd + 1)];
    tprU = [0; tpr(uniqEnd + 1)];
    auc = trapz(fprU, tprU);
end
