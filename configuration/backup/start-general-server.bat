@echo off
REM Start Qwen3.5-4B on OpenAI-compatible API at http://127.0.0.1:8081
cd /d "%~dp0..\..\applications\llama_cpp"
llama-server.exe -m "%~dp0..\..\models\general\Qwen3.5-4B-Q4_K_M.gguf" -ngl 99 -c 8192 --port 8081 --host 127.0.0.1
