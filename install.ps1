# One-command installer for rtlq (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File install.ps1
#   $env:NO_LLM=1; .\install.ps1     -> skip the optional anthropic package
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$venv = if ($env:VENV) { $env:VENV } else { ".venv" }
& $py -c "import sys; assert sys.version_info >= (3, 9), 'Python >= 3.9 required'"
& $py -m venv $venv
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --upgrade pip | Out-Null
if ($env:NO_LLM) { & $vpy -m pip install -e . } else { & $vpy -m pip install -e ".[llm]" }
Write-Host "Warming up Yosys (first run compiles the WebAssembly module, ~20-60 s) ..."
& (Join-Path $venv "Scripts\yowasp-yosys.exe") -V
& (Join-Path $venv "Scripts\rtlq.exe") techs
Write-Host "`nrtlq installed in $venv. Try: $venv\Scripts\rtlq analyze examples\bench\alu32.v --html alu32.html"
