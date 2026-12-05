<#
.SYNOPSIS
    The project's task runner on Windows.

.DESCRIPTION
    Every command CI runs, runnable locally with the same arguments, so a red
    build is reproducible without reading the workflow. There is no Makefile:
    the host here is Windows, and a second copy of these commands in a second
    syntax is a second thing to keep in step.

    Each task prints the command before running it, so the transcript of a
    session is itself the evidence of what was run.

.PARAMETER Task
    The task to run. 'help' lists them.

.EXAMPLE
    ./tasks.ps1 check
    Lint, format check, types, layering, OpenAPI freshness and the test suite -
    the whole definition of done.

.EXAMPLE
    ./tasks.ps1 nocrawl
    The scope harness on its own.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Task = 'help',

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-Step {
    param([string]$Label, [scriptblock]$Body)
    Write-Host ''
    Write-Host "==> $Label" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

function Show-Help {
    Write-Host @'
Usage: ./tasks.ps1 <task> [extra args]

  install     uv sync --all-extras (from the committed uv.lock)
  lock        Re-resolve and update uv.lock
  lint        ruff check
  format      ruff format
  types       mypy --strict
  imports     lint-imports (the four layering contracts)
  test        pytest (live/browser/camoufox deselected)
  nocrawl     pytest -m nocrawl - the scope harness
  browser     The scope harness and the adapter tests with a real Chromium
  camoufox    The same with Camoufox; may skip, and prints why
  adapters    Which retrieval rungs are usable here, and which will not launch
  cov         pytest with the coverage gate
  openapi     Regenerate docs/api/openapi.json
  openapi-check  Fail if the committed OpenAPI document is stale
  migrate     alembic upgrade head
  revision    alembic revision --autogenerate -m "<message>"
  smoke       Build the app and call /healthz, /readyz, /metrics
  serve       uvicorn, reload on, bound to 127.0.0.1
  audit       pip-audit over the lockfile, then bandit over src
  check       Everything CI runs, in CI's order
  clean       Remove caches and the local database files
'@
}

switch ($Task.ToLowerInvariant()) {
    'help' { Show-Help }

    'install' { Invoke-Step 'uv sync' { uv sync --all-extras } }
    'lock' { Invoke-Step 'uv lock' { uv lock } }

    'lint' { Invoke-Step 'ruff check' { uv run ruff check @Rest . } }
    'format' { Invoke-Step 'ruff format' { uv run ruff format @Rest . } }
    'types' { Invoke-Step 'mypy --strict' { uv run mypy --strict src scripts tests migrations } }
    'imports' { Invoke-Step 'lint-imports' { uv run lint-imports } }

    'test' { Invoke-Step 'pytest' { uv run pytest @Rest } }
    'nocrawl' { Invoke-Step 'pytest -m nocrawl' { uv run pytest -m nocrawl -v @Rest } }
    'browser' {
        Invoke-Step 'pytest -m "nocrawl and browser"' { uv run pytest -m 'nocrawl and browser' -v @Rest }
        Invoke-Step 'pytest -m browser' { uv run pytest -m browser -v @Rest }
    }
    'camoufox' {
        # -rs always, so a run where Camoufox did nothing says so rather than
        # printing a row of dots that mean nothing.
        Invoke-Step 'pytest -m "nocrawl and camoufox"' { uv run pytest -m 'nocrawl and camoufox' -v -rs @Rest }
        Invoke-Step 'pytest -m camoufox' { uv run pytest -m camoufox -v -rs @Rest }
    }
    'adapters' { Invoke-Step 'robots-intel adapters' { uv run robots-intel adapters } }
    'cov' {
        Invoke-Step 'pytest --cov' {
            uv run pytest --cov --cov-report=term-missing --cov-fail-under=85 @Rest
        }
        Invoke-Step 'coverage gate: domain/robots >= 95%' {
            uv run coverage report --include="*/domain/robots/*" --fail-under=95
        }
    }

    'openapi' { Invoke-Step 'export_openapi' { uv run python scripts/export_openapi.py } }
    'openapi-check' {
        Invoke-Step 'export_openapi --check' { uv run python scripts/export_openapi.py --check }
    }

    'migrate' { Invoke-Step 'alembic upgrade head' { uv run alembic upgrade head } }
    'revision' {
        if (-not $Rest) { throw 'revision needs a message: ./tasks.ps1 revision "add exports table"' }
        Invoke-Step 'alembic revision' { uv run alembic revision --autogenerate -m $Rest[0] }
    }

    'smoke' { Invoke-Step 'smoke_check' { uv run python scripts/smoke_check.py @Rest } }
    'serve' {
        Invoke-Step 'uvicorn' {
            uv run uvicorn robots_intel.interfaces.api.app:create_app --factory `
                --host 127.0.0.1 --port 8000 --reload @Rest
        }
    }

    'audit' {
        Invoke-Step 'pip-audit' {
            uv export --format requirements-txt --all-extras --no-emit-project --no-hashes `
                -o requirements.audit.txt
            uv run pip-audit --strict -r requirements.audit.txt
        }
        Invoke-Step 'bandit' { uv run bandit -q -c pyproject.toml -r src }
    }

    'check' {
        # CI's order: the cheap checks first, so a failure surfaces fast.
        Invoke-Step 'ruff check' { uv run ruff check . }
        Invoke-Step 'ruff format --check' { uv run ruff format --check . }
        Invoke-Step 'mypy --strict' { uv run mypy --strict src scripts tests migrations }
        Invoke-Step 'lint-imports' { uv run lint-imports }
        Invoke-Step 'export_openapi --check' { uv run python scripts/export_openapi.py --check }
        Invoke-Step 'pytest -m nocrawl' { uv run pytest -m nocrawl -q }
        Invoke-Step 'pytest -m "nocrawl and browser"' { uv run pytest -m 'nocrawl and browser' -q }
        Invoke-Step 'pytest -m "nocrawl and camoufox"' { uv run pytest -m 'nocrawl and camoufox' -q -rs }
        Invoke-Step 'pytest' { uv run pytest -q }
        Write-Host ''
        Write-Host 'All checks passed.' -ForegroundColor Green
    }

    'clean' {
        foreach ($path in '.mypy_cache', '.ruff_cache', '.pytest_cache', '.hypothesis',
            '.import_linter_cache', '.coverage', 'requirements.audit.txt') {
            if (Test-Path -LiteralPath $path) {
                Write-Host "removing $path"
                Remove-Item -LiteralPath $path -Recurse -Force
            }
        }
        Get-ChildItem -Path 'var' -Filter '*.db*' -ErrorAction SilentlyContinue |
            ForEach-Object {
                Write-Host "removing $($_.FullName)"
                Remove-Item -LiteralPath $_.FullName -Force
            }
        Get-ChildItem -Path 'src', 'tests', 'scripts' -Filter '__pycache__' -Recurse -Directory `
            -ErrorAction SilentlyContinue |
            ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    }

    default {
        Write-Host "Unknown task '$Task'." -ForegroundColor Red
        Show-Help
        exit 2
    }
}
