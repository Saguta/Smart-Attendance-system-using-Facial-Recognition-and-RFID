# Installs everything the project needs into %LOCALAPPDATA%\SmartAttendance.
# No admin rights needed. To uninstall, delete that folder (it also holds your data).
$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:LOCALAPPDATA 'SmartAttendance'
$dl = Join-Path $home_ 'downloads'
$models = Join-Path $home_ 'models'
New-Item -ItemType Directory -Force $dl, $models | Out-Null

$files = @(
  @{ to = "$dl\python-3.12.10.zip"; url = 'https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg' },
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

if (-not (Test-Path "$home_\python312\tools\python.exe")) { Expand-Archive "$dl\python-3.12.10.zip" "$home_\python312" -Force }
if (-not (Get-ChildItem "$home_\java\*\bin\java.exe" -ErrorAction SilentlyContinue)) { Expand-Archive "$dl\jre.zip" "$home_\java" -Force }

# The official, signed Python from the Python Software Foundation.
$base = "$home_\python312\tools\python.exe"
if ((Get-AuthenticodeSignature $base).Status -ne 'Valid') { throw 'The Python download failed its signature check.' }
$py = "$home_\env\Scripts\python.exe"
if (-not (Test-Path $py)) {
  & $base -m venv "$home_\env"
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
Write-Host 'Installing Python packages (PySpark is large, this can take a few minutes)'
& $py -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python packages.' }
Write-Host "Setup finished. Next: .\run.bat demo"
