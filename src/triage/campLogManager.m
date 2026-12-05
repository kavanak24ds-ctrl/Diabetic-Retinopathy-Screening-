function summary = campLogManager(action, recordOrLogDir, logDirOpt)
% CAMPLOGMANAGER  Offline local camp storage & summary aggregator (SEPM FR07/FR09).
%
%   summary = campLogManager('append', recordStruct, logDir)
%   summary = campLogManager('summary', logDir)
%   summary = campLogManager('clear', logDir)
%
%   Stores screening records locally in camp_logs/camp_records.json (and CSV)
%   without requiring internet connectivity.

    defaultLogDir = fullfile(fileparts(mfilename('fullpath')), '..', '..', 'camp_logs');

    switch lower(char(action))
        case 'append'
            rec = recordOrLogDir;
            if nargin < 3 || isempty(logDirOpt), logDir = defaultLogDir; else, logDir = logDirOpt; end
            if ~exist(logDir, 'dir'), mkdir(logDir); end

            jsonFile = fullfile(logDir, 'camp_records.json');
            records = readJsonRecords(jsonFile);
            records = [records(:); {sanitizeRecord(rec)}];
            writeJsonRecords(jsonFile, records);
            writeCsvRecords(fullfile(logDir, 'camp_records.csv'), records);
            summary = computeCampStats(records);

        case 'summary'
            if nargin < 2 || isempty(recordOrLogDir), logDir = defaultLogDir; else, logDir = recordOrLogDir; end
            jsonFile = fullfile(logDir, 'camp_records.json');
            records = readJsonRecords(jsonFile);
            summary = computeCampStats(records);

        case 'clear'
            if nargin < 2 || isempty(recordOrLogDir), logDir = defaultLogDir; else, logDir = recordOrLogDir; end
            jsonFile = fullfile(logDir, 'camp_records.json');
            csvFile  = fullfile(logDir, 'camp_records.csv');
            if exist(jsonFile, 'file'), delete(jsonFile); end
            if exist(csvFile, 'file'),  delete(csvFile);  end
            summary = computeCampStats({});

        otherwise
            error('campLogManager:UnknownAction', 'Action must be append, summary, or clear.');
    end
end

function s = sanitizeRecord(rec)
    s.patientId        = char(string(getOr(rec, 'patientId', 'CAMP-ANON')));
    s.age              = double(getOr(rec, 'age', 0));
    s.diabetesYears    = double(getOr(rec, 'diabetesYears', 0));
    s.timestamp        = char(string(getOr(rec, 'timestamp', datestr(now, 'yyyy-mm-dd HH:MM:SS'))));
    s.qualityStatus    = char(string(getOr(rec, 'qualityStatus', 'PASS')));
    s.gradeIndex       = double(getOr(rec, 'gradeIndex', -1));
    s.gradeName        = char(string(getOr(rec, 'gradeName', 'Ungraded')));
    s.confidence       = double(getOr(rec, 'confidence', 0));
    s.triageTier       = char(string(getOr(rec, 'triageTier', 'NEEDS_REVIEW')));
    s.clinicianStatus  = char(string(getOr(rec, 'clinicianStatus', 'Pending')));
    s.clinicianComment = char(string(getOr(rec, 'clinicianComment', '')));
end

function v = getOr(st, field, defaultVal)
    if isstruct(st) && isfield(st, field) && ~isempty(st.(field))
        v = st.(field);
    else
        v = defaultVal;
    end
end

function records = readJsonRecords(jsonFile)
    if ~exist(jsonFile, 'file')
        records = {};
        return;
    end
    txt = strtrim(fileread(jsonFile));
    if isempty(txt) || strcmp(txt, '[]')
        records = {};
        return;
    end
    decoded = jsondecode(txt);
    if isstruct(decoded)
        records = num2cell(decoded(:));
    elseif iscell(decoded)
        records = decoded(:);
    else
        records = {};
    end
end

function writeJsonRecords(jsonFile, records)
    if isempty(records)
        txt = '[]';
    else
        arr = vertcat(records{:});
        txt = jsonencode(arr, 'PrettyPrint', true);
    end
    fid = fopen(jsonFile, 'w', 'n', 'UTF-8');
    fwrite(fid, txt, 'char');
    fclose(fid);
end

function writeCsvRecords(csvFile, records)
    if isempty(records), return; end
    arr = vertcat(records{:});
    tbl = struct2table(arr, 'AsArray', true);
    writetable(tbl, csvFile);
end

function summary = computeCampStats(records)
    n = numel(records);
    gradeDist = zeros(1, 5); % Grades 0..4
    referableCount = 0;
    reviewCount    = 0;
    recaptureCount = 0;
    notRefCount    = 0;

    for i = 1:n
        r = records{i};
        if r.gradeIndex >= 0 && r.gradeIndex <= 4
            gradeDist(r.gradeIndex + 1) = gradeDist(r.gradeIndex + 1) + 1;
        end
        switch upper(char(r.triageTier))
            case 'REFERABLE',     referableCount = referableCount + 1;
            case 'NEEDS_REVIEW',  reviewCount    = reviewCount + 1;
            case 'RECAPTURE',     recaptureCount = recaptureCount + 1;
            otherwise,            notRefCount    = notRefCount + 1;
        end
    end

    summary.totalScreened     = n;
    summary.gradeDistribution = gradeDist;
    summary.referableCount    = referableCount;
    summary.needsReviewCount  = reviewCount;
    summary.recaptureCount    = recaptureCount;
    summary.notReferableCount = notRefCount;
    if isempty(records)
        summary.recentRecords = [];
    else
        idxStart = max(1, n - 9);
        summary.recentRecords = vertcat(records{n:-1:idxStart});
    end
end
