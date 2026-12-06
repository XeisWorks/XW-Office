<#
.SYNOPSIS
    Kontrolliertes Source-Update fuer XW-Office, gemeinsam mit dem GUI-Start.
.DESCRIPTION
    Der Python-Lifecycle prueft aktive Office-/Druckcenter-Instanzen, main,
    Upstream, Arbeitsbaum und Fast-Forward. Abhaengigkeiten und Smoke-Preflight
    werden auch nach zuvor unterbrochenen Updates erneut geprueft.
    Exit-Codes: 0 bereit, 1 Git-/Netzwerkfehler, 2 aktive Instanz, 3 nicht bereit.
    Migrationen werden nur gemeldet, niemals automatisch ausgefuehrt.
#>
[CmdletBinding()]
param(
    [switch]$StartAfterUpdate,
    [switch]$SkipRunningCheck,
    [switch]$CheckRunningOnly,
    [string]$ExcludeProcessId = '0'
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Warning 'Lokale .venv fehlt. Bitte Ersteinrichtung durchfuehren.'
    exit 3
}
if ($SkipRunningCheck) {
    Write-Warning 'SkipRunningCheck wird aus Sicherheitsgruenden nicht mehr unterstuetzt.'
}
$arguments = @((Join-Path $PSScriptRoot 'xw_desktop_lifecycle.py'), '--exclude', $ExcludeProcessId)
if ($CheckRunningOnly) { $arguments += '--check-only' }
& $Python @arguments
$result = $LASTEXITCODE
if ($result -eq 0 -and $StartAfterUpdate -and -not $CheckRunningOnly) {
    # Immer Doppler verwenden; keine zweite Update-Abfrage.
    $env:XW_OFFICE_SKIP_UPDATE_CHECK = '1'
    Start-Process -FilePath (Join-Path $RepoRoot '.venv\Scripts\pythonw.exe') `
        -ArgumentList @('"' + (Join-Path $PSScriptRoot 'xw_doppler_bootstrap.pyw') + '"', 'office') `
        -WorkingDirectory $RepoRoot -WindowStyle Hidden
}
exit $result
