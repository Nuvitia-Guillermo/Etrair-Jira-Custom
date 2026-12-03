[CmdletBinding(DefaultParameterSetName = 'Run')]
param(
    [Parameter(ParameterSetName = 'Run')]
    [switch]$Sync,
    [Parameter(Mandatory, ParameterSetName = 'Full')]
    [switch]$FullSync,
    [Parameter(Mandatory, ParameterSetName = 'Preview')]
    [switch]$PreviewScope,
    [Parameter(ParameterSetName = 'Run')]
    [Parameter(ParameterSetName = 'Full')]
    [switch]$Audit,
    [Parameter(Mandatory, ParameterSetName = 'Save')]
    [switch]$SaveCredentials
)

$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'This launcher requires Windows.'
}
if ($Audit -and -not ($Sync -or $FullSync)) {
    throw '-Audit requires -Sync or -FullSync.'
}
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$pilot = Join-Path $PSScriptRoot 'pilot.py'
$config = Join-Path $PSScriptRoot 'pilot.local.json'
$credentialFile = Join-Path $PSScriptRoot 'pilot.credentials.local.json'
$pgRole = 'etrair_jira_pilot'

if ($SaveCredentials -or -not (Test-Path -LiteralPath $credentialFile)) {
    $cb = Get-Credential -Message 'Codebeamer TEST username and password'
    $jira = Get-Credential -Message 'Jira account email and API token'
    if (-not $cb -or -not $cb.Password.Length -or -not $jira -or -not $jira.Password.Length) {
        throw 'Both API credentials are required.'
    }
    if ($SaveCredentials -or $Sync -or $FullSync) {
        $pg = Get-Credential -UserName $pgRole -Message 'Local PostgreSQL pilot password'
        if (-not $pg -or -not $pg.Password.Length -or $pg.UserName -cne $pgRole) {
            throw "Enter the password for the PostgreSQL role $pgRole."
        }
    }
} else {
    try {
        $stored = Get-Content -Raw -LiteralPath $credentialFile | ConvertFrom-Json
        $cb = [pscredential]::new($stored.codebeamer.username, (ConvertTo-SecureString $stored.codebeamer.password))
        $jira = [pscredential]::new($stored.jira.username, (ConvertTo-SecureString $stored.jira.token))
        if ($Sync -or $FullSync) {
            if ($stored.postgresql.username -cne $pgRole) { throw 'Unexpected PostgreSQL role.' }
            $pg = [pscredential]::new($pgRole, (ConvertTo-SecureString $stored.postgresql.password))
        }
    } catch {
        throw 'Could not load the saved credentials. Use the same Windows account on this VM or run .\Test-Pilot.ps1 -SaveCredentials to replace them.'
    }
}

if ($SaveCredentials) {
    $stored = @{
        codebeamer = @{ username = $cb.UserName; password = ConvertFrom-SecureString $cb.Password }
        jira = @{ username = $jira.UserName; token = ConvertFrom-SecureString $jira.Password }
        postgresql = @{ username = $pg.UserName; password = ConvertFrom-SecureString $pg.Password }
    }
    $temporaryFile = "$credentialFile.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        $stored | ConvertTo-Json | Set-Content -LiteralPath $temporaryFile -Encoding UTF8
        if (Test-Path -LiteralPath $credentialFile) {
            [IO.File]::Replace($temporaryFile, $credentialFile, [NullString]::Value)
        } else {
            Move-Item -LiteralPath $temporaryFile -Destination $credentialFile
        }
    } finally {
        if (Test-Path -LiteralPath $temporaryFile) { Remove-Item -LiteralPath $temporaryFile }
    }
    Write-Output 'Saved Codebeamer, Jira, and PostgreSQL credentials for this Windows account.'
    return
}

$values = @{
    ETRAIR_CB_USER = $cb.UserName
    ETRAIR_CB_PASSWORD = $cb.GetNetworkCredential().Password
    ETRAIR_JIRA_USER = $jira.UserName
    ETRAIR_JIRA_TOKEN = $jira.GetNetworkCredential().Password
}
$pilotArguments = @($pilot, $config)
if ($Sync -or $FullSync) {
    $values['ETRAIR_PG_DSN'] = 'host=127.0.0.1 port=5432 dbname=etrair_jira_pilot user=etrair_jira_pilot connect_timeout=10'
    $values['PGPASSWORD'] = $pg.GetNetworkCredential().Password
} elseif ($PreviewScope) {
    $pilotArguments += '--preview-scope'
} else {
    $pilotArguments += '--preflight'
}
if ($FullSync) { $pilotArguments += '--full' }
if ($Audit) { $pilotArguments += '--audit' }
$previous = @{}
try {
    foreach ($name in $values.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
    & $python @pilotArguments
    $result = $LASTEXITCODE
} finally {
    foreach ($name in $previous.Keys) {
        if ($null -eq $previous[$name]) {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
    }
}
exit $result
