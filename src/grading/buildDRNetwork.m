function [lgraph, netInfo] = buildDRNetwork(backboneName, classWeights)
% BUILDDRNETWORK  Construct a 5-class transfer-learning CNN for DR grading.
%
%   [lgraph, netInfo] = buildDRNetwork('resnet18', classWeights)
%   [lgraph, netInfo] = buildDRNetwork('efficientnetb0', classWeights)
%
%   Supported backbones (lightweight, student-laptop friendly):
%     - 'resnet18'       (~11.7M params, fast residual network)
%     - 'efficientnetb0' (~5.3M params, high accuracy-to-FLOP ratio)
%   Automatic fallbacks if a MathWorks support package is missing:
%     - Tries 'mobilenetv2' / 'googlenet' if installed, else builds a
%       compact custom 4-stage residual CNN using core Deep Learning Toolbox.
%
%   Output:
%     lgraph  - MATLAB layerGraph ready for trainNetwork()
%     netInfo - Struct with .actualBackbone, .inputSize, .camLayerName

    if nargin < 1 || isempty(backboneName)
        backboneName = 'resnet18';
    end
    if nargin < 2 || isempty(classWeights)
        classWeights = ones(1, 5);
    end

    classNames = {'No_DR', 'Mild', 'Moderate', 'Severe', 'Proliferative'};
    req = lower(char(backboneName));

    % Verify Deep Learning Toolbox availability
    if isempty(which('layerGraph'))
        error('buildDRNetwork:NoDLToolbox', ...
            'Deep Learning Toolbox is required to build CNN architectures.');
    end

    actualBackbone = req;
    baseNet = [];

    try
        switch req
            case 'resnet18'
                baseNet = resnet18;
            case 'efficientnetb0'
                baseNet = efficientnetb0;
            case 'mobilenetv2'
                baseNet = mobilenetv2;
            otherwise
                error('Unknown backbone requested: %s', req);
        end
    catch ME
        warning('buildDRNetwork:PackageMissing', ...
            'Requested "%s" unavailable (%s). Checking alternatives...', req, ME.message);
        % Try lightweight pre-installed alternatives before custom CNN
        if ~strcmp(req, 'mobilenetv2') && ~isempty(which('mobilenetv2'))
            try
                baseNet = mobilenetv2;
                actualBackbone = 'mobilenetv2_fallback';
            catch
                baseNet = [];
            end
        elseif ~isempty(which('googlenet'))
            try
                baseNet = googlenet;
                actualBackbone = 'googlenet_fallback';
            catch
                baseNet = [];
            end
        end
    end

    if ~isempty(baseNet)
        lgraph = layerGraph(baseNet);
        inputSize = baseNet.Layers(1).InputSize(1:2);

        % Identify learnable final FC/conv layer and classification output layer
        [learnableLayer, classLayer] = findLayersToReplace(lgraph);

        numClasses = numel(classNames);
        if isa(learnableLayer, 'nnet.cnn.layer.FullyConnectedLayer')
            newLearnable = fullyConnectedLayer(numClasses, ...
                'Name', 'dr_fc', ...
                'WeightLearnRateFactor', 10, ...
                'BiasLearnRateFactor', 10);
        else
            newLearnable = convolution2dLayer(1, numClasses, ...
                'Name', 'dr_conv_head', ...
                'WeightLearnRateFactor', 10, ...
                'BiasLearnRateFactor', 10);
        end

        newClassLayer = classificationLayer( ...
            'Name', 'dr_output', ...
            'Classes', categorical(classNames), ...
            'ClassWeights', classWeights);

        lgraph = replaceLayer(lgraph, learnableLayer.Name, newLearnable);
        lgraph = replaceLayer(lgraph, classLayer.Name, newClassLayer);

        camLayerName = findLastConvLayerName(lgraph);
    else
        % Pure Deep Learning Toolbox fallback (zero extra support package needed)
        actualBackbone = 'compact_dr_cnn_fallback';
        inputSize = [224, 224];
        lgraph = buildCompactFallbackCNN(inputSize, classNames, classWeights);
        camLayerName = 'conv4_2';
    end

    netInfo.requestedBackbone = req;
    netInfo.actualBackbone    = actualBackbone;
    netInfo.inputSize         = inputSize;
    netInfo.camLayerName      = camLayerName;
    netInfo.classNames        = classNames;
