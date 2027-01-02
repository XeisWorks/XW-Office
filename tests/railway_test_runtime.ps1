# Run in a fresh PowerShell process. The mock rejects all other API calls.
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '..\scripts\railway_test_runtime.ps1'
$env:LOCALAPPDATA = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
[IO.Directory]::CreateDirectory($env:LOCALAPPDATA) | Out-Null
$inventory = Join-Path $env:LOCALAPPDATA 'test.json'
$project = 'd2212fa5-7bcc-457f-a767-fd0d24259cf5'
$environmentId = '7ce9ce73-9556-453c-be4d-4d185166b2ab'
$services = foreach ($name in 'reisekosten-postgres','TravelCalc') {
    [pscustomobject]@{ name=$name; id=[guid]::NewGuid().ToString(); repo=$null; branch=$null; image=$null }
}
$services[1].repo = 'example/test'
$services[1].branch = 'main'
$policy = @{ scope='TravelCalc-E2E'; projectId=$project; environmentId=$environmentId; name='e2e'; services=$services }
@{ environments=@($policy) } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $inventory
$opts = @{
    Scope='TravelCalc-E2E'; Inventory=$inventory; WindowId=[guid]::NewGuid().ToString()
    Owner='runner'; UntilUtc=[DateTimeOffset]::UtcNow.AddHours(1).ToString('yyyy-MM-ddTHH:mm:ssZ')
    ReadinessProbe={ $true }; TimeoutSeconds=1
}

function Reset-Fixture {
    $global:writes = @()
    $global:reads = 0
    $global:fail = ''
    $global:nodes = foreach ($service in $services) {
        $deployment = [pscustomobject]@{
            id=[guid]::NewGuid().ToString(); status='SUCCESS'; deploymentStopped=$true
            instances=@([pscustomobject]@{status='STOPPED'})
        }
        [pscustomobject]@{
            serviceName=$service.name; serviceId=$service.id; environmentId=$environmentId
            source=@{repo=$service.repo;image=$null}; latestDeployment=$deployment; activeDeployments=@($deployment)
        }
    }
    $global:trigger = @{serviceId=$services[1].id; repository='example/test'; branch='main'}
    $global:fixture = @{
        id=$environmentId; name='e2e'; projectId=$project
        deploymentTriggers=@{ edges=@(@{node=$trigger}) }
        serviceInstances=@{ edges=@($nodes | ForEach-Object { @{node=$_} }) }
    }
}

function Get-MockEnvironment {
    $global:reads++
    if ($fail -eq 'denied') { return '{"errors":[{}]}' }
    if ($fail -eq 'race' -and $reads -eq 3) { $nodes[1].latestDeployment.id = [guid]::NewGuid().ToString() }
    return (@{data=@{environment=$fixture}} | ConvertTo-Json -Depth 12 -Compress)
}

function Set-MockState($Node, $Stop) {
    $Node.latestDeployment.deploymentStopped = $Stop
    $Node.latestDeployment.instances[0].status = if ($Stop) { 'STOPPED' } else { 'RUNNING' }
}

function railway {
    $global:LASTEXITCODE = 0
    $query = $args[2]
    $id = $args[-1].Substring(3)
    if ($query.StartsWith('query TestEnvironment') -and $id -eq $environmentId) { return Get-MockEnvironment }
    $node = $nodes | Where-Object { $_.latestDeployment.id -eq $id }
    if (-not $node -or -not $query.StartsWith('mutation ChangeTestRuntime')) { throw 'Unexpected operation.' }
    $global:writes += $node.serviceName
    $stop = $query.Contains('deploymentStop')
    $op = if ($stop) { 'deploymentStop' } else { 'deploymentRestart' }
    if ($fail -eq $node.serviceName) { return '{"errors":[{}]}' }
    if ($fail -ne 'timeout') { Set-MockState $node $stop }
    return (@{data=@{$op=$true}} | ConvertTo-Json -Compress)
}

function Reject([scriptblock]$Call, $ExpectedWrites=0) {
    $rejected = $false
    try { & $Call | Out-Null } catch { $rejected = $true }
    if (-not $rejected -or $writes.Count -ne $ExpectedWrites) { throw "Unexpected rejection or writes: $Call" }
}

function Assert-Order([string]$Expected) {
    if (($writes -join ',') -ne $Expected) { throw "Wrong order: $writes" }
}

