@echo off
REM Benchmark all local GGUF models. Usage: benchmark-models.bat [model-path]
cd /d "%~dp0..\..\applications\llama_cpp"
if "%~1"=="" (
  for %%F in ("%~dp0..\..\models\coding\*.gguf" "%~dp0..\..\models\general\*.gguf") do (
    echo === %%F ===
    llama-bench.exe -m "%%F" -ngl 99
  )
) else (
  llama-bench.exe -m "%~1" -ngl 99
)
