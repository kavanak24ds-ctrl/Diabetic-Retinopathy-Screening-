function createdFiles = generateOfflineVoiceClips(audioRoot, overwriteExisting)
% GENERATEOFFLINEVOICECLIPS  Create offline .wav voice/cue clips for EN, KN, HI.
%
%   createdFiles = generateOfflineVoiceClips()
%   createdFiles = generateOfflineVoiceClips(audioRoot, false)
%
%   Ensures all 12 offline audio files exist in:
%     assets/audio/en/{not_referable, needs_review, referable, recapture}.wav
%     assets/audio/kn/{not_referable, needs_review, referable, recapture}.wav
%     assets/audio/hi/{not_referable, needs_review, referable, recapture}.wav
%
%   On Windows, uses local Windows SpeechSynthesizer (offline SAPI) for
%   English when available, and writes clean distinct offline WAV audio cues
%   for any clip without an installed local TTS voice.
%   Replace these .wav files with your team's recorded Kannada/Hindi/English
%   audio clips (see assets/audio/RECORDING_SCRIPT.txt) — zero code changes needed!

    if nargin < 1 || isempty(audioRoot)
        audioRoot = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'assets', 'audio');
    end
    if nargin < 2
        overwriteExisting = false;
    end

    langs = {'en', 'kn', 'hi'};
    tiers = {'not_referable', 'needs_review', 'referable', 'recapture'};

    scripts.en.not_referable = 'Screening complete. No referable diabetic retinopathy detected. Keep blood sugar controlled and repeat screening next year.';
    scripts.en.needs_review  = 'Screening complete. Result needs ophthalmologist review due to borderline clarity or uncertain findings.';
    scripts.en.referable     = 'Important alert. Moderate or higher diabetic retinopathy signs detected. Please refer to an eye specialist within two weeks.';
    scripts.en.recapture     = 'Image quality is not clear enough for screening. Please adjust lighting or focus and take the photo again.';

    scripts.kn.not_referable = 'ತಪಾಸಣೆ ಪೂರ್ಣಗೊಂಡಿದೆ. ತುರ್ತು ರೆಫರಲ್ ಅಗತ್ಯವಿಲ್ಲ. ರಕ್ತದ ಸಕ್ಕರೆ ಪ್ರಮಾಣವನ್ನು ನಿಯಂತ್ರಣದಲ್ಲಿಡಿ ಮತ್ತು ವಾರ್ಷಿಕ ಕಣ್ಣಿನ ತಪಾಸಣೆ ಮಾಡಿಸಿ.';
    scripts.kn.needs_review  = 'ತಪಾಸಣೆ ಪೂರ್ಣಗೊಂಡಿದೆ. ಚಿತ್ರದ ಸ್ಪಷ್ಟತೆ ಅಥವಾ ವಿಶ್ವಾಸಾರ್ಹತೆ ಕಡಿಮೆಯಿರುವುದರಿಂದ ನೇತ್ರ ತಜ್ಞರ ಪರಿಶೀಲನೆ ಅಗತ್ಯವಿದೆ.';
    scripts.kn.referable     = 'ಮುಖ್ಯ ಸೂಚನೆ. ಮಧುಮೇಹ ರೆಟಿನೋಪತಿ ಲಕ್ಷಣಗಳು ಕಂಡುಬಂದಿವೆ. ದಯವಿಟ್ಟು ಎರಡು ವಾರಗಳೊಳಗೆ ನೇತ್ರ ತಜ್ಞರನ್ನು ಭೇಟಿ ಮಾಡಿ.';
    scripts.kn.recapture     = 'ಚಿತ್ರವು ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. ದಯವಿಟ್ಟು ಬೆಳಕು ಮತ್ತು ಫೋಕಸ್ ಸರಿಪಡಿಸಿ ಮತ್ತೆ ಫೋಟೋ ತೆಗೆಯಿರಿ.';

    scripts.hi.not_referable = 'जांच पूरी हो गई है। तत्काल रेफरल की आवश्यकता नहीं है। रक्त शर्करा नियंत्रित रखें और वार्षिक नेत्र जांच कराएं।';
    scripts.hi.needs_review  = 'जांच पूरी हो गई है। इस रिपोर्ट की नेत्र विशेषज्ञ द्वारा समीक्षा आवश्यक है।';
    scripts.hi.referable     = 'महत्वपूर्ण सूचना। डायबिटिक रेटिनोपैथी के संकेत मिले हैं। कृपया दो सप्ताह के भीतर नेत्र विशेषज्ञ को दिखाएं।';
    scripts.hi.recapture     = 'छवि स्पष्ट नहीं है। कृपया रोशनी और फोकस ठीक करके दोबारा फोटो लें।';

    if ~exist(audioRoot, 'dir'), mkdir(audioRoot); end
    writeRecordingGuide(fullfile(audioRoot, 'RECORDING_SCRIPT.txt'), scripts);

    createdFiles = {};
    for l = 1:numel(langs)
        lang = langs{l};
        langDir = fullfile(audioRoot, lang);
        if ~exist(langDir, 'dir'), mkdir(langDir); end

        for t = 1:numel(tiers)
            tier = tiers{t};
            wavPath = fullfile(langDir, [tier '.wav']);
            if ~overwriteExisting && exist(wavPath, 'file')
                createdFiles{end+1} = wavPath; %#ok<AGROW>
                continue;
            end

            okTTS = false;
            if ispc && strcmp(lang, 'en')
                okTTS = tryLocalWindowsTTS(scripts.(lang).(tier), wavPath);
            end
            if ~okTTS
                writeDistinctToneClip(wavPath, tier, l);
            end
            createdFiles{end+1} = wavPath; %#ok<AGROW>
        end
    end
