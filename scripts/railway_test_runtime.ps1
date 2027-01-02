[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidateSet('MusikHeroes-Staging', 'EDU-Staging', 'Flow-Restore-Drill', 'TravelCalc-E2E', 'TravelCalc-Staging')]
    [string]$Scope,

    [ValidateSet('Status', 'Pause', 'Resume', 'Extend', 'Check')]
    [string]$Action = 'Status',

    [string]$Inventory,
    [string]$WindowId,
    [string]$UntilUtc,
    [string]$Owner,
    [switch]$InactiveConfirmed,
    [switch]$AdoptRunning,
    [scriptblock]$ReadinessProbe,
    [ValidateRange(1, 120)]
    [int]$TimeoutSeconds = 120
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$targets = @{
    'MusikHeroes-Staging' = @{
        ProjectId = '721a2e13-ceaa-4b53-a744-fea13a20eb81'
        EnvironmentId = 'cb68e18f-880b-4e76-957b-851aba1c300f'
        Name = 'staging'
        Services = @('staging-postgres', 'staging-redis', 'staging-idp-mysql', 'staging-commerce-mysql',
            'staging-idp', 'staging-commerce-bridge', 'staging-otel-collector', 'staging-prometheus',
            'staging-api', 'staging-worker', 'staging-admin-web', 'staging-admin-gateway')
    }
    'EDU-Staging' = @{
        ProjectId = '69fa88ab-9eb9-413a-b5b5-3741dc25b43a'
        EnvironmentId = '13fde1e9-fe0b-4c56-8dbe-3ad2c23b1560'
        Name = 'staging'
        Services = @('MySQL', 'edu-bridge')
    }
    'Flow-Restore-Drill' = @{
        ProjectId = 'ddf20796-2f0b-4903-9cc8-977c3b744c6f'
        EnvironmentId = '312b4d87-b173-4932-b0fa-dcde5a196181'
        Name = 'production'
        Services = @('Postgres', 'audit-drill-restore-20261112')
    }
    'TravelCalc-E2E' = @{
        ProjectId = 'd2212fa5-7bcc-457f-a767-fd0d24259cf5'
        EnvironmentId = '7ce9ce73-9556-453c-be4d-4d185166b2ab'
        Name = 'e2e'
        Services = @('reisekosten-postgres', 'TravelCalc')
    }
    'TravelCalc-Staging' = @{
        ProjectId = 'd2212fa5-7bcc-457f-a767-fd0d24259cf5'
        EnvironmentId = 'e647ba50-eab5-4905-b073-53fa390e5400'
        Name = 'staging'
        Services = @('Postgres', 'TravelCostsApp-Staging')
    }
}
$target = $targets[$Scope]

function Invoke-RailwayQuery([string]$Query, [string[]]$QueryArguments) {
    $ErrorActionPreference = 'Continue'
    $output = railway api --compact $Query @QueryArguments 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $output) {
        throw "Railway API request failed for $Scope. Check the CLI login and try Status."
    }
    $response = $output | ConvertFrom-Json -ErrorAction Stop
    if ($response.PSObject.Properties['errors']) { throw "Railway rejected the query for $Scope." }
    if (-not $response.PSObject.Properties['data'] -or -not $response.data) {
        throw "Railway did not return deployment data for $Scope."
    }
    return $response.data
}

$environmentQuery = 'query TestEnvironment($id: String!) { environment(id: $id) { id name projectId deploymentTriggers { edges { node { serviceId repository branch } } } serviceInstances { edges { node { environmentId serviceId serviceName source { repo image } latestDeployment { id status deploymentStopped instances { status } } activeDeployments { id status deploymentStopped } } } } } }'

function Get-TestPolicy {
    if (-not $Inventory) { throw 'A private inventory is required for changes.' }
    $config = Get-Content -LiteralPath $Inventory -Raw -Encoding UTF8 | ConvertFrom-Json
    $matches = @($config.environments | Where-Object { $_.PSObject.Properties['scope'] -and $_.scope -ceq $Scope })
    if ($matches.Count -ne 1) { throw "Expected one policy for $Scope." }
    $policy = $matches[0]
    Assert-Environment $policy $policy.environmentId
    return $policy
}

