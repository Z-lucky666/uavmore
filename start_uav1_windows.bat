@echo off
chcp 65001 >nul 2>&1
setlocal
title uav-more UAV1 - Windows endpoint 192.168.3.104:8201

set "AGENT_ID=uav1"
set "HOST=0.0.0.0"
set "PORT=8201"

cd /d "%~dp0"

echo [uav-more] Starting %AGENT_ID%
echo [uav-more] Local bind: http://%HOST%:%PORT%
echo [uav-more] Ground station should access: http://192.168.3.104:%PORT%
echo.

python run_uav_agent.py --agent-id %AGENT_ID% --host %HOST% --port %PORT%
pause
