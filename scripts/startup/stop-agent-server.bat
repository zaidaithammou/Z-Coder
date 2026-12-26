@echo off
REM Stop the llama-server listening on :8090 (the agent stack's model server).
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "127.0.0.1:8090" ^| findstr LISTENING') do (
    echo Stopping llama-server pid %%a
    taskkill /PID %%a /F
)
echo Done.