function Assert-Environment($Environment, $Id) {
    if ($Environment.projectId -cne $target.ProjectId) { throw "Unexpected project for $Scope." }
    if ($Id -cne $target.EnvironmentId -or $Environment.name -cne $target.Name) { throw "Unexpected environment for $Scope." }
}

function Assert-Trigger($Expected, $Triggers) {
    $matches = @($Triggers | Where-Object serviceId -eq $Expected.id)
    if ($matches.Count -gt 1) { throw 'Duplicate triggers.' }
    if ($matches.Count -eq 0) {
        if ($Expected.branch -and $Action -notin 'Status','Check') { throw "Missing trigger: $($Expected.name)" }
        return
    }
    if ($matches[0].branch -cne $Expected.branch -or $matches[0].repository -cne $Expected.repo) {
        throw "Unexpected trigger: $($Expected.name)"
    }
}

function Assert-Source($Service, $Expected) {
    $source = $Service.source
    $repo = if ($source) { $source.repo }
    $image = if ($source) { $source.image }
    if ($repo -cne $Expected.repo -or $image -cne $Expected.image) { throw "Unexpected source: $($Expected.name)" }
}

function Get-MatchedService($Nodes, $Expected) {
    $items = @($Nodes | Where-Object { $_.serviceName -ceq $Expected.name -and $_.serviceId -ceq $Expected.id })
    if ($items.Count -ne 1 -or $Expected.id -notmatch '^[0-9a-f-]{36}$') { throw "Unexpected service: $($Expected.name)" }
    $service = $items[0]
    if ($service.environmentId -cne $target.EnvironmentId) { throw 'Service belongs to another environment.' }
    return $service
}

function Assert-Services($Environment, $Policy) {
    $nodes = @($Environment.serviceInstances.edges.node)
    if (@($Policy.services.id | Sort-Object -Unique).Count -ne $nodes.Count) { throw 'Duplicate policy IDs.' }
    if ($nodes.Count -ne $Policy.services.Count) { throw 'Service count changed.' }
    $triggers = @($Environment.deploymentTriggers.edges | ForEach-Object { $_.node })
    foreach ($expected in $Policy.services) {
        $service = Get-MatchedService $nodes $expected
        Assert-Source $service $expected
        Assert-Trigger $expected $triggers
        if ($expected.name -in $target.Services) { continue }
        if ($expected.name -cne 'restore-operator' -or $service.latestDeployment) {
            throw "Unexpected deployment outside test scope: $($expected.name)"
        }
    }
}

function Test-DeploymentIdentity($Latest, $Active) {
    if ($Latest.id -notmatch '^[0-9a-f-]{36}$' -or $Latest.deploymentStopped -isnot [bool]) { return $false }
    if ($Active.Count -eq 0) { return $true }
    if ($Active.Count -ne 1) { return $false }
    $current = $Active[0]
    return $current.id -ceq $Latest.id -and $current.status -eq $Latest.status -and
        $current.deploymentStopped -eq $Latest.deploymentStopped
}

function Get-InstanceState($Stopped, $Instances) {
    if ($Instances.Count -eq 0) { return 'Unknown' }
    $live = @($Instances | Where-Object { $_ -notin 'REMOVED', 'STOPPED', 'EXITED' })
    if ($Stopped -and $live.Count -eq 0) { return 'Stopped' }
    if ($Stopped) { return 'Unknown' }
    if ($live.Count -eq 1 -and $live[0] -eq 'RUNNING') { return 'Running' }
    return 'Unknown'
}

function Get-RuntimeState($Latest, $Active, $Instances) {
    if (-not (Test-DeploymentIdentity $Latest $Active)) { return 'Unknown' }
    if ($Latest.status -eq 'SLEEPING') { return 'Sleeping' }
    if ($Latest.status -ne 'SUCCESS') { return 'Unknown' }
    $observed = Get-InstanceState $Latest.deploymentStopped $Instances
    if ($observed -eq 'Running' -and $Active.Count -ne 1) { return 'Unknown' }
    return $observed
}

