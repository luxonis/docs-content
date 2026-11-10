param(
  [string]$Command = "develop"
)

$ErrorActionPreference = "Stop"

function Resolve-RepoPath([string]$PathValue) {
  $expanded = [Environment]::ExpandEnvironmentVariables($PathValue)
  if ([System.IO.Path]::IsPathRooted($expanded)) {
    return [System.IO.Path]::GetFullPath($expanded)
  }
  return [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $expanded))
}

function Test-RuntimeRepo([string]$PathValue) {
  return (Test-Path (Join-Path $PathValue "package.json")) -and
    (Test-Path (Join-Path $PathValue "tools\dev-worker-local-files.mjs"))
}

function Try-InitializeRuntimeSubmodule([string]$ContentDir) {
  if ($env:DOCS_SKIP_RUNTIME_UPDATE -eq "1") {
    Write-Host "DOCS_SKIP_RUNTIME_UPDATE=1; skipping runtime submodule update"
    return
  }

  $runtimePath = Join-Path $ContentDir "runtime"
  try {
    & git submodule update --init --depth 1 runtime | ForEach-Object { Write-Host $_ }
    if (Test-RuntimeRepo $runtimePath) {
      $status = git -C $runtimePath status --porcelain
      if ([string]::IsNullOrWhiteSpace($status)) {
        & git submodule update --remote --checkout --depth 1 runtime | ForEach-Object { Write-Host $_ }
      } else {
        Write-Host "runtime submodule has local changes; skipping automatic update"
      }
    }
  } catch {
    Write-Host "Could not initialize runtime submodule: $($_.Exception.Message)"
  }
}

function Find-RuntimeDir([string]$ContentDir) {
  if (-not [string]::IsNullOrWhiteSpace($env:DOCS_RUNTIME_DIR)) {
    $configured = Resolve-RepoPath $env:DOCS_RUNTIME_DIR
    if (Test-RuntimeRepo $configured) {
      return $configured
    }
    throw "DOCS_RUNTIME_DIR does not point to a docs-runtime checkout: $configured"
  }

  $runtimeSubmodule = Join-Path $ContentDir "runtime"
  if (Test-RuntimeRepo $runtimeSubmodule) {
    return $runtimeSubmodule
  }

  $siblingRuntime = [System.IO.Path]::GetFullPath((Join-Path $ContentDir "..\docs-runtime"))
  if (Test-RuntimeRepo $siblingRuntime) {
    Write-Host "Using sibling docs-runtime checkout: $siblingRuntime"
    return $siblingRuntime
  }

  $null = Try-InitializeRuntimeSubmodule $ContentDir
  if (Test-RuntimeRepo $runtimeSubmodule) {
    return $runtimeSubmodule
  }

  throw "Missing docs runtime repo. Initialize runtime/ or set DOCS_RUNTIME_DIR."
}

if ($Command -ne "develop") {
  Write-Error "Unsupported command: $Command. This wrapper supports: .\start.win.ps1 develop"
  exit 1
}

$contentDir = (Get-Location).Path
$runtimeDir = Find-RuntimeDir $contentDir
$port = if ([string]::IsNullOrWhiteSpace($env:PORT)) { "3000" } else { $env:PORT }

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  throw "Node.js 22+ is required for the Windows dev server path."
}

if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
  throw "npm is required for the Windows dev server path."
}

if (-not (Test-Path (Join-Path $runtimeDir "node_modules\@shadow-panda\preset"))) {
  Write-Host "Installing runtime dependencies..."
  npm.cmd ci --prefix $runtimeDir
}

# The content bundle build (scripts/build-bundle.mjs) imports content dependencies.
if (-not (Test-Path (Join-Path $contentDir "node_modules\.package-lock.json"))) {
  Write-Host "Installing content dependencies..."
  npm.cmd ci --prefix $contentDir
}

$env:DOCS_CONTENT_DIR = $contentDir
$env:PORT = $port
if ([string]::IsNullOrWhiteSpace($env:CONTENT_RELEASE_ID)) {
  $env:CONTENT_RELEASE_ID = "local"
}

Set-Location $runtimeDir
$launcher = @"
import childProcess from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const originalSpawn = childProcess.spawn;
const windowsCommandMap = new Map([
  ['npm', 'npm.cmd'],
  ['npx', 'npx.cmd'],
]);

childProcess.spawn = function spawnWithWindowsNpm(command, args, options = {}) {
  const mappedCommand = windowsCommandMap.get(command) ?? command;
  const needsShell = /\.(cmd|bat)$/i.test(mappedCommand);
  return originalSpawn.call(this, mappedCommand, args, {
    ...options,
    shell: options.shell ?? needsShell,
  });
};

syncBuiltinESMExports();

const runtimeDir = path.resolve(process.argv[1]);
const entrypoint = path.join(runtimeDir, 'tools', 'dev-worker-local-files.mjs');
await import(pathToFileURL(entrypoint).href);
"@
node --input-type=module --eval $launcher $runtimeDir
exit $LASTEXITCODE