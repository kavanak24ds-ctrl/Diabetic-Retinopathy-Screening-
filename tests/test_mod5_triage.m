%% TEST_MOD5_TRIAGE
% Verifies Module 5: Referable vs Non-Referable rules, confidence/borderline/
% conflict review flags, localized messages, and offline camp logging.

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 5 TEST: Triage Rules, Conflict Detection & Camp Log\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

% Case A: Clean No DR -> NOT_REFERABLE (Green)
qPass = struct('status', 'PASS', 'needsReviewFlag', false, 'reasons', {{'OK'}});
pNoDR = struct('gradeIndex', 0, 'gradeName', 'No DR', 'confidence', 0.92, 'top2Margin', 0.85);
lNone = struct('hasSignificantFindings', false, 'counts', struct('exudateClusters',0,'haemorrhageClusters',0,'maCandidates',0));
tA = evaluateTriage(qPass, pNoDR, lNone);
fprintf('[Case A] Expected NOT_REFERABLE -> Got: %s (%s)\n', tA.tier, tA.colorState);
assert(strcmp(tA.tier, 'NOT_REFERABLE') && strcmp(tA.colorState, 'green'));

% Case B: Low confidence Mild DR -> NEEDS_REVIEW (Amber)
pLowConf = struct('gradeIndex', 1, 'gradeName', 'Mild', 'confidence', 0.48, 'top2Margin', 0.12);
tB = evaluateTriage(qPass, pLowConf, lNone);
fprintf('[Case B] Expected NEEDS_REVIEW  -> Got: %s (%s) | Reason: %s\n', ...
    tB.tier, tB.colorState, tB.reviewReasons{1});
assert(strcmp(tB.tier, 'NEEDS_REVIEW') && strcmp(tB.colorState, 'amber'));

% Case C: Model-Lesion Conflict (No DR predicted, but exudates detected) -> NEEDS_REVIEW
lSome = struct('hasSignificantFindings', true, 'counts', struct('exudateClusters',4,'haemorrhageClusters',2,'maCandidates',3));
tC = evaluateTriage(qPass, pNoDR, lSome);
fprintf('[Case C] Expected NEEDS_REVIEW  -> Got: %s (%s) | Reason: %s\n', ...
    tC.tier, tC.colorState, tC.reviewReasons{1});
assert(strcmp(tC.tier, 'NEEDS_REVIEW'));

% Case D: Moderate DR -> REFERABLE (Red)
pMod = struct('gradeIndex', 2, 'gradeName', 'Moderate', 'confidence', 0.81, 'top2Margin', 0.60);
tD = evaluateTriage(qPass, pMod, lSome);
fprintf('[Case D] Expected REFERABLE     -> Got: %s (%s)\n', tD.tier, tD.colorState);
assert(strcmp(tD.tier, 'REFERABLE') && strcmp(tD.colorState, 'red') && tD.isReferable);

% Case E: Offline camp log test (uses temporary folder)
tmpLog = fullfile(rootDir, 'camp_logs', '_test_tmp');
campLogManager('clear', tmpLog);
campLogManager('append', struct('patientId','CAMP-001','gradeIndex',0,'gradeName','No DR','confidence',0.92,'triageTier',tA.tier), tmpLog);
campLogManager('append', struct('patientId','CAMP-002','gradeIndex',2,'gradeName','Moderate','confidence',0.81,'triageTier',tD.tier), tmpLog);
sumOut = campLogManager('summary', tmpLog);
fprintf('\nCamp Summary -> Screened: %d | Referable: %d | NotReferable: %d\n', ...
    sumOut.totalScreened, sumOut.referableCount, sumOut.notReferableCount);
assert(sumOut.totalScreened == 2 && sumOut.referableCount == 1);
rmdir(tmpLog, 's');

fprintf('\nMODULE 5 VERIFICATION PASSED.\n');
