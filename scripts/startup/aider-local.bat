@echo off
REM Launch Aider against the local Qwen2.5-Coder-7B server (start-coder-server.bat first)
"%~dp0..\venv-aider\Scripts\aider.exe" --model openai/qwen2.5-coder-7b --openai-api-base http://127.0.0.1:8080/v1 --openai-api-key none --no-show-model-warnings %*
