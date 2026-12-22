#!/data/data/com.termux/files/usr/bin/bash
# TV Kontrolcü: Android telefona kurulum (Termux içinde çalışır).
# Tekrar çalıştırılırsa programı günceller, telefondaki kitaplığa, kanal sırasına ve ayarlara dokunmaz.
# Bundan sonraki güncellemeler bilgisayardaki "Telefonu güncelle" kısayoluyla Wi-Fi'dan gelir.
PC="__PC__"
ANAHTAR="__ANAHTAR__"
PORT="${TV_PORT:-8080}"
D="$HOME/tv-kontrolcu"
adim() { printf '\n\033[1;36m%s\033[0m\n' "$1"; }
hata() { printf '\n\033[1;31mKURULUM DURDU: %s\033[0m\n' "$1"; exit 1; }

case "${PREFIX:-}" in *com.termux*) ;; *) hata "Bu komut Termux uygulamasının içinde çalışmalı." ;; esac
termux-wake-lock 2>/dev/null

adim "1/4  Python kuruluyor (birkaç dakika sürebilir)"
export DEBIAN_FRONTEND=noninteractive
A="apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
$A update </dev/null || hata "Paket listesi alınamadı. Wi-Fi'ı kontrol edip komutu tekrar çalıştır."
$A full-upgrade </dev/null
$A install python python-pip curl </dev/null || hata "Python kurulamadı. Komutu tekrar çalıştır."
$A install termux-api </dev/null || echo "Pil göstergesi desteği kurulamadı, gerisi çalışır."

adim "2/4  YouTube desteği kuruluyor"
python -m pip install -U yt-dlp </dev/null || hata "yt-dlp kurulamadı. Komutu tekrar çalıştır."

adim "3/4  TV Kontrolcü bilgisayardan alınıyor"
T="$HOME/.tv-kurulum"
rm -rf "$T"; mkdir -p "$T/yeni" "$D"
curl -fsS "http://$PC/paket.zip" -o "$T/paket.zip" || hata "Bilgisayardan dosyalar alınamadı. Bilgisayar açık ve aynı Wi-Fi'da olmalı."
python -m zipfile -e "$T/paket.zip" "$T/yeni" || hata "Paket açılamadı."
for f in kitaplik.json kanal_sirasi.json ayarlar.json veri.json saglik.json profiller.json kanallar_ek.json muzik.json; do [ -s "$D/$f" ] && rm -f "$T/yeni/$f"; done
cp -rf "$T/yeni/." "$D/" || hata "Dosyalar kopyalanamadı. Telefonda yer kalmamış olabilir."
rm -rf "$T"
# Güncelleme anahtarı: bilgisayardan gelen paketin gerçekten senin bilgisayarından geldiğini doğrular
printf '%s' "$ANAHTAR" > "$D/.anahtar"; chmod 600 "$D/.anahtar"