function Get-ServiceState($Service) {
    $latest = $Service.latestDeployment
    $active = @($Service.activeDeployments)
    $state = 'Unknown'
    $instances = @()
    if ($latest) {
        $instances = @($latest.instances | ForEach-Object { $_.status })
        $state = Get-RuntimeState $latest $active $instances
    }
    [pscustomobject]@{
        Service = $Service.serviceName
        ServiceId = $Service.serviceId
        Deployment = $(if ($latest) { $latest.id })
        Status = $(if ($latest) { $latest.status })
        Stopped = $(if ($latest) { $latest.deploymentStopped })
        Instances = $instances -join ','
        State = $state
    }
}

function Get-Snapshot($Policy) {
    $environment = (Invoke-RailwayQuery $environmentQuery @('--raw-var', "id=$($target.EnvironmentId)")).environment
    Assert-Environment $environment $environment.id
    if ($Policy) { Assert-Services $environment $Policy }
    foreach ($name in $target.Services) {
        $services = @($environment.serviceInstances.edges.node | Where-Object serviceName -ceq $name)
        if ($services.Count -ne 1) { throw "Could not identify $name in $Scope." }
        Get-ServiceState $services[0]
    }
}

function Assert-Snapshot($Expected, $Actual) {
    foreach ($before in $Expected) {
        $now = $Actual | Where-Object Service -CEQ $before.Service
        if ($now.ServiceId -cne $before.ServiceId -or $now.Deployment -cne $before.Deployment) {
            throw "Changed deployment: $($before.Service). Recheck Status."
        }
        if ($now.State -notin 'Running', 'Stopped' -or $now.State -ne $before.State) {
            throw "Changed or ambiguous deployment: $($before.Service). Recheck Status."
        }
    }
}

function Assert-WindowEntry($Entry, $Window) {
    $baseline = @($Window.Baseline | Where-Object Service -CEQ $Entry.Service)
    if ($baseline.Count -ne 1) { throw 'Missing or duplicate service in window.' }
    $original = $baseline[0]
    if ($original.State -notin 'Running','Stopped') { throw 'Invalid window baseline.' }
    if ($original.Deployment -cne $Entry.Deployment -or $original.ServiceId -cne $Entry.ServiceId) {
        throw "Window generation changed: $($Entry.Service)"
    }
    if ($original.State -eq 'Running' -and $Entry.Service -in $Window.Started) {
        throw 'Unexpected ownership of a previously running service.'
    }
}

function Assert-WindowGeneration($Window, $Snapshot) {
    if (@($Window.Baseline).Count -ne $Snapshot.Count) { throw 'Window service count changed.' }
    foreach ($name in $Window.Started) {
        if ($name -cnotin $Snapshot.Service) { throw 'Unexpected started service.' }
    }
    foreach ($entry in $Snapshot) { Assert-WindowEntry $entry $Window }
}

function Assert-DependencyState($Snapshot) {
    $databases = @($Snapshot | Where-Object Service -in @(
        'Postgres','reisekosten-postgres','MySQL','staging-postgres','staging-redis',
        'staging-idp-mysql','staging-commerce-mysql'
    ))
    $consumers = @($Snapshot | Where-Object Service -notin $databases.Service)
    $consumers = @($consumers | Where-Object Service -ne 'staging-admin-gateway')
    if (-not $consumers.Count) { return }
    if ($consumers.State -contains 'Running' -and $databases.State -contains 'Stopped') {
        throw 'A consumer is running while a dependency is stopped.'
    }
}

function Assert-WindowOwnership($Window, $Snapshot) {
    foreach ($entry in $Snapshot) {
        $baseline = $Window.Baseline | Where-Object Service -CEQ $entry.Service
        if ($entry.State -eq $baseline.State) { continue }
        if ($entry.Service -notin $Window.Started) {
            throw "Unexpected state change outside this window: $($entry.Service)"
        }
    }
}

function Test-WindowStatus($Window, $Snapshot) {
    try {
        Assert-WindowGeneration $Window $Snapshot
        Assert-DependencyState $Snapshot
        Assert-WindowOwnership $Window $Snapshot
    } catch {
        Write-Warning "Window state changed in $Scope. Recheck before any action."
        return
    }
}

