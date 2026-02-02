param(
    [string]$OutputDir = "backend/static/ref",
    [string]$JsonPath = "backend/static/learning.json"
)

Write-Host "Downloading Learning assets..." -ForegroundColor Cyan

# Resolve paths relative to repo root
# Change to repository root (parent of the scripts directory)
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $scriptDir
Set-Location $repoRoot

$absOut = Resolve-Path -Path $OutputDir -ErrorAction SilentlyContinue
if (-not $absOut) {
    New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
    $absOut = Resolve-Path -Path $OutputDir
}

# Load JSON
if (-not (Test-Path $JsonPath)) {
    throw "Cannot find JSON file: $JsonPath"
}

$jsonText = Get-Content -Raw -Path $JsonPath
$data = $jsonText | ConvertFrom-Json

# Build a list of URLs to download
$downloads = @()
foreach ($pat in $data.patterns) {
    $key = $pat.key
    $i = 0
    foreach ($ex in ($pat.examples | ForEach-Object { $_ })) {
        if (-not $ex.img) { continue }
        $i++
        $ext = [System.IO.Path]::GetExtension($ex.img)
        if (-not $ext -or $ext -eq '') { $ext = '.png' }
        $fileName = "$key-$i$ext"
        $target = Join-Path $absOut $fileName
        $isLocal = ($ex.img -is [string]) -and ($ex.img -match '^/static/')
        $localSource = $null
        if ($isLocal) {
            # Map /static/... to backend/static/... under repo root
            $rel = $ex.img -replace '^/static/', 'backend/static/'
            $localSource = Join-Path $repoRoot $rel
        }
    $downloads += [PSCustomObject]@{ Key=$key; Index=$i; FileName=$fileName; Url=$ex.img; Target=$target; RelPath=("/static/ref/" + $fileName); IsLocal=$isLocal; LocalSource=$localSource; Success=$false }
    }
}

# Download or copy files
$ProgressPreference = 'SilentlyContinue'
foreach ($d in $downloads) {
    try {
        Write-Host "-> $($d.Url)" -ForegroundColor DarkGray
        if ($d.IsLocal) {
            if (Test-Path -LiteralPath $d.LocalSource) {
                Copy-Item -LiteralPath $d.LocalSource -Destination $d.Target -Force
                $d.Success = $true
            } else {
                # Fallback if JSON already points to /static/ref: try existing assets/patterns
                $fallback = Join-Path $repoRoot (Join-Path 'backend/static/assets/patterns' $d.FileName)
                if (Test-Path -LiteralPath $fallback) {
                    Copy-Item -LiteralPath $fallback -Destination $d.Target -Force
                    $d.Success = $true
                } else {
                    Write-Warning "Local source not found: $($d.LocalSource) and fallback not found: $fallback"
                }
            }
        } else {
            Invoke-WebRequest -Uri $d.Url -OutFile $d.Target -UseBasicParsing -ErrorAction Stop
            $d.Success = $true
        }
    } catch {
        Write-Warning "Failed to fetch: $($d.Url) => $($_.Exception.Message)"
        $d.Success = Test-Path -LiteralPath $d.Target
    }
}

# Rewrite JSON to use local paths
foreach ($pat in $data.patterns) {
    $key = $pat.key
    $i = 0
    foreach ($ex in ($pat.examples | ForEach-Object { $_ })) {
        $i++
        $match = $downloads | Where-Object { $_.Key -eq $key -and $_.Index -eq $i }
        if ($match -and $match.Success -and (Test-Path -LiteralPath $match.Target)) {
            $ex.img = $match.RelPath
        } else {
            # leave original value if copy/download failed
        }
    }
}

# Save updated JSON
$updated = $data | ConvertTo-Json -Depth 6
$updated | Set-Content -Path $JsonPath -Encoding UTF8

Write-Host "Done. Assets at: $($absOut.Path)" -ForegroundColor Green