# TV Kontrolcü panelini açar. Sistem telefonda çalışıyor; adresi değişmişse evdeki ağda arayıp bulur.
param([switch]$Deneme)
$ErrorActionPreference = 'SilentlyContinue'
$kayit = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'adres.txt'
Add-Type -AssemblyName System.Windows.Forms

function Test-Sunucu($ip) {
    try { $r = Invoke-RestMethod "http://${ip}:8080/api/status" -TimeoutSec 4 -ErrorAction Stop; return ($null -ne $r.port -and $null -ne $r.ips) } catch { return $false }
}
function Open-Panel($ip) {
    [IO.File]::WriteAllText($kayit, $ip)
    if ($Deneme) { "panel: http://${ip}:8080/" } else { Start-Process "http://${ip}:8080/" }
    exit 0
}

$ip = ([string](Get-Content $kayit -TotalCount 1)).Trim()
if ($ip -and (Test-Sunucu $ip)) { Open-Panel $ip }

# Adres değişmiş olabilir: aynı ağdaki cihazlara bak (bu bilgisayar hariç)
$benim = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -match '^(192\.168|10\.|172\.(1[6-9]|2\d|3[01]))\.?' } | ForEach-Object IPAddress)
foreach ($ag in ($benim | ForEach-Object { $_ -replace '\.\d+$', '' } | Select-Object -Unique)) {
    $dene = 2..254 | ForEach-Object { "$ag.$_" } | Where-Object { $benim -notcontains $_ } | ForEach-Object {
        $c = New-Object Net.Sockets.TcpClient
        [pscustomobject]@{ Ip = $_; C = $c; T = $c.ConnectAsync($_, 8080) }
    }
    Start-Sleep -Milliseconds 1800
    $acik = @($dene | Where-Object { $_.C.Connected } | ForEach-Object Ip)
    $dene | ForEach-Object { $_.C.Close() }
    foreach ($a in $acik) { if (Test-Sunucu $a) { Open-Panel $a } }
}

$m = "Telefondaki TV Kontrolcü bulunamadı.`n`nTelefon açık, şarjda ve Wi-Fi'ya bağlı mı bak. Gerekirse telefonda Termux'u bir kez aç.`n`nAcele lazımsa 'Bilgisayardan çalıştır (yedek)' kısayolunu kullanabilirsin."
if ($Deneme) { $m } else { [System.Windows.Forms.MessageBox]::Show($m, 'TV Kontrolcü', 'OK', 'Warning') | Out-Null }
exit 1
