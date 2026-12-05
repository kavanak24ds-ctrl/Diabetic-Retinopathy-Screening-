%% TEST_MOD7_REPORT
% Verifies Module 7: Single-page A4 PDF generation without Report Generator.

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 7 TEST: One-Page PDF Screening Report Generator\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

demoDir = fullfile(rootDir, 'assets', 'demo_cases');
samplePaths = generateDemoFundusSamples(demoDir);

qRes = checkFundusQuality(samplePaths{1});
prep = preprocessFundus(samplePaths{1}, [224, 224], qRes);
pred = predictDRGrade(prep, 'resnet18', true);
cam  = computeGradCAM(prep, pred, 0.45);
les  = detectCandidateLesions(prep);
tri  = evaluateTriage(qRes, pred, les);

repData.patientId        = 'CAMP-SVIT-001';
repData.age              = 56;
repData.diabetesYears    = 9;
repData.originalRGB      = prep.enhancedRGB;
repData.overlayRGB       = cam.overlayRGB;
repData.overlayLabel     = cam.methodLabel;
repData.pred             = pred;
repData.triage           = tri;
repData.quality          = qRes;
repData.clinicianStatus  = 'Accepted for Camp Demo';
repData.clinicianComment = 'Referable signs reviewed; patient counseled.';

pdfPath = generateScreeningReport(repData, fullfile(rootDir, 'reports'));
assert(exist(pdfPath, 'file') == 2, 'PDF file was not created');
info = dir(pdfPath);
fprintf('Generated 1-page PDF: %s (%.1f KB)\n', pdfPath, info.bytes / 1024);
fprintf('\nMODULE 7 VERIFICATION PASSED.\n');
