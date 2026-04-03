Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
$composeFile = Join-Path $scriptDir "docker-compose.dev.yml"

if (-not (Test-Path $composeFile)) {
    throw "Could not find docker-compose.dev.yml at $composeFile"
}

try {
    & docker compose version | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw
    }
} catch {
    throw "docker compose is not available. Install Docker Desktop and make sure 'docker compose' works from PowerShell."
}

$branchName = ""
try {
    $branchName = (& git -C $repoRoot branch --show-current 2>$null).Trim()
} catch {
    $branchName = ""
}

if ([string]::IsNullOrWhiteSpace($branchName)) {
    $branchName = "dev"
}

$safeBranchName = $branchName.ToLowerInvariant() -replace "[^a-z0-9_-]+", "-"
$safeBranchName = $safeBranchName.Trim("-_")
if ([string]::IsNullOrWhiteSpace($safeBranchName)) {
    $safeBranchName = "dev"
}

$projectName = "cms-$safeBranchName"

Push-Location $repoRoot
try {
    Write-Host "Starting CMS dev database with project '$projectName'..."
    & docker compose -p $projectName -f $composeFile up -d devdb
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to start the dev database container."
    }

    Write-Host "Creating default admin and importing con_test demo data..."
    & docker compose -p $projectName -f $composeFile run --build --rm devcms bash /home/cmsuser/src/docker/windows/setup-demo.sh
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }

    Write-Host ""
    Write-Host "Demo setup finished."
    Write-Host "Admin URL:  http://localhost:8889"
    Write-Host "Contest URL: http://localhost:8888"
    Write-Host "Login: admin / admin123"
} finally {
    Pop-Location
}
