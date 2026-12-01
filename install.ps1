# One-command installer for rtlq (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File install.ps1
#   $env:NO_LLM=1; .\install.ps1     -> skip the optional anthropic package
#   $env:NO_GUI=1; .\install.ps1     -> skip the desktop window (pywebview)
#   $env:DEV=1; .\install.ps1        -> also install the test dependencies (pytest)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$venv = if ($env:VENV) { $env:VENV } else { ".venv" }
& $py -c "import sys; assert sys.version_info >= (3, 9), 'Python >= 3.9 required'"
& $py -m venv $venv
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --upgrade pip | Out-Null
$extras = @()
if (-not $env:NO_LLM) { $extras += "llm" }
if (-not $env:NO_GUI) { $extras += "gui" }
if ($env:DEV) { $extras += "dev" }
$target = if ($extras.Count) { ".[" + ($extras -join ",") + "]" } else { "." }
& $vpy -m pip install -e $target
Write-Host "Warming up Yosys (first run compiles the WebAssembly module, ~20-60 s) ..."
& (Join-Path $venv "Scripts\yowasp-yosys.exe") -V
& (Join-Path $venv "Scripts\rtlq.exe") techs
Write-Host "`nrtlq installed in $venv. Try: $venv\Scripts\rtlq analyze examples\bench\alu32.v --html alu32.html"
Write-Host "Desktop app: $venv\Scripts\rtlq-gui.exe examples\bench\alu32.v"
