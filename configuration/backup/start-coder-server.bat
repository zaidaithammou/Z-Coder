@echo off
REM Start Qwen2.5-Coder-7B on OpenAI-compatible API at http://127.0.0.1:8080
cd /d "%~dp0..\..\applications\llama_cpp"
llama-server.exe -m "%~dp0..\..\models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf" -ngl 99 -c 8192 --port 8080 --host 127.0.0.1
