<#
.SYNOPSIS
    Build the standalone Stratum Hunter executable.

.DESCRIPTION
    Produces dist\StratumHunter.exe: one file, no console window, with the seed
    data bundled.  The shell is PySide6; Tk is excluded from the build.  Requires
    PyInstaller in the same Python that has httpx and PySide6:

        python -m pip install pyinstaller

.EXAMPLE
    .\build_exe.ps1
    .\dist\StratumHunter.exe --selftest --selftest-report .\selftest.txt
#>
param(
    [string]$Python = "",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $root
try {
    if (-not $Python) {
        $Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
    }

    if (-not $SkipTests) {
        Write-Host "Running tests..." -ForegroundColor Cyan
        & $Python -m pytest -q
        if ($LASTEXITCODE -ne 0) {
            throw "Tests failed; build aborted."
        }
    }

    Write-Host "Building EXE..." -ForegroundColor Cyan
    $data = Join-Path $root "stratum_desktop\data"

    # Stamp the commit into the build.  A hand-written version number cannot
    # answer "is my copy older": two builds of 0.2.0 can differ by a week of
    # fixes.  The stamp is what the settings card shows and what the updater
    # compares, so it has to come from git, not from a variable someone forgot
    # to bump.
    $stampFile = Join-Path $env:TEMP "stratum_build_stamp.txt"
    $commit = (& git -C $root rev-parse HEAD 2>$null)
    $commitDate = (& git -C $root log -1 --format=%cI 2>$null)
    if (-not $commit) {
        $commit = "unknown"
        $commitDate = ""
        Write-Host "  no git commit available; the build is stamped 'unknown'" -ForegroundColor Yellow
    }
    $dirty = (& git -C $root status --porcelain 2>$null)
    $stampText = "$commit $commitDate"
    if ($dirty) {
        $stampText = "$stampText dirty"
        Write-Host "  working tree has uncommitted changes; the stamp says 'dirty'" -ForegroundColor Yellow
    }
    Set-Content -Path $stampFile -Value $stampText.Trim() -Encoding UTF8 -NoNewline
    Write-Host "  build stamp: $($stampText.Trim())" -ForegroundColor DarkGray

    # PyInstaller names the bundled file after the source file, so the stamp has
    # to be staged under the name version.py looks for: build.txt.
    $stampDir = Join-Path $env:TEMP "stratum_stamp"
    New-Item -ItemType Directory -Path $stampDir -Force | Out-Null
    $stampTarget = Join-Path $stampDir "build.txt"
    Copy-Item $stampFile $stampTarget -Force

    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name StratumHunter `
        --add-data "$data;stratum_desktop/data" `
        --add-data "$stampTarget;stratum_desktop" `
        --exclude-module tkinter `
        --exclude-module _tkinter `
        --distpath dist `
        --workpath build `
        --specpath build `
        run_desktop.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed."
    }

    $exe = Join-Path $root "dist\StratumHunter.exe"
    if (-not (Test-Path $exe)) {
        throw "Expected $exe was not produced."
    }
    Write-Host "Built: $exe" -ForegroundColor Green

    # Sign before the self-test: the self-test then runs the exact bytes that
    # ship, and a broken signature cannot slip out unnoticed.  The certificate
    # is self-signed, so the file is signed but SmartScreen still warns -- see
    # codesign\README.md for what that does and does not buy.
    $pfx = Join-Path (Split-Path -Parent $root) "codesign\StratumHunter.pfx"
    $pfxPassword = Join-Path (Split-Path -Parent $root) "codesign\pfx-password.txt"
    if (-not (Test-Path $pfx)) {
        Write-Host "  no codesign\StratumHunter.pfx; the build ships unsigned" -ForegroundColor Yellow
    } elseif (-not $script:SkipSign) {
        $signtool = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" `
            -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\" } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if (-not $signtool) {
            Write-Host "  signtool.exe not found; the build ships unsigned" -ForegroundColor Yellow
        } else {
            Write-Host "Signing..." -ForegroundColor Cyan
            $secret = (Get-Content $pfxPassword -Raw).Trim()
            & $signtool.FullName sign /fd SHA256 /td SHA256 `
                /tr http://timestamp.digicert.com /f $pfx /p $secret $exe
            if ($LASTEXITCODE -ne 0) {
                throw "Signing failed with code $LASTEXITCODE."
            }
            $signature = Get-AuthenticodeSignature $exe
            Write-Host "  signature: $($signature.Status) - $($signature.SignerCertificate.Subject)" -ForegroundColor DarkGray
        }
    }

    Write-Host "Running packaged self-test..." -ForegroundColor Cyan
    $report = Join-Path $env:TEMP "stratum_selftest_exe.txt"
    if (Test-Path $report) {
        Remove-Item $report
    }
    # Start-Process -Wait is used because a GUI-subsystem EXE returns control to
    # the console immediately when invoked with &.
    $process = Start-Process -FilePath $exe `
        -ArgumentList "--selftest", "--selftest-report", $report `
        -Wait -PassThru
    if (Test-Path $report) {
        Get-Content $report
    }
    if ($process.ExitCode -ne 0) {
        throw "Packaged self-test failed with code $($process.ExitCode)."
    }
    Write-Host "Self-test passed." -ForegroundColor Green
}
finally {
    Pop-Location
}
