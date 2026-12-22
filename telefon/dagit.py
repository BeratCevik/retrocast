"""Telefona kurulum: ayni Wi-Fi'daki telefona adimlari, kurulum betigini ve programi verir.

Sadece uc adres vardir (/, /kur, /paket.zip). Ilk kez calisinca guncelleme anahtarini (anahtar.txt) uretir.
Kurulum betigi bu anahtari icerdigi icin /kur sadece bir telefona verilir: ilk indiren cihazdan baskasina kapali,
kurulumdan 30 dakika sonra (en gec 3 saatte) kendiliginden kapanir.
"""
import http.server
import io
import os
import socket
import sys
import threading

import paket  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
KURAN = None           # kurulum betigini (anahtarla birlikte) ilk indiren cihaz


def package():
    return paket.build(first_install=True)[1]


def my_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.1.1", 80))
        return s.getsockname()[0]
    finally:
        s.close()


PAGE = """<!DOCTYPE html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Telefona kur</title>
<style>body{margin:0;background:#0E1117;color:#EEF2F8;font:17px/1.55 system-ui,sans-serif;padding:22px 18px 60px;max-width:560px;margin:auto}h1{font-size:24px;margin:0 0 4px}
p{margin:6px 0}.s{color:#98A4B8}section{border-top:1px solid #2A3241;padding:18px 0}h2{font-size:18px;margin:0 0 6px}a.d,button{display:block;width:100%;box-sizing:border-box;text-align:center;background:#3D8BFF;color:#fff;
border:0;border-radius:10px;padding:14px;font:600 17px system-ui;text-decoration:none;margin-top:10px}input{width:100%;box-sizing:border-box;background:#1A202B;color:#fff;border:1px solid #2A3241;border-radius:10px;padding:13px;font:15px monospace;margin-top:8px}</style>
<h1>TV Kontrolcü’yü telefona kur</h1><p class="s">Sırayla yap, yaklaşık 10 dakika sürer. Telefon şarjda olsun.</p>
<section><h2>1. Üç uygulamayı yükle</h2><p>Sayfada en alttaki <b>Download APK</b> yazısına bas, inince aç ve yükle. Play Store’dakini yükleme, o sürüm eksik.</p>
<a class="d" href="https://f-droid.org/packages/com.termux/" target="_blank">Termux</a><a class="d" href="https://f-droid.org/packages/com.termux.boot/" target="_blank">Termux:Boot</a><a class="d" href="https://f-droid.org/packages/com.termux.api/" target="_blank">Termux:API (pil göstergesi)</a></section>
<section><h2>2. Termux:Boot’u bir kez aç</h2><p>Açıp kapatman yeterli. Böylece telefon yeniden başlayınca sistem kendiliğinden açılır.</p></section>
<section><h2>3. Termux’u aç, şunu yapıştır</h2><input id="k" readonly value="curl -s __PC__/kur | bash"><button id="b">Komutu kopyala</button>
<p>Termux ekranına basılı tut, <b>Paste</b>’e bas, sonra klavyeden Enter’a bas. “KURULUM TAMAM” yazana kadar bekle.</p></section>
<section><h2>4. Telefon uykuya geçmesin</h2><p>Ayarlar, Uygulamalar, <b>Termux</b>, Pil, <b>Pil kullanımını iyileştir</b> kısmını kapat. Aynısını Termux:Boot için de yap.</p></section>
<script>document.getElementById('b').onclick=function(){var k=document.getElementById('k');k.focus();k.setSelectionRange(0,99);document.execCommand('copy');this.textContent='Kopyalandı'}</script></html>"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        here = "%s:%d" % (self.connection.getsockname()[0], PORT)
        path = self.path.split("?")[0]
        if path in ("/kur", "/paket.zip"):
            global KURAN
            ip = self.client_address[0]
            if KURAN and ip != KURAN:
                self.send_error(403, "Kurulum baska bir cihaza yapildi")
                return
            if not KURAN and path == "/kur":
                KURAN = ip
                t = threading.Timer(30 * 60, self.server.shutdown)
                t.daemon = True
                t.start()
        if path == "/kur":
            with open(os.path.join(HERE, "kur.sh"), encoding="utf-8") as f:
                data, kind = f.read().replace("\r\n", "\n").replace("__PC__", here).replace("__ANAHTAR__", paket.key()).encode("utf-8"), "text/plain; charset=utf-8"
        elif path == "/paket.zip":
            data, kind = package(), "application/zip"
        elif path == "/":
            data, kind = PAGE.replace("__PC__", here).encode("utf-8"), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H)
    t = threading.Timer(3 * 3600, srv.shutdown)
    t.daemon = True
    t.start()
    print("\n  Telefonun tarayicisinda su adresi ac:\n\n      %s:%d\n\n  Kurulum bitince bu pencereyi kapatabilirsin.\n" % (my_ip(), PORT), flush=True)
    srv.serve_forever()
