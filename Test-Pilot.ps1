$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$pilot = Join-Path $PSScriptRoot 'pilot.py'
$config = Join-Path $PSScriptRoot 'pilot.local.json'

$cb = Get-Credential -Message 'Codebeamer TEST username and password'
$jira = Get-Credential -Message 'Jira account email and API token'
if (-not $cb -or -not $jira) { throw 'Both API credentials are required.' }

$values = @{
    ETRAIR_CB_USER = $cb.UserName
    ETRAIR_CB_PASSWORD = $cb.GetNetworkCredential().Password
    ETRAIR_JIRA_USER = $jira.UserName
    ETRAIR_JIRA_TOKEN = $jira.GetNetworkCredential().Password
}
$previous = @{}
try {
    foreach ($name in $values.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
    & $python $pilot $config --preflight
    $result = $LASTEXITCODE
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
exit $result
