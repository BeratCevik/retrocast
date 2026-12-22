"""Telefonu guncelle: yeni surumu Wi-Fi'dan telefona yollar, once telefondaki verinin yedegini alir.

Kullanim: "Telefonu guncelle" kisayolu. Termux'a dokunmak gerekmez.
"""
import concurrent.futures
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

import paket

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ADDR_FILE = os.path.join(HERE, "adres.txt")
BACKUPS = os.path.join(ROOT, "yedekler")
PORT = int(os.environ.get("TVK_PORT", "8080"))
os.system("")   # Windows konsolunda renkler


def say(msg, color=""):
    codes = {"yesil": "\033[1;32m", "kirmizi": "\033[1;31m", "sari": "\033[1;33m", "mavi": "\033[1;36m"}
    print(codes.get(color, "") + msg + ("\033[0m" if color else ""), flush=True)


def status(ip, timeout=4):
    with urllib.request.urlopen("http://%s:%d/api/status" % (ip, PORT), timeout=timeout) as r:
        s = json.loads(r.read())
    if "port" not in s or "ips" not in s:
        raise ValueError("TV Kontrolcu degil")
    return s


def find_phone():
    if os.environ.get("TVK_ADRES"):
        return os.environ["TVK_ADRES"]
    try:
        with open(ADDR_FILE, encoding="utf-8") as f:
            ip = f.read().strip()
        if ip:
            status(ip)
            return ip
    except (OSError, ValueError, urllib.error.URLError, socket.timeout):
        pass
    say("Telefon kayitli adreste yok, evdeki agda araniyor...")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.1.1", 80))
        mine = s.getsockname()[0]
    finally:
        s.close()
    net = mine.rsplit(".", 1)[0]

    def probe(n):
        ip = "%s.%d" % (net, n)
        if ip == mine:
            return None
        try:
            socket.create_connection((ip, PORT), 1.2).close()
            status(ip)
            return ip
        except (OSError, ValueError):
            return None

    with concurrent.futures.ThreadPoolExecutor(64) as ex:
        for ip in ex.map(probe, range(2, 255)):
            if ip:
                with open(ADDR_FILE, "w", encoding="utf-8") as f:
                    f.write(ip)
                return ip
    return None


def backup(ip):
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = str(int(time.time()))   # imzali istek: PIN'li profil olsa da yedek alinabilsin
    req = urllib.request.Request("http://%s:%d/api/yedek" % (ip, PORT), headers={
        "X-Zaman": stamp, "X-Imza": paket.hmac.new(paket.key().encode("utf-8"), ("yedek:" + stamp).encode("utf-8"), paket.hashlib.sha256).hexdigest()})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    path = os.path.join(BACKUPS, "yedek-%s.zip" % time.strftime("%Y-%m-%d_%H%M"))
    with open(path, "wb") as f:
        f.write(data)
    for old in sorted(x for x in os.listdir(BACKUPS) if x.startswith("yedek-"))[:-20]:
        os.remove(os.path.join(BACKUPS, old))
    return path


def send(ip, data, sig):
    req = urllib.request.Request("http://%s:%d/api/guncelle" % (ip, PORT), data=data, method="POST",
                                 headers={"X-Imza": sig, "Content-Type": "application/zip"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as ex:
        try:
            msg = json.loads(ex.read()).get("error", "")
        except ValueError:
            msg = ""
        if ex.code == 404:
            msg = "telefondaki surum otomatik guncellemeyi bilmiyor"
        raise RuntimeError(msg or "HTTP %d" % ex.code)


def main():
    say("\n  TV Kontrolcu: telefonu guncelle\n", "mavi")
    ip = find_phone()
    if not ip:
        say("Telefon bulunamadi. Telefon acik, sarjda ve ayni Wi-Fi'da mi?", "kirmizi")
        return 1
    s = status(ip)
    old = s.get("surum") or "eski"
    say("Telefon: %s   simdiki surum: %s" % (ip, old))
    if s.get("tv") and s["tv"].get("mode") not in (None, "idle") and (s.get("tv_age") or 99) < 10:
        say("Not: TV'de su an yayin acik, guncelleme sirasinda 10-20 saniye kesilecek.", "sari")
    try:
        say("Kitaplik ve ayarlarin yedegi aliniyor... " + os.path.relpath(backup(ip), ROOT))
    except Exception as ex:  # noqa: BLE001
        say("Yedek alinamadi (%s), yine de devam ediliyor." % ex, "sari")
    version, data = paket.build()
    say("Yeni surum %s gonderiliyor (%d KB)..." % (version, len(data) // 1024))
    try:
        send(ip, data, paket.sign(data))
    except Exception as ex:  # noqa: BLE001
        say("Guncelleme yapilamadi: %s" % ex, "kirmizi")
        if "anahtar" in str(ex) or "bilmiyor" in str(ex) or "imza" in str(ex):
            say("Bunun icin telefonda bir kez 'Telefona kur' adimlarini yap; sonra bu kisayol tek basina calisir.", "sari")
        return 1
    say("Telefon yeni surumle yeniden baslatiliyor...")
    end = time.time() + 150
    while time.time() < end:
        time.sleep(3)
        try:
            now = status(ip, 3).get("surum")
        except Exception:  # noqa: BLE001
            continue
        if now == version:
            say("\n  GUNCELLEME TAMAM  (%s)\n" % version, "yesil")
            say("TV sayfasi bir iki saniye icinde kendini yeniler.")
            return 0
        if now == old and time.time() > end - 60:
            break
    say("Yeni surum acilmadi; telefon kendiliginden eski surume dondu (%s)." % old, "kirmizi")
    say("Telefondaki kayitlar/guncelleme.log dosyasinda nedeni yaziyor.")
    return 1


if __name__ == "__main__":
    code = main()
    if "--sessiz" not in sys.argv:
        input("\nKapatmak icin Enter'a bas...")
    sys.exit(code)
