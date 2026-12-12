param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$InstallerArgs
)

$ErrorActionPreference = "Stop"
$ScriptPath = Join-Path $PSScriptRoot "install.py"

if (-not $InstallerArgs -or $InstallerArgs.Count -eq 0) {
    $InstallerArgs = @("--auto")
}

python -X utf8 $ScriptPath @InstallerArgs
exit $LASTEXITCODE
