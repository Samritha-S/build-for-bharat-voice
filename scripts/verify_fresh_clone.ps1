param(
    [string]$RepoUrl = "https://github.com/Samritha-S/build-for-bharat-voice.git",
    [int]$Port = 3199
)

$ErrorActionPreference = "Stop"
$ProjectName = "vk-verify"
$TempDir = Join-Path $env:TEMP ("vk-verify-" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))
$BaseUrl = "http://localhost:$Port"
$Passed = $false

try {
    Write-Host "Cloning $RepoUrl into $TempDir ..."
    git clone --depth 1 $RepoUrl $TempDir
    if ($LASTEXITCODE -ne 0) {
        throw "git clone failed with exit code $LASTEXITCODE"
    }

    Push-Location $TempDir
    $env:APP_PORT = "$Port"

    Write-Host "Starting docker compose stack (project=$ProjectName, APP_PORT=$Port) ..."
    docker compose -p $ProjectName up --build -d
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose up failed with exit code $LASTEXITCODE"
    }

    Write-Host "Polling $BaseUrl/health for up to 150 seconds ..."
    $Deadline = (Get-Date).AddSeconds(150)
    $Healthy = $false
    while ((Get-Date) -lt $Deadline) {
        try {
            $Resp = Invoke-WebRequest -Uri "$BaseUrl/health" -UseBasicParsing -TimeoutSec 5
            if ($Resp.StatusCode -eq 200) {
                $Healthy = $true
                break
            }
        } catch {
            Start-Sleep -Seconds 2
        }
    }

    if (-not $Healthy) {
        throw "Timed out waiting for $BaseUrl/health after 150 seconds"
    }

    Write-Host "Running scripts/smoke_test.py against $BaseUrl ..."
    python scripts/smoke_test.py --base-url $BaseUrl
    if ($LASTEXITCODE -ne 0) {
        throw "smoke_test.py failed with exit code $LASTEXITCODE"
    }

    $Passed = $true
} catch {
    Write-Host "FAIL: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    if (Test-Path $TempDir) {
        try {
            Push-Location $TempDir
            docker compose -p $ProjectName down -v
        } catch {
            Write-Host "Warning: docker compose down failed: $($_.Exception.Message)" -ForegroundColor Yellow
        } finally {
            while ((Get-Location).Path -like "$TempDir*") {
                Pop-Location
            }
        }
        Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($Passed) {
    Write-Host "PASS: Fresh clone verified on $BaseUrl" -ForegroundColor Green
    exit 0
} else {
    Write-Host "FAIL: Fresh clone verification failed" -ForegroundColor Red
    exit 1
}
