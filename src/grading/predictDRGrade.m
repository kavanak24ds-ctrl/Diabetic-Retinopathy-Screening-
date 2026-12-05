function pred = predictDRGrade(prep, backboneOrNet, allowDemoMock)
% PREDICTDRGRADE  Predict 5-class ICDR DR grade & confidence from preprocessed fundus.
%
%   pred = predictDRGrade(prep)
%   pred = predictDRGrade(prep, 'resnet18', true)
%
%   Inputs:
%     prep           - Struct returned by Module 2 preprocessFundus()
%     backboneOrNet  - 'resnet18' | 'efficientnetb0' | loaded network object
%     allowDemoMock  - (Default false) When true AND no trained .mat model
%                      exists yet, runs an explicit, clearly labeled
%                      demo-only heuristic scorer so the UI workflow can be
%                      demonstrated before training on APTOS 2019.
%
%   Output struct 'pred':
%     .gradeIndex     - Integer 0..4 (ICDR scale)
%     .gradeName      - 'No DR' | 'Mild' | 'Moderate' | 'Severe' | 'Proliferative'
%     .probabilities  - 1x5 double summing to 1.0
%     .confidence     - Max softmax probability (0..1)
%     .top2Margin     - Difference between top-1 and top-2 probabilities
%     .modelName      - Name of backbone used
%     .isTrainedModel - true for real trained CNN, false for demo-only heuristic

    if nargin < 2 || isempty(backboneOrNet)
        backboneOrNet = 'resnet18';
    end
    if nargin < 3
        allowDemoMock = false;
    end

    gradeLabels = {'No DR', 'Mild', 'Moderate', 'Severe', 'Proliferative'};
    net = [];
    netInfo = struct('actualBackbone', 'unknown', 'camLayerName', '');

    if ischar(backboneOrNet) || isstring(backboneOrNet)
        modelName = lower(char(backboneOrNet));
        modelFile = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'models', ...
            sprintf('dr_%s.mat', modelName));
        if exist(modelFile, 'file')
            loaded = load(modelFile, 'trainedNet', 'netInfo');
            net = loaded.trainedNet;
            if isfield(loaded, 'netInfo'), netInfo = loaded.netInfo; end
        end
    else
        net = backboneOrNet;
        modelName = 'custom_loaded_net';
        netInfo.actualBackbone = modelName;
    end

    if ~isempty(net)
        inSize = net.Layers(1).InputSize(1:2);
        imgIn = prep.enhancedUint8;
        if ~isequal(size(imgIn, 1:2), inSize)
            if ~isempty(which('imresize'))
                imgIn = imresize(imgIn, inSize);
            else
                error('predictDRGrade:SizeMismatch', 'Input size must match %dx%d.', inSize(1), inSize(2));
            end
        end

        [~, scores] = classify(net, imgIn);
        probs = double(scores(:))';
        probs = probs / max(sum(probs), eps);
        isTrained = true;
    elseif allowDemoMock
        % EXPLICIT DEMO-ONLY FALLBACK (used ONLY when no .mat CNN is trained yet).
        % Computes deterministic probabilities from image bright/dark lesion cues
        % so the UI, XAI, triage, and PDF pipeline can be tested end-to-end.
        probs = computeDemoHeuristicProbs(prep);
        modelName = [modelName ' (UNTRAINED DEMO MODE)'];
        isTrained = false;
    else
        error('predictDRGrade:ModelNotFound', ...
            ['Trained model not found at models/dr_%s.mat.\n' ...
             'Train on APTOS 2019 using trainDRModel() or pass allowDemoMock=true for UI testing.'], ...
            modelName);
    end

    [sortedProbs, order] = sort(probs, 'descend');
    bestIdx = order(1);

    pred.gradeIndex     = bestIdx - 1; % 0..4
    pred.gradeName      = gradeLabels{bestIdx};
    pred.gradeLabels    = gradeLabels;
    pred.probabilities  = probs;
    pred.confidence     = sortedProbs(1);
    pred.top2Margin     = sortedProbs(1) - sortedProbs(2);
    pred.modelName      = modelName;
    pred.netInfo        = netInfo;
    pred.netObject      = net;
    pred.isTrainedModel = isTrained;
end

function probs = computeDemoHeuristicProbs(prep)
    % Deterministic demo scorer based on bright/dark anomalies inside FOV
    G = prep.claheGreen;
    R = prep.enhancedRGB(:, :, 1);
    fov = prep.fovMask;
    if nnz(fov) < 50
        probs = [0.70, 0.15, 0.08, 0.04, 0.03];
        return;
    end

    % Approximate bright candidate spots & dark spots (excluding rough OD region)
    medG = medfiltOrBlur(G, 9);
    darkSpotFrac   = mean((medG(fov) - G(fov)) > 0.16);
    brightSpotFrac = mean((G(fov) - medG(fov)) > 0.19 & R(fov) > 0.65);

    severityScore = 18 * darkSpotFrac + 22 * brightSpotFrac;
    centers = [0.05, 0.28, 0.60, 0.95, 1.35];
    raw = exp(-((severityScore - centers).^2) / 0.12);
    probs = raw / sum(raw);
end

function out = medfiltOrBlur(img2D, halfW)
    x = -halfW:halfW;
    k = exp(-(x.^2) / (2 * (halfW/2)^2));
    k = k / sum(k);
    out = conv2(k, k', img2D, 'same');
end
