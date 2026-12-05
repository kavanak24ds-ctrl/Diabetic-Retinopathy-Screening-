%% TEST_END_TO_END_PIPELINE
% Master verification script running Modules 1 through 7 sequentially
% without launching the GUI, confirming full offline integration.

clc;
fprintf('=============================================================\n');
fprintf('  END-TO-END OFFLINE PIPELINE TEST (Modules 1 -> 7)\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

run(fullfile(thisDir, 'test_mod1_quality_gate.m'));
run(fullfile(thisDir, 'test_mod2_preprocess.m'));
run(fullfile(thisDir, 'test_mod3_grading.m'));
run(fullfile(thisDir, 'test_mod4_xai.m'));
run(fullfile(thisDir, 'test_mod5_triage.m'));
run(fullfile(thisDir, 'test_mod6_voice.m'));
run(fullfile(thisDir, 'test_mod7_report.m'));

fprintf('\n=============================================================\n');
fprintf('  ALL 7 MODULES COMPLETED SUCCESSFULLY.\n');
fprintf('  Next: Run launchApp.m to open the Inside the Retina dashboard!\n');
fprintf('=============================================================\n');