function Get-Expiry([string]$Value) {
    if ($Value -cnotmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$') { throw 'Use YYYY-MM-DDTHH:mm:ssZ.' }
    $instant = [DateTimeOffset]::ParseExact($Value, 'yyyy-MM-ddTHH:mm:ssZ',
        [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal)
    if ($instant -le [DateTimeOffset]::UtcNow -or $instant -gt [DateTimeOffset]::UtcNow.AddDays(1)) {
        throw 'Expiry must be within the next 24 hours.'
    }
    return $instant
}

function Save-Window($Window) {
    $temporary = "$windowPath.tmp"
    [IO.File]::WriteAllText($temporary, ($Window | ConvertTo-Json -Depth 6))
    if ([IO.File]::Exists($windowPath)) {
        [IO.File]::Replace($temporary, $windowPath, "$windowPath.prev")
        [IO.File]::Delete("$windowPath.prev")
    } else { [IO.File]::Move($temporary, $windowPath) }
}

function Wait-ForState($Entry, $ExpectedState) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $current = Get-Snapshot $policy | Where-Object Service -CEQ $Entry.Service
        if ($current.Deployment -cne $Entry.Deployment -or $current.Status -in 'FAILED','CRASHED','REMOVED') {
            throw "Deployment changed or failed: $($Entry.Service)"
        }
        if ($current.State -eq $ExpectedState) { return $current }
        Start-Sleep -Seconds 1
    } while ($timer.Elapsed.TotalSeconds -lt $TimeoutSeconds)
    throw "Timeout for $($Entry.Service). Recheck Status."
}

function Invoke-Transition($Entry, $ExpectedState) {
    $operation = if ($ExpectedState -eq 'Stopped') { 'deploymentStop' } else { 'deploymentRestart' }
    $mutation = 'mutation ChangeTestRuntime($id: String!) { FIELD(id: $id) }'.Replace('FIELD', $operation)
    $result = Invoke-RailwayQuery $mutation @('--raw-var', "id=$($Entry.Deployment)")
    if ($result.$operation -ne $true) { throw "Railway rejected $Action for $($Entry.Service)." }
    return Wait-ForState $Entry $ExpectedState
}

function Invoke-Readiness($Entry) {
    $ready = if ($ReadinessProbe) { & $ReadinessProbe $Entry.Service $Entry.Deployment }
    if ($ready -isnot [bool] -or -not $ready) { throw "Readiness missing for $($Entry.Service)." }
}

if ($AdoptRunning -and $Action -ne 'Pause') { throw 'AdoptRunning is only valid for Pause.' }
$policy = if ($Inventory -or $Action -notin 'Status','Check') { Get-TestPolicy }
$initial = @(Get-Snapshot $policy)
if ($Action -eq 'Status') { $initial; return }
$directory = Join-Path $env:LOCALAPPDATA 'XeisWorks\RailwayTestWindows'
$windowPath = Join-Path $directory "$Scope.json"
if ($Action -eq 'Check') {
    $initial
    if (Test-Path -LiteralPath $windowPath) {
        $window = Get-Content -Raw -LiteralPath $windowPath | ConvertFrom-Json
        Test-WindowStatus $window $initial
        if ([DateTimeOffset]::Parse($window.UntilUtc) -le [DateTimeOffset]::UtcNow) {
            Write-Warning "Expired window in $Scope. Confirm inactivity before Pause."
        }
    } elseif ($initial.State -contains 'Running') { Write-Warning "Running without a local window: $Scope" }
    return
}

