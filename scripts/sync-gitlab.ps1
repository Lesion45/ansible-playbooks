param(
    [string]$SourceRepo = (Split-Path -Parent $PSScriptRoot),
    [Parameter(Mandatory = $true)][string]$Destination,
    [string]$GitLabUrl = 'git@192.168.0.202:devops-stack/devops-stack.git',
    [switch]$Push
)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Destination) {
    throw 'Destination must be a new directory; existing work is never overwritten.'
}
& git -C $SourceRepo diff --quiet
if ($LASTEXITCODE -ne 0) { throw 'Commit source changes first.' }
& git -C $SourceRepo diff --cached --quiet
if ($LASTEXITCODE -ne 0) { throw 'Commit staged source changes first.' }
$tracked = & git -C $SourceRepo ls-files
if ($LASTEXITCODE -ne 0) { throw 'Cannot read source tracked files.' }
& git clone --branch main -- $GitLabUrl $Destination
if ($LASTEXITCODE -ne 0) { throw 'GitLab clone failed; check VPN, SSH key and host fingerprint.' }
foreach ($relative in $tracked) {
    $source = Join-Path $SourceRepo $relative
    $target = Join-Path $Destination $relative
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath $source -Destination $target
}
& git -C $Destination add --all
if ($LASTEXITCODE -ne 0) { throw 'git add failed.' }
& git -C $Destination diff --cached --quiet
if ($LASTEXITCODE -eq 1) {
    & git -C $Destination commit -m 'Add verified CI pipeline and deployment scenarios for practice 3'
    if ($LASTEXITCODE -ne 0) { throw 'Commit failed.' }
} elseif ($LASTEXITCODE -ne 0) { throw 'Cannot inspect staged changes.' }
& git -C $Destination log -1 --oneline
if ($Push) {
    & git -C $Destination push origin main
    if ($LASTEXITCODE -ne 0) { throw 'Push failed; no force push was attempted.' }
} else {
    Write-Output "Prepared local GitLab checkout: $Destination"
    Write-Output "After review: git -C `"$Destination`" push origin main"
}
