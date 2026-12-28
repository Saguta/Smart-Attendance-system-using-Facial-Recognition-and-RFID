param([ValidateSet('app','demo','pipeline','demo-pipeline','test','bridge')][string]$task = 'app',
      [Parameter(ValueFromRemainingArguments)]$rest)
$home_ = Join-Path $env:LOCALAPPDATA 'SmartAttendance'
$py = "$home_\venv\Scripts\python.exe"
$java = Get-ChildItem "$home_\java\*\bin\java.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not (Test-Path $py) -or -not $java) { Write-Host 'Run .\setup.bat first.'; exit 1 }
$env:JAVA_HOME = Split-Path (Split-Path $java.FullName)
Set-Location $PSScriptRoot
$env:SA_DEMO = ''; $env:SA_DATA = ''
if ($task -like 'demo*') { $env:SA_DEMO = '1'; $env:SA_DATA = "$home_\demo-data" }

switch ($task) {
  'app'           { & $py -m app }
  'demo'          { & $py -m app.seed; & $py -m pipeline.run; & $py -m app }
  'pipeline'      { & $py -m pipeline.run }
  'demo-pipeline' { & $py -m pipeline.run }
  'test'          { & $py -m pytest -q }
  'bridge'        { & $py -m bridge.serial_bridge @rest }
}
exit $LASTEXITCODE
