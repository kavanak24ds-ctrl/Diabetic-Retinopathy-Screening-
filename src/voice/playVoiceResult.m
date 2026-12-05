function playerObj = playVoiceResult(triage, langCode)
% PLAYVOICERESULT  Play offline result audio clip via MATLAB audioplayer.
%
%   playerObj = playVoiceResult(triage, 'kn')

    info = getVoiceClipForTriage(triage, langCode, false);
    [y, fs] = audioread(info.wavPath);
    playerObj = audioplayer(y, fs);
    play(playerObj);
end
