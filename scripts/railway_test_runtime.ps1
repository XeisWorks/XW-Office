[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidateSet('MusikHeroes-Staging', 'EDU-Staging', 'Flow-Restore-Drill', 'TravelCalc-E2E', 'TravelCalc-Staging')]
    [string]$Scope,

    [ValidateSet('Status', 'Pause', 'Resume')]
    [string]$Action = 'Status'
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
    if (-not $response.PSObject.Properties['data'] -or -not $response.data) {
        throw "Railway did not return deployment data for $Scope."
    }
    return $response.data
}

$environmentQuery = 'query TestEnvironment($id: String!) { environment(id: $id) { id name projectId serviceInstances { edges { node { serviceId serviceName latestDeployment { id status deploymentStopped } activeDeployments { id status deploymentStopped } } } } } }'
$environment = (Invoke-RailwayQuery $environmentQuery @('--raw-var', "id=$($target.EnvironmentId)")).environment
if ($environment.projectId -ne $target.ProjectId -or $environment.name -ne $target.Name) {
    throw "Railway returned an unexpected environment for $Scope."
}

$deploymentQuery = 'query SuccessfulDeployments($project: String!, $environment: String!, $service: String!) { deployments(first: 25, input: {projectId: $project, environmentId: $environment, serviceId: $service}) { edges { node { id status deploymentStopped } } } }'
$inProgress = @('WAITING', 'NEEDS_APPROVAL', 'QUEUED', 'INITIALIZING', 'BUILDING', 'DEPLOYING', 'REMOVING')
$deployments = foreach ($serviceName in $target.Services) {
    $services = @($environment.serviceInstances.edges.node | Where-Object serviceName -eq $serviceName)
    if ($services.Count -ne 1) { throw "Could not identify $serviceName in $Scope." }

    $service = $services[0]
    $latest = $service.latestDeployment
    if ($Action -ne 'Status' -and $latest -and $latest.status -in $inProgress) {
        throw "A deployment for $serviceName is in progress. Recheck Status when it finishes."
    }

    $candidates = @($service.activeDeployments | Where-Object { $_.status -in @('SUCCESS', 'SLEEPING') })
    if ($candidates.Count -gt 1) { throw "Multiple deployments are active for $serviceName. Wait for rollout to finish." }
    $deployment = $candidates | Select-Object -First 1
    if (-not $deployment -and $latest -and $latest.status -in @('SUCCESS', 'SLEEPING')) {
        $deployment = $latest
    }
    if (-not $deployment) {
        $history = Invoke-RailwayQuery $deploymentQuery @('--raw-var', "project=$($target.ProjectId)", '--raw-var', "environment=$($target.EnvironmentId)", '--raw-var', "service=$($service.serviceId)")
        $deployment = $history.deployments.edges.node | Where-Object { $_.status -in @('SUCCESS', 'SLEEPING') } | Select-Object -First 1
    }
    if (-not $deployment) { throw "No deployment is available to resume for $serviceName in $Scope." }

    [pscustomobject]@{
        Service = $serviceName
        Deployment = $deployment.id
        Status = $deployment.status
        Stopped = $deployment.deploymentStopped
    }
}

if ($Action -eq 'Status') { $deployments; return }

$pause = $Action -eq 'Pause'
$restartStagingIdp = $Scope -eq 'MusikHeroes-Staging' -and -not $pause -and
    @($deployments | Where-Object { $_.Service -eq 'staging-idp-mysql' -and $_.Stopped }).Count -gt 0
if ($pause) { [Array]::Reverse($deployments) }
$operation = if ($pause) { 'deploymentStop' } else { 'deploymentRestart' }
$mutation = 'mutation ChangeTestRuntime($id: String!) { FIELD(id: $id) }'.Replace('FIELD', $operation)
$stateQuery = 'query TestDeployment($id: String!) { deployment(id: $id) { status deploymentStopped instances { status } } }'
$unverified = @()
foreach ($deployment in $deployments) {
    $restartAfterDatabase = $restartStagingIdp -and $deployment.Service -eq 'staging-idp'
    if ($deployment.Stopped -eq $pause -and -not $restartAfterDatabase) { $deployment; continue }
    if (-not $PSCmdlet.ShouldProcess("$Scope / $($deployment.Service)", $Action)) { continue }

    $selector = @('--raw-var', "id=$($deployment.Deployment)")
    if (-not (Invoke-RailwayQuery $mutation $selector).$operation) {
        throw "Railway rejected $Action for $($deployment.Service)."
    }
    $deadline = (Get-Date).AddSeconds(120)
    do {
        $state = (Invoke-RailwayQuery $stateQuery $selector).deployment
        $running = $state.status -eq 'SUCCESS' -and 'RUNNING' -in @($state.instances | ForEach-Object status)
        if (($pause -and $state.deploymentStopped) -or (-not $pause -and $running)) { break }
        if ($state.status -in @('CRASHED', 'FAILED', 'REMOVED') -or (Get-Date) -ge $deadline) {
            if (-not $pause) { throw "Railway did not verify $Action for $($deployment.Service)." }
            $unverified += $deployment.Service
            break
        }
        Start-Sleep -Seconds 3
    } while ($true)
    $deployment.Stopped = $state.deploymentStopped
    $deployment.Status = $state.status
    $deployment
}
if ($unverified.Count -gt 0) {
    throw "Railway did not verify Pause for: $($unverified -join ', '). Recheck Status before retrying."
}
