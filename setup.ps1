# Installs everything the project needs into %LOCALAPPDATA%\SmartAttendance.
# No admin rights needed. To uninstall, delete that folder (it also holds your data).
$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:LOCALAPPDATA 'SmartAttendance'
$dl = Join-Path $home_ 'downloads'
$models = Join-Path $home_ 'models'
New-Item -ItemType Directory -Force $dl, $models | Out-Null

$files = @(
  @{ to = "$dl\uv.zip"; url = 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' },
  @{ to = "$dl\jre.zip"; url = 'https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jre/hotspot/normal/eclipse' },
  @{ to = "$models\face_detection_yunet_2023mar.onnx"; url = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx' },
  @{ to = "$models\face_recognition_sface_2021dec.onnx"; url = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx' }
)
$jobs = @()
foreach ($f in $files) {
  if (Test-Path $f.to) { continue }
  Write-Host "Downloading $(Split-Path $f.to -Leaf)"
  $p = Start-Process curl.exe -PassThru -NoNewWindow -ArgumentList '-sSfL', '--retry', '3', '-o', "`"$($f.to).part`"", $f.url
  $null = $p.Handle   # keeps ExitCode available after the process ends
  $jobs += @{ p = $p; to = $f.to }
}
foreach ($j in $jobs) {
  $j.p.WaitForExit()
  if ($j.p.ExitCode -ne 0) { throw "Download failed: $($j.to). Check your internet connection and run setup again." }
  Move-Item -Force "$($j.to).part" $j.to
}

if (-not (Test-Path "$home_\uv\uv.exe")) { Expand-Archive "$dl\uv.zip" "$home_\uv" -Force }
if (-not (Get-ChildItem "$home_\java\*\bin\java.exe" -ErrorAction SilentlyContinue)) { Expand-Archive "$dl\jre.zip" "$home_\java" -Force }

$env:UV_PYTHON_INSTALL_DIR = "$home_\python"
$env:UV_CACHE_DIR = "$home_\uv-cache"
$env:VIRTUAL_ENV = "$home_\venv"
$uv = "$home_\uv\uv.exe"
if (-not (Test-Path "$home_\venv\Scripts\python.exe")) {
  & $uv venv --python 3.12 --managed-python "$home_\venv"
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
Write-Host 'Installing Python packages (PySpark is large, this can take a few minutes)'
& $uv pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python packages.' }
Write-Host "Setup finished. Next: .\run.bat demo"
