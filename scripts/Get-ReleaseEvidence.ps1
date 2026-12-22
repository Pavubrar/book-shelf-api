# Read-only. Run az login first with a user who can read the pipeline and lab.
param(
    [Parameter(Mandatory)][ValidateRange(1,2147483647)][int]$RunId,
    [ValidateRange(0,2147483647)][int]$LogId = 0,
    [string]$ExecutionName,
    [ValidateSet('job-api-health','job-migration')][string]$Job = 'job-api-health'
)
$ErrorActionPreference = 'Stop'
$subscription = 'f1c89731-86b0-4cd4-bd2d-f2347c1d62d2'
$group = 'rg-migration-dev'
$base = "https://dev.azure.com/Parveenkaur86/Book%20App/_apis/build/builds/$RunId"

# Fail visibly on CLI errors. Never print access tokens or full environment settings.
function Read-AzureJson {
    $json = & az @args --only-show-errors -o json
    if ($LASTEXITCODE -ne 0) { throw "Azure CLI exited with $LASTEXITCODE" }
    ($json -join [Environment]::NewLine) | ConvertFrom-Json
}
function Read-BuildRecord([string]$Path) {
    Read-AzureJson rest --resource 499b84ac-1321-427f-aa17-267ca6975798 --url "$base/${Path}?api-version=7.1" --headers 'Accept=application/json'
}

# Match each task to its parent job, especially the two manual validations.
$records = (Read-BuildRecord 'timeline').records
$names = @{}
foreach ($record in $records) { $names[$record.id] = $record.name }
$records | Where-Object { $_.type -in 'Stage','Job','Task' } |
    Sort-Object startTime | Select-Object name,state,result,startTime,finishTime,
    @{n='Parent';e={$names[[string]$_.parentId]}},@{n='Log';e={$_.log.id}} |
    Format-Table -AutoSize | Out-String -Width 240

# Log numbers change per run. Select one from the timeline above.
if ($LogId) {
    (Read-BuildRecord "logs/$LogId").value |
        Select-String 'Azure Monitor requests|Synthetic check|Private smoke|Health execution|Requesting weights|Migration job-|RuntimeError|##\[error\]'
}

# These are current Azure resources, even when you pass a historical run ID.
$scope = @('--subscription',$subscription,'-g',$group)
Read-AzureJson containerapp revision list @scope -n api-migration --query '[].{revision:name,health:properties.healthState,weight:properties.trafficWeight}' | Format-Table
Read-AzureJson containerapp job execution list @scope -n $Job --query '[0:12].{execution:name,status:properties.status,started:properties.startTime}' | Format-Table
if ($ExecutionName) {
    Read-AzureJson containerapp job execution show @scope -n $Job --job-execution-name $ExecutionName --query 'properties.{status:status,start:startTime,end:endTime,image:template.containers[0].image}' | Format-List
}
