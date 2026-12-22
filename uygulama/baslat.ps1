# TV Kontrolcü: sunucuyu arka planda (penceresiz) başlatır ve kontrol panelini açar.
# Sunucu zaten çalışıyorsa sadece paneli açar. Başka bir yerdeki eski kopya çalışıyorsa onu kapatıp bunu başlatır.
param([switch]$PanelAcma)

$ErrorActionPreference = 'Stop'
$port = 8080
$app = Split-Path -Parent $MyInvocation.MyCommand.Path
$server = Join-Path $app 'server.py'
$logs = Join-Path $app 'kayitlar'
$panel = "http://localhost:$port/"

Add-Type -AssemblyName System.Windows.Forms
function Uyari($msg) { [System.Windows.Forms.MessageBox]::Show($msg, 'TV Kontrolcü', 'OK', 'Warning') | Out-Null }

function SunucuSureci {
    $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { return $null }
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
    return [pscustomobject]@{ Id = $c.OwningProcess; Komut = [string]$p.CommandLine }
}

$s = SunucuSureci
if ($s) {
    if ($s.Komut -like "*$server*") {
        # Bu klasördeki sunucu zaten çalışıyor
        if (-not $PanelAcma) { Start-Process $panel }
        exit 0
    }
    elseif ($s.Komut -like '*server.py*') {
        # Başka bir klasördeki eski TV Kontrolcü kopyası: kapat, bunu başlat
        Stop-Process -Id $s.Id -Force
        Start-Sleep -Milliseconds 800
    }
    else {
        Uyari("$port numaralı bağlantı noktasını başka bir program kullanıyor, TV Kontrolcü başlatılamadı.`n`nO programı kapatıp tekrar dene.")
        exit 1
    }
}

$py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $py) {
    Uyari("Python bulunamadı. TV Kontrolcü için Python 3 kurulu olmalı (python.org).")
    exit 1
}

New-Item -ItemType Directory -Force $logs | Out-Null
Start-Process -FilePath $py -ArgumentList @('-u', "`"$server`"", $port) -WorkingDirectory $app -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logs 'sunucu.log') -RedirectStandardError (Join-Path $logs 'hatalar.log')

# Sunucu hazır olana kadar bekle (en fazla 20 sn)
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if (SunucuSureci) { if (-not $PanelAcma) { Start-Process $panel }; exit 0 }
}
Uyari("Sunucu başlatılamadı. Ayrıntı için uygulama\kayitlar\hatalar.log dosyasına bak.")
exit 1
