param(
    [Parameter(Mandatory)][string]$Cuenta,
    [Parameter(Mandatory)][string]$Perfil,
    [Parameter(Mandatory)][string]$PublisherRoleArn,
    [string]$PublisherIPv4Cidr = '',
    [string]$Region = 'us-east-1',
    [string]$Stack = 'jsindustrial-mantra',
    [ValidateSet('DRY_RUN', 'LIVE')][string]$Modo = 'DRY_RUN',
    [switch]$ActivarHorario,
    [switch]$SinFiltroIP
)

$ErrorActionPreference = 'Stop'
if ($Cuenta -notmatch '^\d{12}$') { throw 'Indica el ID de 12 digitos de la cuenta AWS.' }
if ($PublisherRoleArn -notmatch "^arn:aws:iam::${Cuenta}:(role|user)/.+$") {
    throw 'El usuario o rol publicador debe pertenecer a la cuenta AWS indicada.'
}
if ($SinFiltroIP -and $PublisherIPv4Cidr) { throw 'Usa -SinFiltroIP o -PublisherIPv4Cidr, uno de los dos.' }
if (-not $SinFiltroIP -and -not $PublisherIPv4Cidr) { throw 'Indica -SinFiltroIP o una IPv4 publica con /32.' }
if ($Stack -notmatch '^[a-zA-Z][a-zA-Z0-9-]{0,47}$') { throw 'Usa un nombre de stack de hasta 48 caracteres.' }
if ($ActivarHorario -and $Modo -ne 'LIVE') { throw '-ActivarHorario requiere -Modo LIVE.' }

$actual = & aws sts get-caller-identity --profile $Perfil --region $Region --query Account --output text
if ($LASTEXITCODE -ne 0 -or ([string]$actual).Trim() -ne $Cuenta) { throw 'El perfil AWS no corresponde a la cuenta indicada.' }
$state = if ($ActivarHorario) { 'ENABLED' } else { 'DISABLED' }
$ipOverride = if ($SinFiltroIP) { "PublisherIPv4Cidr=''" } else { "PublisherIPv4Cidr=$PublisherIPv4Cidr" }
$template = Join-Path (Split-Path -Parent $PSScriptRoot) 'aws-s3-scheduler.yml'

& sam deploy --template-file $template --stack-name $Stack --region $Region --profile $Perfil `
    --resolve-s3 --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides `
    "PublisherRoleArn=$PublisherRoleArn" $ipOverride `
    "SendMode=$Modo" "SchedulerState=$state"
if ($LASTEXITCODE -ne 0) { throw 'Fallo el despliegue. Revisa los eventos de CloudFormation.' }

& aws cloudformation describe-stacks --stack-name $Stack --profile $Perfil --region $Region `
    --query 'Stacks[0].Outputs[*].[OutputKey,OutputValue]' --output table
if ($LASTEXITCODE -ne 0) { throw 'No se pudieron leer las salidas del stack.' }