end

function ok = tryLocalWindowsTTS(textStr, wavPath)
    ok = false;
    try
        NET.addAssembly('System.Speech');
        synth = System.Speech.Synthesis.SpeechSynthesizer;
        synth.Rate = -1; % Clear, calm rural health worker pacing
        synth.SetOutputToWaveFile(wavPath);
        synth.Speak(textStr);
        synth.SetOutputToNull();
        synth.Dispose();
        ok = exist(wavPath, 'file') && dir(wavPath).bytes > 1000;
    catch
        ok = false;
    end
end

function writeDistinctToneClip(wavPath, tier, langIdx)
    % Fallback offline pleasant acoustic cue using pure-MATLAB audiowrite
    fs = 22050;
    switch tier
        case 'not_referable', freqs = [523.25, 659.25, 783.99]; % Calm major triad
        case 'needs_review',  freqs = [440.00, 523.25, 440.00]; % Gentle review chime
        case 'referable',     freqs = [587.33, 440.00, 587.33]; % Urgent attention chime
        otherwise,            freqs = [392.00, 349.23];         % Recapture cue
    end
    % Slight pitch/cadence variation by language so clips are distinct
    durNote = 0.22 + 0.02 * (langIdx - 1);
    tNote = linspace(0, durNote, round(fs * durNote));
    env = sin(pi * tNote / durNote); % Smooth fade-in/out (zero clicks)
    sig = [];
    for f = freqs
        note = 0.35 * sin(2 * pi * f * tNote) .* env;
        sig = [sig, note, zeros(1, round(fs * 0.05))]; %#ok<AGROW>
    end
    audiowrite(wavPath, sig(:), fs);
end

function writeRecordingGuide(txtPath, scripts)
    fid = fopen(txtPath, 'w', 'n', 'UTF-8');
    fprintf(fid, 'OFFLINE VOICE RECORDING GUIDE (English, Kannada, Hindi)\n');
    fprintf(fid, 'Record each sentence cleanly as a .wav file and replace the placeholder\n');
    fprintf(fid, 'file with the exact filename below. Everything works 100%% offline.\n\n');
    langs = fieldnames(scripts);
    for l = 1:numel(langs)
        lg = langs{l};
        fprintf(fid, '=== Language: %s (folder: assets/audio/%s/) ===\n', upper(lg), lg);
        tiers = fieldnames(scripts.(lg));
        for t = 1:numel(tiers)
            tr = tiers{t};
            fprintf(fid, '  %s.wav : %s\n', tr, scripts.(lg).(tr));
        end
        fprintf(fid, '\n');
    end
    fclose(fid);
end
