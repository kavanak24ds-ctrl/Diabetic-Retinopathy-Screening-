%% LAUNCHAPP  One-click entry point for the Explainable DR Screening Prototype.
%
%   Run this script from MATLAB:
%     cd('d:\DR_Explainable_Screening')
%     run('app\launchApp.m')

thisDir = fileparts(mfilename('fullpath'));
rootDir = fullfile(thisDir, '..');
addpath(genpath(fullfile(rootDir, 'src')));
addpath(thisDir);

appInstance = DRScreeningApp();
