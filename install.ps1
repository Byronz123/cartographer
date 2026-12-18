# Install or update Cartographer with one command (Windows PowerShell 5.1+ or PowerShell 7).
#
#   irm https://raw.githubusercontent.com/Byronz123/cartographer/main/install.ps1 | iex
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Byronz123/cartographer/main/install.ps1))) -Project .
#
# Parameters mirror install.sh: -Dir, -Project, -Agents, -Enforce, -Ref.
# Needs git and Python 3.8+. Only touches the skill folder and, with -Project, the agent
# rule files install_agents.py names (its --remove undoes them).
param(
    [string]$Dir = "",
    [string]$Project = "",
    [string]$Agents = "auto",
    [switch]$Enforce,
    [string]$Ref = ""
)
$ErrorActionPreference = "Stop"
$Repo = if ($env:CARTOGRAPHER_REPO) { $env:CARTOGRAPHER_REPO } else { "https://github.com/Byronz123/cartographer.git" }

# throw, never exit: under `irm | iex` exit would close the user's PowerShell window
function Fail($msg) { throw "cartographer install: $msg" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git is required" }
$Py = $null
foreach ($cand in @("py", "python", "python3")) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) {
        $args3 = if ($cand -eq "py") { @("-3", "-c") } else { @("-c") }
        try { & $cand @args3 "import sys; sys.exit(sys.version_info < (3, 8))" 2>$null } catch { continue }
        if ($LASTEXITCODE -eq 0) { $Py = $cand; break }
    }
}
if (-not $Py) { Fail "Python 3.8 or newer is required" }
$PyArgs = if ($Py -eq "py") { @("-3") } else { @() }

if ($Project) {
    if (-not (Test-Path -LiteralPath $Project -PathType Container)) { Fail "project folder not found: $Project" }
    $Project = (Resolve-Path -LiteralPath $Project).Path
    if (-not $Dir) { $Dir = Join-Path $Project ".agents\skills\cartographer" }
}
if (-not $Dir) { $Dir = Join-Path $HOME ".claude\skills\cartographer" }

if (-not $Ref) {
    $tags = @()
    try { $tags = git ls-remote --tags --refs $Repo "v*" 2>$null | ForEach-Object { ($_ -split "refs/tags/")[1] } }
    catch { $tags = @() }
    $Ref = $tags | Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } |
        Sort-Object { [version]($_.TrimStart("v")) } | Select-Object -Last 1
    if (-not $Ref) { $Ref = "main" }
}

if (Test-Path -LiteralPath (Join-Path $Dir ".git")) {
    Write-Host "Updating $Dir to $Ref"
    git -C $Dir fetch -q --depth 1 origin $Ref
    if ($LASTEXITCODE) { Fail "could not fetch $Ref" }
    git -C $Dir checkout -q --detach FETCH_HEAD
    if ($LASTEXITCODE) { Fail "local changes in $Dir block the update" }
} elseif ((Test-Path -LiteralPath $Dir) -and (Get-ChildItem -LiteralPath $Dir -Force | Select-Object -First 1)) {
    Fail "$Dir exists and is not a Cartographer clone; move it away or pass -Dir"
} else {
    Write-Host "Installing Cartographer $Ref into $Dir"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Dir) | Out-Null
    git -c advice.detachedHead=false clone -q --depth 1 --branch $Ref $Repo $Dir
    if ($LASTEXITCODE) { Fail "could not clone $Repo at $Ref" }
}

& $Py @PyArgs (Join-Path $Dir "scripts\map_workspace.py") --version
if ($LASTEXITCODE) { Fail "the installed scripts do not run with $Py" }

if ($Project) {
    $extra = if ($Enforce) { @("--enforce") } else { @() }
    & $Py @PyArgs (Join-Path $Dir "scripts\install_agents.py") --project $Project --agents $Agents @extra
    if ($LASTEXITCODE) { Fail "install_agents.py failed" }
}

Write-Host ""
Write-Host "Done. Start your agent in a project and give it a task: it loads $Dir\SKILL.md."
if (-not $Project) { Write-Host "Other agents (Cursor, Copilot, Codex, Gemini, Cline): run again with -Project <path>." }
