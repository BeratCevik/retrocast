# TV Kontrolcü sunucusunu kapatır. TV saat ekranında "bilgisayara bağlanılamıyor" yazar.
$port = 8080
Add-Type -AssemblyName System.Windows.Forms
$c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
$p = if ($c) { Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue }
if ($p -and ([string]$p.CommandLine) -like '*server.py*') {
    Stop-Process -Id $c.OwningProcess -Force
    [System.Windows.Forms.MessageBox]::Show('TV Kontrolcü kapatıldı.', 'TV Kontrolcü', 'OK', 'Information') | Out-Null
} else {
    [System.Windows.Forms.MessageBox]::Show('TV Kontrolcü zaten çalışmıyor.', 'TV Kontrolcü', 'OK', 'Information') | Out-Null
}
