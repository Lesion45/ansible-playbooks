$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    $opensslCommand = Get-Command openssl -ErrorAction SilentlyContinue
    $opensslPath = if ($opensslCommand) { $opensslCommand.Source } else { Join-Path $env:ProgramFiles 'Git\usr\bin\openssl.exe' }
    if (-not (Test-Path -LiteralPath $opensslPath)) { throw 'Install OpenSSL or Git for Windows, then run this script again.' }
    if (-not (Test-Path -LiteralPath '.env')) {
        $randomBytes = New-Object byte[] 24
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($randomBytes) } finally { $rng.Dispose() }
        $password = ([BitConverter]::ToString($randomBytes)).Replace('-', '').ToLowerInvariant()
        $content = "COMPOSE_PROJECT_NAME=devops-stack`nDB_PASSWORD=$password`nHTTPS_PORT=8443`nHTTP_PORT=8080`nADMINER_PORT=8081`n"
        [IO.File]::WriteAllText((Join-Path $projectRoot '.env'), $content, (New-Object Text.UTF8Encoding $false))
        Write-Host 'Created .env with a random database password.'
    }
    $sslDir = Join-Path $projectRoot 'nginx\ssl'
    [IO.Directory]::CreateDirectory($sslDir) | Out-Null
    $key = Join-Path $sslDir 'server.key'
    $cert = Join-Path $sslDir 'server.crt'
    if (-not ((Test-Path -LiteralPath $key) -and (Test-Path -LiteralPath $cert))) {
        & $opensslPath req -x509 -nodes -newkey rsa:2048 -days 365 -keyout $key -out $cert -subj '/CN=devops-stack.local' -addext 'subjectAltName=DNS:devops-stack.local,DNS:localhost,IP:127.0.0.1'
        if ($LASTEXITCODE -ne 0) { throw 'Certificate generation failed.' }
    }
    docker compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Compose validation failed.' }
    Write-Host 'Prepared. To deploy explicitly: docker compose up -d --build --wait'
} finally {
    Pop-Location
}
