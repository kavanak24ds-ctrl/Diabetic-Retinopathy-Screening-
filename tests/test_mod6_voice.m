%% TEST_MOD6_VOICE
% Verifies Module 6: Offline voice clip generation & retrieval in EN, KN, HI.

clc;
fprintf('=============================================================\n');
fprintf('  MODULE 6 TEST: Offline Multilingual Voice (EN / KN / HI)\n');
fprintf('=============================================================\n\n');

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));

files = generateOfflineVoiceClips(fullfile(rootDir, 'assets', 'audio'), false);
fprintf('Verified %d offline audio clip(s) on disk.\n', numel(files));
assert(numel(files) == 12, 'Expected 12 offline clips (3 langs x 4 triage tiers).');

% Check retrieval + base64 encoding for uihtml playback
qPass = struct('status', 'PASS', 'needsReviewFlag', false, 'reasons', {{'OK'}});
pMod  = struct('gradeIndex', 2, 'gradeName', 'Moderate', 'confidence', 0.84, 'top2Margin', 0.65);
triage = evaluateTriage(qPass, pMod, []);

for lang = {'en', 'kn', 'hi'}
    vi = getVoiceClipForTriage(triage, lang{1}, true);
    assert(exist(vi.wavPath, 'file') == 2, 'Missing clip file');
    assert(startsWith(vi.dataUri, 'data:audio/wav;base64,'), 'Invalid Base64 URI');
    fprintf('[%s] Clip ready (%s) | URI len=%d\n', upper(lang{1}), vi.wavPath, length(vi.dataUri));
end

fprintf('\nMODULE 6 VERIFICATION PASSED.\n');