adim "4/4  Kendiliğinden başlama ayarlanıyor"
cat > "$D/baslat.sh.yeni" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
# Sunucuyu çalıştırır, kapanırsa ya da donarsa yeniden açar, açılmayan güncellemeyi geri alır.
# İkinci kez çalıştırılırsa bir şey yapmaz.
cd "$HOME/tv-kontrolcu" || exit 1
exec 9>.kilit
flock -n 9 || exit 0
termux-wake-lock 2>/dev/null
mkdir -p kayitlar
PORT="${TV_PORT:-8080}"
cevap() { curl -fsS -m "${1:-10}" "http://127.0.0.1:$PORT/api/status" >/dev/null 2>&1; }
# Her gece 05'te YouTube desteğini güncelle; yeni sürüm geldiyse sunucuyu yeniden başlat
(
  while :; do
    sleep $(( ( (29 - 10#$(date +%H)) % 24 ) * 3600 + 60 ))
    once=$(python -m yt_dlp --version 2>/dev/null)
    python -m pip install -U yt-dlp </dev/null >kayitlar/guncelleme.log 2>&1
    [ "$once" != "$(python -m yt_dlp --version 2>/dev/null)" ] && [ -s .pid ] && kill "$(cat .pid)" 2>/dev/null
    sleep 3600
  done
) 9>&- &
# Bekçi: sunucu çalışıyor ama 3 dakika boyunca cevap vermiyorsa (donduysa) yeniden başlat
(
  kac=0
  while :; do
    sleep 60
    if cevap 15; then kac=0; else kac=$((kac + 1)); fi
    if [ "$kac" -ge 3 ] && [ -s .pid ]; then
      echo "$(date '+%d.%m %H:%M') sunucu cevap vermiyordu, yeniden başlatıldı" >> kayitlar/bekci.log
      kill -9 "$(cat .pid)" 2>/dev/null; kac=0
    fi
  done
) 9>&- &
while :; do
  PYTHONIOENCODING=utf-8 python -u server.py "$PORT" >kayitlar/sunucu.log 2>kayitlar/hatalar.log 9>&- &
  pid=$!
  echo $pid >.pid
  if [ -f .guncellendi ]; then
    # yeni sürüm 90 sn içinde cevap vermezse eskisine dön
    ok=0
    for i in $(seq 1 45); do sleep 2; if cevap 3; then ok=1; break; fi; kill -0 $pid 2>/dev/null || break; done
    if [ $ok = 1 ]; then
      rm -f .guncellendi
    else
      kill -9 $pid 2>/dev/null; wait $pid 2>/dev/null
      { echo "$(date '+%d.%m %H:%M') yeni sürüm açılmadı, eskisine dönüldü"; tail -n 15 kayitlar/hatalar.log; } >> kayitlar/guncelleme.log
      [ -d .onceki ] && cp -rf .onceki/. ./
      rm -f .guncellendi
      continue
    fi
  fi
  wait $pid
  sleep 3
done
EOF
mv -f "$D/baslat.sh.yeni" "$D/baslat.sh"
mkdir -p "$HOME/.termux/boot"
cat > "$HOME/.termux/boot/tv-kontrolcu.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
setsid bash "$HOME/tv-kontrolcu/baslat.sh" </dev/null >/dev/null 2>&1 &
EOF
chmod +x "$D/baslat.sh" "$HOME/.termux/boot/tv-kontrolcu.sh"
# Yedek: Termux elle açılırsa da sunucu çalışsın
touch "$HOME/.bashrc"
grep -q 'tv-kontrolcu/baslat.sh' "$HOME/.bashrc" || echo 'setsid bash "$HOME/tv-kontrolcu/baslat.sh" </dev/null >/dev/null 2>&1 &' >> "$HOME/.bashrc"

# Eski başlatıcıyı ve sunucuyu durdur, yenisiyle başlat
for p in /proc/[0-9]*; do
  [ "${p#/proc/}" = "$$" ] && continue
  tr '\0' ' ' < "$p/cmdline" 2>/dev/null | grep -q 'tv-kontrolcu/baslat.sh' && kill "${p#/proc/}" 2>/dev/null
done
[ -s "$D/.pid" ] && kill "$(cat "$D/.pid")" 2>/dev/null
sleep 2
rm -f "$D/.guncellendi"
setsid bash "$D/baslat.sh" </dev/null >/dev/null 2>&1 &
for i in $(seq 1 40); do
  sleep 1
  if curl -fsS "http://127.0.0.1:$PORT/api/status" >/dev/null 2>&1; then
    IP=$(python -c 'import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.168.1.1", 80)); print(s.getsockname()[0])' 2>/dev/null)
    pil=$(timeout -k 2 15 termux-battery-status 2>/dev/null </dev/null | grep -o '"percentage": *[0-9]*' | grep -o '[0-9]*$')
    if [ -n "$pil" ]; then printf '\nPil göstergesi çalışıyor: %%%s\n' "$pil"
    else printf '\n\033[1;33mPil göstergesi için F-Droid'"'"'den Termux:API uygulamasını da yükle.\033[0m\n'; fi
    printf '\n\033[1;32mKURULUM TAMAM\033[0m\n\nTV tarayıcısında açılacak adres:\n\n    \033[1;33m%s:%s\033[0m\n\nBundan sonraki güncellemeler bilgisayardan kendiliğinden gelir.\n\n' "${IP:-telefonun-adresi}" "$PORT"
    exit 0
  fi
done
tail -n 8 "$D/kayitlar/hatalar.log" 2>/dev/null
hata "Sunucu açılmadı. Yukarıdaki hata yazısına bak ya da kayitlar/hatalar.log dosyasını incele."
