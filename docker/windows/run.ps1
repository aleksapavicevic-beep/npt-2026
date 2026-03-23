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

$containerScript = @'
set -euo pipefail

wait-for-it devdb:5432 -- true

if ! psql --host=devdb --username=postgres --dbname=postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'cmsdb'" | grep -qx 1; then
    createdb --host=devdb --username=postgres cmsdb
fi

if ! psql --host=devdb --username=postgres --dbname=cmsdb -tAc "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'contests'" | grep -qx 1; then
    cmsInitDB
fi

cmsLogService 0 &
exec cmsResourceService -a ALL 0
'@
$containerScript = ($containerScript -split "`r?`n") -join "`n"

Push-Location $repoRoot
try {
    Write-Host "Starting CMS dev database with project '$projectName'..."
    & docker compose -p $projectName -f $composeFile up -d devdb
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to start the dev database container."
    }

    Write-Host "CMS URLs:"
    Write-Host "  Contest: http://localhost:8888"
    Write-Host "  Admin:   http://localhost:8889"
    Write-Host ""
    Write-Host "Press Ctrl+C to stop the foreground CMS container."

    & docker compose -p $projectName -f $composeFile run --build --rm --service-ports devcms bash -lc $containerScript
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
