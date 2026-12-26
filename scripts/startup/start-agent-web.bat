@echo off
REM Start the coding model on :8090 (if needed) then the web UI on :8091.
cd /d "%~dp0..\.."

curl -s -m 2 -o nul http://127.0.0.1:8090/health
if %errorlevel%==0 (
    echo llama-server already healthy on :8090 - reusing it
    goto launch
)

echo Starting llama-server on :8090 (ngl 99 -c 32768, KV q8_0, flash-attn on)...
start "llama-server :8090" /min cmd /c "applications\llama_cpp\llama-server.exe -m models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf -ngl 99 -c 32768 -b 512 -ub 512 --cache-type-k q8_0 --cache-type-v q8_0 -fa on --port 8090 --host 127.0.0.1 > logs\llama-server.log 2>&1"

:wait
curl -s -m 2 -o nul http://127.0.0.1:8090/health || (ping -n 3 127.0.0.1 >nul & goto wait)
echo Server ready.

:launch
development\venv\Scripts\python.exe -m agent.webui --port 8091 %*
