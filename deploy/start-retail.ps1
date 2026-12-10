param(
    [ValidateSet('demo', 'test', 'full')][string]$Dataset = 'demo',
    [switch]$SkipBuild,
    [switch]$SkipInfra
)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$envFile = '.local/retail.env'
if (!(Test-Path $envFile)) {
    New-Item -ItemType Directory -Path '.local' -Force | Out-Null
    & python -c "from pathlib import Path; from secrets import token_urlsafe; names=('ERP_DB_PASSWORD','POSTGRES_PASSWORD','RETAIL_ADMIN_PASSWORD','RETAIL_EMPLOYEE_PASSWORD','RETAIL_WAREHOUSE_PASSWORD','RETAIL_FINANCE_PASSWORD'); Path('.local/retail.env').open('x',encoding='utf-8').writelines(f'{name}={token_urlsafe(24)}\n' for name in names)"
    if ($LASTEXITCODE -ne 0) { throw 'Could not provision local settings' }
}
$env:RETAIL_DATASET_PROFILE = $Dataset

if (!$SkipInfra) {
    & docker compose --project-name enterprise-retail-upgrade --env-file $envFile -f deploy/retail-compose.yml up -d --wait
    if ($LASTEXITCODE -ne 0) { throw 'Could not start project containers. Check Docker Desktop status.' }
}
foreach ($line in [IO.File]::ReadAllLines((Resolve-Path $envFile).Path)) {
    if ($line -match '^([A-Z_][A-Z0-9_]*)=(.*)$') {
        $setting = $Matches[1]
        $value = $Matches[2]
        if (![Environment]::GetEnvironmentVariable($setting, 'Process')) {
            [Environment]::SetEnvironmentVariable($setting, $value, 'Process')
        }
    }
}
$env:PYTHONPATH = Join-Path (Get-Location) '.local/python'
& python -c 'import openpyxl, pymysql' 2>$null
if ($LASTEXITCODE -ne 0) {
    & python -m pip install --target .local/python -r scripts/retail/requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the import dependencies' }
}
& python scripts/retail/import_retail.py --profile $Dataset --env-file $envFile
if ($LASTEXITCODE -ne 0) { throw 'Retail import failed' }

if (!$SkipBuild) {
    & python scripts/fetch_embedding_model.py
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the pinned MiniLM embedding model' }
    $embedding = 'src/main/resources/models/embedding'
    $embeddingFiles = Get-Item "$embedding/model.onnx","$embedding/tokenizer.json"
    $embeddingFiles | ForEach-Object { $_.LastWriteTime = Get-Date }
    & mvn -B -DskipTests package
    if ($LASTEXITCODE -ne 0) { throw 'Java build failed' }
}
$port = if ($env:RETAIL_HTTP_PORT) { $env:RETAIL_HTTP_PORT } else { '28080' }
Write-Host "Retail console http://127.0.0.1:$port/retail.html"
Write-Host "Local account credentials are stored in $envFile"
& java -jar target/spring-ai-rag-demo-0.0.1-SNAPSHOT.jar --spring.profiles.active=retail
exit $LASTEXITCODE
