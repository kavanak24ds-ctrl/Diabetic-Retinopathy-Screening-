function maskEval = verifyLesionsAgainstIDRiD(candMask, gtMask, heatmap)
% VERIFYLESIONSAGAINSTIDRID  Check candidate lesions & Grad-CAM vs IDRiD GT masks.
%
%   maskEval = verifyLesionsAgainstIDRiD(candMask, gtMask, heatmap)
%
%   Quantifies explanation & lesion localization quality (SEPM NFR03):
%     - Dice similarity coefficient
%     - IoU (Intersection over Union / Jaccard)
%     - Pixel-level Sensitivity (Recall) & Precision
%     - Heatmap Energy Overlap (fraction of Grad-CAM energy inside dilated GT)

    cand = logical(candMask);
    gt   = logical(gtMask);

    if ~isequal(size(cand), size(gt))
        if ~isempty(which('imresize'))
            gt = imresize(double(gt), size(cand), 'nearest') > 0.5;
        else
            error('verifyLesionsAgainstIDRiD:SizeMismatch', 'Masks must have identical dimensions.');
        end
    end

    tp = nnz(cand & gt);
    fp = nnz(cand & ~gt);
    fn = nnz(~cand & gt);

    dice = (2 * tp) / max(1, 2 * tp + fp + fn);
    iou  = tp / max(1, tp + fp + fn);
    sens = tp / max(1, tp + fn);
    prec = tp / max(1, tp + fp);

    heatmapEnergyInLesion = NaN;
    if nargin >= 3 && ~isempty(heatmap)
        % Dilate GT by ~6 px to account for coarse Grad-CAM conv spatial resolution
        [dx, dy] = meshgrid(-6:6, -6:6);
        d = double((dx.^2 + dy.^2) <= 36);
        gtDilated = conv2(double(gt), d, 'same') > 0;
        totalEnergy = sum(heatmap(:));
        if totalEnergy > 0
            heatmapEnergyInLesion = sum(heatmap(gtDilated)) / totalEnergy;
        else
            heatmapEnergyInLesion = 0;
        end
    end

    maskEval.dice                  = dice;
    maskEval.iou                   = iou;
    maskEval.pixelSensitivity      = sens;
    maskEval.pixelPrecision        = prec;
    maskEval.heatmapEnergyInLesion = heatmapEnergyInLesion;
end
