# SupoClip Studio setup for Windows (PowerShell 5.1+).
#
#   .\scripts\studio-setup.ps1 init      create .env (random secrets, your API keys), folders
#   .\scripts\studio-setup.ps1 start     build and start everything (first time: 15-30 min)
#   .\scripts\studio-setup.ps1 connect   after you made your account in the web app: link the MCP to it
#   .\scripts\studio-setup.ps1 status    show the containers
#
# Run it from the repo folder. Nothing here prints your API keys.
param([Parameter(Position = 0)][string]$Command = "help")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$EnvFile = Join-Path $Root ".env"
$Utf8 = New-Object System.Text.UTF8Encoding($false)
# container name of the database (override only if you renamed the containers)
$Pg = if ($env:SUPOCLIP_POSTGRES_CONTAINER) { $env:SUPOCLIP_POSTGRES_CONTAINER } else { "supoclip-postgres" }

function New-Secret {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
}

function Set-EnvValue([string]$Key, [string]$Value) {
    $lines = [System.Collections.Generic.List[string]]::new()
    if (Test-Path $EnvFile) { $lines.AddRange([string[]][IO.File]::ReadAllLines($EnvFile)) }
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$([regex]::Escape($Key))=") { $lines[$i] = "$Key=$Value"; $found = $true }
    }
    if (-not $found) { $lines.Add("$Key=$Value") }
    [IO.File]::WriteAllLines($EnvFile, $lines, $Utf8)
}

function Get-EnvValue([string]$Key) {
    if (-not (Test-Path $EnvFile)) { return "" }
    foreach ($l in [IO.File]::ReadAllLines($EnvFile)) {
        if ($l -match "^\s*$([regex]::Escape($Key))=(.*)$") { return $Matches[1].Trim() }
    }
    return ""
}

function Read-Secret([string]$Prompt) {
    $s = Read-Host -AsSecureString $Prompt
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

function Test-Docker {
    docker version --format "{{.Server.Version}}" *> $null
    if ($LASTEXITCODE -ne 0) { throw "Docker is not running. Start Docker Desktop, wait until it says 'Engine running', then try again." }
}

switch ($Command) {
    "init" {
        foreach ($d in "inbox", "output", "output\studio", "output\supoclip") { New-Item -ItemType Directory -Force (Join-Path $Root $d) | Out-Null }
        if (Test-Path $EnvFile) {
            Write-Host ".env already exists; keeping it. (Delete it first to start over.)" -ForegroundColor Yellow
        } else {
            Copy-Item (Join-Path $Root ".env.example") $EnvFile
            foreach ($k in "BETTER_AUTH_SECRET", "BACKEND_AUTH_SECRET", "APP_SETTINGS_ENCRYPTION_KEY") { Set-EnvValue $k (New-Secret) }
            Write-Host "Created .env with fresh random secrets." -ForegroundColor Green
        }
        # self-hosting defaults for one person on one computer
        Set-EnvValue "SELF_HOST" "true"
        Set-EnvValue "WORKFLOWS_ACCESS" "all"
        Set-EnvValue "BACKEND_CPU_ONLY" "true"
        Set-EnvValue "TRANSCRIPTION_PROVIDER" "assemblyai"
        Set-EnvValue "MEDIA_STORAGE" "local"
        Set-EnvValue "YOUTUBE_MAX_HEIGHT" "1080"   # Full HD sources and clips
        Set-EnvValue "SUPOCLIP_MCP_REQUIRE_BEARER_AUTH" "false"
        Set-EnvValue "SUPOCLIP_MCP_PUBLIC_URL" "http://localhost:9100"
        Set-EnvValue "SUPOCLIP_APP_URL" "http://localhost:3107"

        if (-not (Get-EnvValue "ASSEMBLY_AI_API_KEY")) {
            Write-Host "`nAssemblyAI turns speech into text with word timings (new accounts get free credits): https://www.assemblyai.com/"
            $k = Read-Secret "Paste your AssemblyAI API key (input is hidden)"
            if ($k) { Set-EnvValue "ASSEMBLY_AI_API_KEY" $k.Trim() }
        }
        Write-Host "`nWhich AI picks the clips?"
        Write-Host "  1) Google Gemini (has a free tier)   https://aistudio.google.com/apikey"
        Write-Host "  2) OpenAI                            https://platform.openai.com/api-keys"
        Write-Host "  3) Anthropic Claude                  https://console.anthropic.com/"
        Write-Host "  4) OpenRouter (many models)          https://openrouter.ai/keys"
        Write-Host "  5) keep what .env already has"
        $choice = Read-Host "Choose 1-5"
        $map = @{
            "1" = @("GOOGLE_API_KEY", "google-gla:gemini-3-flash-preview");
            "2" = @("OPENAI_API_KEY", "openai:gpt-5.2");
            "3" = @("ANTHROPIC_API_KEY", "anthropic:claude-sonnet-5-5");
            "4" = @("OPENROUTER_API_KEY", "openrouter:anthropic/claude-sonnet-5.5")
        }
        if ($map.ContainsKey($choice)) {
            $k = Read-Secret "Paste your $($map[$choice][0]) (input is hidden)"
            if ($k) { Set-EnvValue $map[$choice][0] $k.Trim() }
            Set-EnvValue "LLM" $map[$choice][1]
        }
        Write-Host "`nDone. Next: .\scripts\studio-setup.ps1 start" -ForegroundColor Green
    }
    "start" {
        Test-Docker
        if (-not (Test-Path $EnvFile)) { throw "No .env yet. Run: .\scripts\studio-setup.ps1 init" }
        foreach ($d in "inbox", "output\studio", "output\supoclip") { New-Item -ItemType Directory -Force (Join-Path $Root $d) | Out-Null }
        docker compose up -d --build
        if ($LASTEXITCODE -ne 0) { throw "docker compose failed (see above)." }
        Write-Host "`nStarting. Open http://localhost:3107 in a minute or two and create your account." -ForegroundColor Green
        Write-Host "Then run: .\scripts\studio-setup.ps1 connect"
    }
    "connect" {
        Test-Docker
        $rows = docker exec $Pg psql -U supoclip -d supoclip -At -F "|" -c 'select id, email from users order by email'
        if ($LASTEXITCODE -ne 0 -or -not $rows) { throw "No account found yet. Open http://localhost:3107, sign up, then run this again." }
        $users = @($rows | Where-Object { $_ -match "\|" })
        $pick = $users[0]
        if ($users.Count -gt 1) {
            for ($i = 0; $i -lt $users.Count; $i++) { Write-Host "  $($i + 1)) $(($users[$i] -split '\|')[1])" }
            $n = [int](Read-Host "Which account should Claude use? (number)")
            $pick = $users[$n - 1]
        }
        $id = ($pick -split "\|")[0].Trim()
        Set-EnvValue "SUPOCLIP_USER_ID" $id
        # workflows (series/topic/recap/trailer and free-text instructions) on for this install
        docker exec $Pg psql -U supoclip -d supoclip -c "update feature_flags set web_enabled = true where key = 'workflows';" | Out-Null
        docker compose up -d mcp | Out-Null
        Write-Host "Linked the MCP to $(($pick -split '\|')[1])." -ForegroundColor Green
        Write-Host "Claude Code: open this folder and approve the 'supoclip' server (.mcp.json). Other apps: see docs/studio.md."
    }
    "status" { Test-Docker; docker compose ps }
    default {
        Write-Host "usage: .\scripts\studio-setup.ps1 init | start | connect | status"
    }
}
