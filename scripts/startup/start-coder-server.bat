@echo off
REM Start Qwen2.5-Coder-7B on OpenAI-compatible API at http://127.0.0.1:8080
REM NOTE: :8080 is often held by Steam (steamwebhelper.exe). If bind fails,
REM use scripts\startup\start-agent-stack.bat (:8090, c32768) instead.
cd /d "%~dp0..\..\applications\llama_cpp"
llama-server.exe -m "%~dp0..\..\models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf" -ngl 99 -c 8192 --port 8080 --host 127.0.0.1