Assert-Snapshot $initial $initial
if (-not $PSCmdlet.ShouldProcess($Scope, $Action)) { return }
if ($WindowId -notmatch '^[0-9a-fA-F-]{36}$' -or -not $Owner.Trim()) { throw 'WindowId and Owner required.' }
[IO.Directory]::CreateDirectory($directory) | Out-Null
$lock = [IO.File]::Open("$windowPath.lock", 'OpenOrCreate', 'ReadWrite', 'None')
try {
    $window = if ([IO.File]::Exists($windowPath)) { Get-Content -LiteralPath $windowPath -Raw | ConvertFrom-Json }
    if ($window -and ($window.Id -cne $WindowId -or $window.Owner -cne $Owner)) { throw 'Another window owns this scope.' }
    if ($window) {
        Assert-WindowGeneration $window $initial
        Assert-DependencyState $window.Baseline
        Assert-WindowOwnership $window $initial
    }
    if ($Action -eq 'Resume') { Assert-DependencyState $initial }
    if ($Action -eq 'Extend') {
        Assert-Snapshot $initial @(Get-Snapshot $policy)
        Assert-DependencyState $initial
        if (-not $window -or [DateTimeOffset]::Parse($window.UntilUtc) -le [DateTimeOffset]::UtcNow -or
            (Get-Expiry $UntilUtc) -le [DateTimeOffset]::Parse($window.UntilUtc)) { throw 'Expected an active window and later expiry.' }
        $window.UntilUtc = $UntilUtc
        Save-Window $window
        return
    }
    if ($Action -eq 'Pause' -and -not $InactiveConfirmed) { throw 'Confirm inactivity and absence of jobs first.' }
    if ($Action -eq 'Resume') {
        if (-not $ReadinessProbe) { throw 'A readiness probe is required.' }
        if (-not $window) {
            [void](Get-Expiry $UntilUtc)
            $window = [pscustomobject]@{ Id=$WindowId; Owner=$Owner; UntilUtc=$UntilUtc; Baseline=$initial; Started=@() }
            Save-Window $window
        }
        [void](Get-Expiry $window.UntilUtc)
    }
    if ($AdoptRunning) {
        if ($window -or $Action -ne 'Pause') { throw 'Adoption requires a fresh, explicitly confirmed Pause.' }
        $baseline = foreach ($entry in $initial) {
            [pscustomobject]@{ Service=$entry.Service; ServiceId=$entry.ServiceId; Deployment=$entry.Deployment; State='Stopped' }
        }
        $window = [pscustomobject]@{
            Id=$WindowId; Owner=$Owner; UntilUtc=[DateTimeOffset]::UtcNow.ToString('o')
            Baseline=$baseline; Started=@($initial | Where-Object State -eq Running | ForEach-Object { $_.Service })
        }
        Save-Window $window
    }
    if (-not $window) { throw 'No matching window.' }
    $expected = @(Get-Snapshot $policy)
    Assert-Snapshot $initial $expected
    Assert-WindowGeneration $window $expected
    $order = @($expected)
    if ($Action -eq 'Pause') { [Array]::Reverse($order) }
    if ($Action -eq 'Pause' -and -not $AdoptRunning) { Assert-DependencyState $expected }
    Assert-WindowOwnership $window $expected
    foreach ($entry in $order) {
        $baseline = $window.Baseline | Where-Object Service -CEQ $entry.Service
        if ($baseline.State -eq 'Running') {
            if ($Action -eq 'Resume') { Invoke-Readiness $entry }
            continue
        }
        $desired = if ($Action -eq 'Pause') { 'Stopped' } else { 'Running' }
        if ($entry.State -ne $desired) {
            if ($Action -eq 'Resume') { [void](Get-Expiry $window.UntilUtc) }
            Assert-Snapshot $expected @(Get-Snapshot $policy)
            if ($Action -eq 'Resume' -and $entry.Service -notin $window.Started) {
                $window.Started += $entry.Service
                Save-Window $window
            }
            $current = Invoke-Transition $entry $desired
            $entry.State = $current.State
            $entry.Stopped = $current.Stopped
            $entry.Instances = $current.Instances
        }
        if ($Action -eq 'Resume') { Invoke-Readiness $entry }
        if ($Action -eq 'Pause' -and $entry.Service -in $window.Started) {
            $window.Started = @($window.Started | Where-Object { $_ -cne $entry.Service })
            Save-Window $window
        }
        $entry
    }
    Assert-Snapshot $expected @(Get-Snapshot $policy)
    if ($Action -eq 'Pause') { [IO.File]::Delete($windowPath) }
} finally {
    $lock.Dispose()
}