foreach ($case in 'project','production','id','duplicate','unknown','dev','denied','rollout','empty','sleep','history','flag','missing') {
    Reset-Fixture
    switch ($case) {
        'project' { $fixture.projectId = [guid]::NewGuid().ToString() }
        'production' { $fixture.name = 'production' }
        'id' { $nodes[0].serviceId = [guid]::NewGuid().ToString() }
        'duplicate' { $nodes[1].serviceName = $nodes[0].serviceName }
        'unknown' { $fixture.serviceInstances.edges += @{node=$nodes[0]} }
        'dev' { $trigger.branch='development' }
        'denied' { $fail='denied' }
        'rollout' { $nodes[0].activeDeployments += $nodes[0].latestDeployment }
        'empty' { $nodes[0].latestDeployment.instances = @() }
        'sleep' { $nodes[0].latestDeployment.status='SLEEPING' }
        'history' { $nodes[0].latestDeployment.status='FAILED' }
        'flag' { $nodes[0].latestDeployment.deploymentStopped=$null }
        'missing' { $nodes[0].latestDeployment=$null }
    }
    Reject { & $runtime @opts -Action Resume }
}
Reset-Fixture
& $runtime @opts -Action Resume -WhatIf
Assert-Order ''
$expiry = $opts.UntilUtc
$opts.UntilUtc = '2027-03-28T02:30:00+01:00'
Reject { & $runtime @opts -Action Resume }
$opts.UntilUtc = $expiry
$fail='TravelCalc'
Reject { & $runtime @opts -Action Resume } 2
$fail=''
& $runtime @opts -Action Resume | Out-Null
Assert-Order 'reisekosten-postgres,TravelCalc,TravelCalc'
& $runtime @opts -Action Resume | Out-Null
$opts.UntilUtc = ([DateTimeOffset]::UtcNow.AddHours(2).ToString('yyyy-MM-ddTHH:mm:ssZ'))
& $runtime @opts -Action Extend
$original = $opts.WindowId
$opts.WindowId = [guid]::NewGuid().ToString()
Reject { & $runtime @opts -Action Pause -InactiveConfirmed } 3
$opts.WindowId = $original
Reject { & $runtime @opts -Action Pause } 3
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
Assert-Order 'reisekosten-postgres,TravelCalc,TravelCalc,TravelCalc,reisekosten-postgres'
Reset-Fixture
$nodes[0].latestDeployment.deploymentStopped=$false
$nodes[0].latestDeployment.instances[0].status='RUNNING'
& $runtime @opts -Action Resume | Out-Null
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
Assert-Order 'TravelCalc,TravelCalc'
Reset-Fixture
$fail='timeout'
Reject { & $runtime @opts -Action Resume } 1
$fail=''
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
$windowPath = Join-Path $env:LOCALAPPDATA 'XeisWorks\RailwayTestWindows\TravelCalc-E2E.json'
Reset-Fixture
Set-MockState $nodes[1] $false
Reject { & $runtime @opts -Action Resume }
if (Test-Path $windowPath) { throw 'Unexpected journal for inconsistent state.' }

Reset-Fixture
& $runtime @opts -Action Resume | Out-Null
$opts.UntilUtc = [DateTimeOffset]::UtcNow.AddHours(3).ToString('yyyy-MM-ddTHH:mm:ssZ')
$initialJournal = Get-Content -Raw -LiteralPath $windowPath
$deployment = $nodes[1].latestDeployment.id
$nodes[1].latestDeployment.id = [guid]::NewGuid().ToString()
$notices = @()
& $runtime @opts -Action Check -WarningVariable notices -WarningAction SilentlyContinue | Out-Null
if (-not $notices.Count) { throw 'Missing deployment warning.' }
Reject { & $runtime @opts -Action Extend } 2
Reject { & $runtime @opts -Action Pause -InactiveConfirmed } 2
if ((Get-Content -Raw -LiteralPath $windowPath) -cne $initialJournal) { throw 'Journal changed.' }
$nodes[1].latestDeployment.id = $deployment

foreach ($case in 'unknown','duplicate','missing','foreign','unowned') {
    $record = $initialJournal | ConvertFrom-Json
    switch ($case) {
        'unknown' { $record.Baseline[0].State = 'Unknown' }
        'duplicate' { $record.Baseline[1] = $record.Baseline[0] }
        'missing' { $record.Baseline = @($record.Baseline[0]) }
        'foreign' { $record.Started += 'foreign' }
        'unowned' { $record.Started = @('reisekosten-postgres') }
    }
    [IO.File]::WriteAllText($windowPath, ($record | ConvertTo-Json -Depth 6))
    Reject { & $runtime @opts -Action Pause -InactiveConfirmed } 2
}
[IO.File]::WriteAllText($windowPath, $initialJournal)
$lock = [IO.File]::Open("$windowPath.lock", 'Open', 'ReadWrite', 'None')
try { Reject { & $runtime @opts -Action Extend } 2 } finally { $lock.Dispose() }
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
Assert-Order 'reisekosten-postgres,TravelCalc,TravelCalc,reisekosten-postgres'

Reset-Fixture
$fail = 'TravelCalc'
Reject { & $runtime @opts -Action Resume } 2
$fail = ''
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
Assert-Order 'reisekosten-postgres,TravelCalc,reisekosten-postgres'
if (Test-Path $windowPath) { throw 'Incomplete cleanup after partial start.' }

Reset-Fixture
$opts.ReadinessProbe = { $false }
Reject { & $runtime @opts -Action Resume } 1
Assert-Order 'reisekosten-postgres'
$opts.ReadinessProbe = { $true }
& $runtime @opts -Action Pause -InactiveConfirmed | Out-Null
Assert-Order 'reisekosten-postgres,reisekosten-postgres'

Reset-Fixture
$fail='race'
Reject { & $runtime @opts -Action Resume }
'Railway runtime scenarios passed.'
