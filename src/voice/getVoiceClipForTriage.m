function voiceInfo = getVoiceClipForTriage(triage, langCode, includeBase64)
% GETVOICECLIPFORTRIAGE  Resolve offline audio clip & localized advice text.
%
%   voiceInfo = getVoiceClipForTriage(triage, 'kn', true)
%
%   Supported languages: 'en' (English), 'kn' (Kannada), 'hi' (Hindi).

    if nargin < 2 || isempty(langCode), langCode = 'en'; end
    if nargin < 3, includeBase64 = false; end

    lang = lower(char(langCode));
    if ~ismember(lang, {'en', 'kn', 'hi'})
        lang = 'en';
    end

    tierKey = lower(char(triage.tier)); % not_referable | needs_review | referable | recapture
    audioRoot = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'assets', 'audio');
    wavPath = fullfile(audioRoot, lang, [tierKey '.wav']);

    if ~exist(wavPath, 'file')
        generateOfflineVoiceClips(audioRoot, false);
    end

    voiceInfo.language = lang;
    voiceInfo.tierKey  = tierKey;
    voiceInfo.wavPath  = wavPath;
    voiceInfo.text     = triage.advice.(lang);
    voiceInfo.dataUri  = '';

    if includeBase64 && exist(wavPath, 'file')
        fid = fopen(wavPath, 'rb');
        bytes = fread(fid, Inf, '*uint8');
        fclose(fid);
        b64 = matlab.net.base64encode(bytes);
        voiceInfo.dataUri = ['data:audio/wav;base64,' char(b64)];
    end
end
