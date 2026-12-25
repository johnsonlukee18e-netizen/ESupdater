# Builds dist\ESUpdater\ESUpdater.exe.     .\build.ps1 -Zip   also makes dist\ESUpdater-<version>.zip
# Built in build\out first and mirrored with robocopy, so it also works while the dist folder is
# open in Explorer. If the program itself is running, the new build stays in build\out.
param([switch]$Zip)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
.\.venv\Scripts\python tools\make_icon.py
if (Test-Path build\out) { Remove-Item build\out -Recurse -Force }
.\.venv\Scripts\pyinstaller --noconfirm --windowed --name ESUpdater `
    --distpath build\out --workpath build\work --specpath build `
    --icon "$PSScriptRoot\build\app.ico" `
    --add-data "$PSScriptRoot\plugins.json;." --add-data "$PSScriptRoot\vendor\webview2;vendor\webview2" `
    --hidden-import clr main.py
if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller failed ($LASTEXITCODE) - dist was NOT updated." }

$out = "build\out\ESUpdater"
# software OpenGL, translations and Qt modules that a plain widget window never uses
$q = "$out\_internal\PySide6"
foreach ($p in 'opengl32sw.dll', 'Qt6Quick*', 'Qt6Qml*', 'Qt6Pdf*', 'Qt6VirtualKeyboard*', 'Qt6OpenGL*', 'QtOpenGL*') {
    Get-ChildItem $q -Filter $p -File -ErrorAction SilentlyContinue | Remove-Item
}
if (Test-Path "$q\translations") { Remove-Item "$q\translations" -Recurse -Force }
# lets .NET load our DLLs when the ZIP came from the internet (Windows marks every unpacked file)
Set-Content "$out\ESUpdater.exe.config" -Encoding ascii -Value '<?xml version="1.0"?><configuration><runtime><loadFromRemoteSources enabled="true"/></runtime></configuration>'
"{0:N0} MB" -f ((Get-ChildItem $out -Recurse | Measure-Object Length -Sum).Sum / 1MB)

if ($Zip) {
    $ver = [regex]::Match((Get-Content esupdater\__init__.py -Raw), '__version__ = "(.+?)"').Groups[1].Value
    New-Item -ItemType Directory -Force dist | Out-Null
    $file = "dist\ESUpdater-$ver.zip"
    if (Test-Path $file) { Remove-Item $file }
    # not Compress-Archive: it writes backslashes into the ZIP
    .\.venv\Scripts\python -c "import shutil; shutil.make_archive(r'dist\ESUpdater-$ver', 'zip', r'build\out', 'ESUpdater')"
    "{0}: {1:N0} MB" -f $file, ((Get-Item $file).Length / 1MB)
}
if (Get-Process ESUpdater -ErrorAction SilentlyContinue) {
    Write-Host "Built: $out  (ESUpdater is running, so dist\ESUpdater was left alone)"
    exit 0
}
robocopy $out dist\ESUpdater /MIR /R:5 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Error "Copying to dist failed (robocopy $LASTEXITCODE)" }
Write-Host "Done: dist\ESUpdater\ESUpdater.exe"
exit 0
