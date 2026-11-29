# Adds the Stratum Hunter self-signed certificate to the current user's
# trusted stores, so Windows can name the publisher of StratumHunter.exe.
#
# User stores only: no administrator rights, no effect on other accounts.
# Undo with -Remove.

param(
    [switch]$Remove,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cer = Join-Path $root "StratumHunter.cer"
$thumbprint = "0CA749B8254D24E4BEF4866424709164895BD808"
$subject = "CN=Stratum Hunter, O=AkoiSinkoi, C=RU"

function Say([string]$text, [string]$colour = "Gray") {
    Write-Host $text -ForegroundColor $colour
}

function Confirm([string]$question) {
    if ($Yes) { return $true }
    $answer = Read-Host "$question [y/N]"
    return ($answer -match '^(y|Y|yes|н|Н|да)$')
}

Say "Сертификат Stratum Hunter" "Green"
Say "  отпечаток: $thumbprint"
Say "  subject:   $subject"
Say ""

if ($Remove) {
    $removed = 0
    foreach ($store in @("TrustedPublisher", "Root")) {
        $path = "Cert:\CurrentUser\$store"
        $found = Get-ChildItem $path -ErrorAction SilentlyContinue |
            Where-Object { $_.Thumbprint -eq $thumbprint }
        foreach ($cert in $found) {
            Remove-Item -Path $cert.PSPath -Force
            $removed++
            Say "  удалён из $store" "Yellow"
        }
    }
    if ($removed -eq 0) {
        Say "  сертификат не найден — удалять нечего" "Yellow"
    } else {
        Say "Готово: удалено записей $removed." "Green"
    }
    exit 0
}

if (-not (Test-Path $cer)) {
    Say "НЕ НАЙДЕН: $cer" "Red"
    Say "Положите файл сертификата рядом со скриптом." "Red"
    exit 1
}

if (-not (Confirm "Добавить сертификат в доверенные текущего пользователя?")) {
    Say "Отменено." "Yellow"
    exit 0
}

foreach ($store in @("TrustedPublisher", "Root")) {
    $existing = Get-ChildItem "Cert:\CurrentUser\$store" -ErrorAction SilentlyContinue |
        Where-Object { $_.Thumbprint -eq $thumbprint }
    if ($existing) {
        Say "  уже установлен в $store" "DarkGray"
        continue
    }
    Import-Certificate -FilePath $cer -CertStoreLocation "Cert:\CurrentUser\$store" | Out-Null
    Say "  добавлен в $store" "Green"
}

Say ""
Say "Готово. Проверка:" "Green"
Say "  Get-AuthenticodeSignature .\StratumHunter.exe | Select-Object Status"
Say ""
Say "Ожидается Valid. SmartScreen при первом запуске всё равно предупредит:" "Yellow"
Say "он доверяет только платным сертификатам проверенных центров." "Yellow"
Say "Нажмите «Подробнее» -> «Выполнить всё равно» один раз." "Yellow"
