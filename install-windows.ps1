# Adds iDrop to the Windows Start Menu and Desktop. Run by double-clicking install-windows.bat.
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-Python {
    # Try the py launcher first, then python on PATH. Skip the Microsoft Store placeholder, which only opens the Store.
    foreach ($spec in @('py -3', 'python', 'python3')) {
        $parts = $spec -split ' '
        $program = $parts[0]
        $extra = @($parts | Select-Object -Skip 1)
        if (-not (Get-Command $program -ErrorAction SilentlyContinue)) { continue }
        try {
            $found = & $program @extra -c "import sys, tkinter; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $found) {
                $found = ($found | Select-Object -Last 1).Trim()
                if (Test-Path $found) { return $found }
            }
        } catch { }
    }
    return $null
}

Write-Host ''
Write-Host '  Installing iDrop...' -ForegroundColor Cyan
$python = Find-Python
if (-not $python) {
    Write-Host ''
    Write-Host '  Python 3 (with Tk) was not found.' -ForegroundColor Yellow
    Write-Host '  1. Download it from https://www.python.org/downloads/windows/'
    Write-Host '  2. In the installer, tick "Add python.exe to PATH" and keep "tcl/tk and IDLE" selected.'
    Write-Host '  3. Run install-windows.bat again.'
    exit 1
}
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'   # runs without a console window
if (-not (Test-Path $pythonw)) { $pythonw = $python }

$shell = New-Object -ComObject WScript.Shell
$places = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'iDrop.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'iDrop.lnk')
)
foreach ($lnk in $places) {
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $pythonw
    $s.Arguments = '"' + (Join-Path $dir 'idrop_gui.py') + '"'
    $s.WorkingDirectory = $dir
    $s.IconLocation = (Join-Path $dir 'idrop.ico')
    $s.Description = 'Share files with your phone over Wi-Fi'
    $s.Save()
}

Write-Host ''
Write-Host '  Done! iDrop is in the Start Menu and on your Desktop.' -ForegroundColor Green
Write-Host ''
Write-Host '  The first time iDrop opens, Windows asks whether Python may use the network.'
Write-Host '  Tick "Private networks" and click "Allow", or phones will not be able to connect.'
Write-Host ''
$answer = Read-Host '  Open iDrop now? (Y/n)'
if ($answer -notmatch '^[nN]') { Start-Process -FilePath $pythonw -ArgumentList ('"' + (Join-Path $dir 'idrop_gui.py') + '"') -WorkingDirectory $dir }
