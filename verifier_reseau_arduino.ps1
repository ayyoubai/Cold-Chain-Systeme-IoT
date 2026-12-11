# ============================================================
#  Vérifie le réseau du PC et met à jour l'adresse du serveur
#  dans le sketch Arduino (ESP8266).
#
#  Usage :
#    1. Connecte le PC au Wi-Fi "Cold" (le même que l'ESP8266).
#    2. Clic droit sur ce fichier > "Exécuter avec PowerShell",
#       ou dans un terminal :
#         powershell -ExecutionPolicy Bypass -File .\verifier_reseau_arduino.ps1
#
#    Pour appliquer la modification au sketch :
#         powershell -ExecutionPolicy Bypass -File .\verifier_reseau_arduino.ps1 -Apply
# ============================================================

param(
    [string]$Sketch = "$env:USERPROFILE\Desktop\sketch_nov4a\sketch_nov4a.ino",
    [string]$Ssid = "Cold",
    [switch]$Apply
)

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "=== Reseau du PC ===" -ForegroundColor Cyan

# --- Wi-Fi actuellement connecte ---------------------------
$wifiInfo = netsh wlan show interfaces | Out-String
$ssidMatch = [regex]::Match($wifiInfo, "(?m)^\s{4}SSID\s*:\s*(.+)$")

if (-not $ssidMatch.Success) {
    Write-Host "Aucun Wi-Fi connecte sur le PC." -ForegroundColor Red
    exit 1
}

$currentSsid = $ssidMatch.Groups[1].Value.Trim()

Write-Host ("Wi-Fi du PC   : {0}" -f $currentSsid)

if ($currentSsid -ne $Ssid) {
    Write-Host ("ATTENTION : le PC doit etre connecte au Wi-Fi '{0}', pas a '{1}'." -f $Ssid, $currentSsid) -ForegroundColor Yellow
    Write-Host "Connecte le PC a ce Wi-Fi, puis relance ce script." -ForegroundColor Yellow
    exit 1
}

# --- Adresse IPv4 du PC ------------------------------------
$config = Get-NetIPConfiguration |
    Where-Object {
        $_.IPv4DefaultGateway -ne $null -and
        $_.IPv4Address.IPAddress -notlike "169.254.*"
    } |
    Select-Object -First 1

if (-not $config) {
    Write-Host "Aucune adresse IPv4 avec passerelle trouvee." -ForegroundColor Red
    exit 1
}

$ip = $config.IPv4Address.IPAddress
$url = "http://{0}:8000/post/" -f $ip

Write-Host ("Adresse IPv4  : {0}" -f $ip)
Write-Host ("URL serveur   : {0}" -f $url) -ForegroundColor Green

# --- Verification du sketch --------------------------------
Write-Host ""
Write-Host "=== Sketch Arduino ===" -ForegroundColor Cyan

if (-not (Test-Path $Sketch)) {
    Write-Host ("Sketch introuvable : {0}" -f $Sketch) -ForegroundColor Red
    exit 1
}

$content = Get-Content $Sketch -Raw
$pattern = '(?s)(const char\*\s+SERVER_URL\s*=\s*)"[^"]*";'

$match = [regex]::Match($content, $pattern)

if (-not $match.Success) {
    Write-Host "Ligne SERVER_URL introuvable dans le sketch." -ForegroundColor Red
    exit 1
}

$currentUrl = [regex]::Match($match.Value, '"([^"]*)"').Groups[1].Value
Write-Host ("URL actuelle  : {0}" -f $currentUrl)

if (-not $Apply) {
    Write-Host ""
    Write-Host "Aucune modification (mode verification)." -ForegroundColor Yellow
    Write-Host "Pour mettre a jour le sketch automatiquement :" -ForegroundColor Yellow
    Write-Host ("  powershell -ExecutionPolicy Bypass -File `"{0}`" -Apply" -f $PSCommandPath)
    exit 0
}

# --- Mise a jour du sketch ---------------------------------
if ($currentUrl -eq $url) {
    Write-Host "Le sketch est deja correct, rien a changer." -ForegroundColor Green
    exit 0
}

$backup = "{0}.bak" -f $Sketch
Copy-Item $Sketch $backup -Force

$newContent = [regex]::Replace(
    $content,
    $pattern,
    ('$1"{0}";' -f $url)
)

Set-Content -Path $Sketch -Value $newContent -NoNewline -Encoding UTF8

Write-Host ""
Write-Host ("Sketch mis a jour : {0}" -f $Sketch) -ForegroundColor Green
Write-Host ("Nouvelle URL      : {0}" -f $url) -ForegroundColor Green
Write-Host ("Sauvegarde        : {0}" -f $backup)
Write-Host ""
Write-Host "Etape suivante : re-televerse le sketch sur la carte ESP8266." -ForegroundColor Cyan