end

% =========================================================================
% Helper Functions
% =========================================================================

function [learnableLayer, classLayer] = findLayersToReplace(lgraph)
    layers = lgraph.Layers;
    classLayer = [];
    for i = numel(layers):-1:1
        if isa(layers(i), 'nnet.cnn.layer.ClassificationOutputLayer')
            classLayer = layers(i);
            break;
        end
    end
    if isempty(classLayer)
        error('findLayersToReplace:NoClassLayer', 'ClassificationOutputLayer not found.');
    end

    % Walk backwards through connections to find preceding FC / 1x1 Conv layer
    conns = lgraph.Connections;
    curName = classLayer.Name;
    learnableLayer = [];
    for step = 1:10
        srcIdx = find(strcmp(conns.Destination, curName), 1);
        if isempty(srcIdx), break; end
        srcName = conns.Source{srcIdx};
        layerObj = layers(strcmp({layers.Name}, srcName));
        if isa(layerObj, 'nnet.cnn.layer.FullyConnectedLayer') || ...
           isa(layerObj, 'nnet.cnn.layer.Convolution2DLayer')
            learnableLayer = layerObj;
            return;
        end
        curName = srcName;
    end
    error('findLayersToReplace:NoLearnable', 'Could not locate final learnable layer.');
end

function convName = findLastConvLayerName(lgraph)
    layers = lgraph.Layers;
    convName = '';
    for i = numel(layers):-1:1
        if isa(layers(i), 'nnet.cnn.layer.Convolution2DLayer') || ...
           isa(layers(i), 'nnet.cnn.layer.GroupedConvolution2DLayer')
            if ~strcmp(layers(i).Name, 'dr_conv_head')
                convName = layers(i).Name;
                return;
            end
        end
    end
end

function lgraph = buildCompactFallbackCNN(inputSize, classNames, classWeights)
    layers = [
        imageInputLayer([inputSize 3], 'Name', 'input', 'Normalization', 'zerocenter')

        convolution2dLayer(3, 32, 'Padding', 'same', 'Name', 'conv1')
        batchNormalizationLayer('Name', 'bn1')
        reluLayer('Name', 'relu1')
        maxPooling2dLayer(2, 'Stride', 2, 'Name', 'pool1')

        convolution2dLayer(3, 64, 'Padding', 'same', 'Name', 'conv2')
        batchNormalizationLayer('Name', 'bn2')
        reluLayer('Name', 'relu2')
        maxPooling2dLayer(2, 'Stride', 2, 'Name', 'pool2')

        convolution2dLayer(3, 128, 'Padding', 'same', 'Name', 'conv3')
        batchNormalizationLayer('Name', 'bn3')
        reluLayer('Name', 'relu3')
        maxPooling2dLayer(2, 'Stride', 2, 'Name', 'pool3')

        convolution2dLayer(3, 256, 'Padding', 'same', 'Name', 'conv4_1')
        batchNormalizationLayer('Name', 'bn4_1')
        reluLayer('Name', 'relu4_1')
        convolution2dLayer(3, 256, 'Padding', 'same', 'Name', 'conv4_2')
        batchNormalizationLayer('Name', 'bn4_2')
        reluLayer('Name', 'relu4_2')

        globalAveragePooling2dLayer('Name', 'gap')
        dropoutLayer(0.35, 'Name', 'drop')
        fullyConnectedLayer(numel(classNames), 'Name', 'dr_fc')
        softmaxLayer('Name', 'prob')
        classificationLayer('Name', 'dr_output', ...
            'Classes', categorical(classNames), 'ClassWeights', classWeights)
    ];
    lgraph = layerGraph(layers);
end
