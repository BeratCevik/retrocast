"""Telefona gidecek paket ve guncelleme anahtari (kurulum ve guncelleme ortak kullanir)."""
import hashlib
import hmac
import io
import os
import secrets
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(HERE), "uygulama")
KEY_FILE = os.path.join(HERE, "anahtar.txt")
CODE = ("server.py", "akis.py", "kitaplik.py", "sistem.py", "profiller.py", "medya.py", "muzikler.py")
# Ilk kurulumda telefona baslangic verisi olarak gider; guncellemede asla gitmez.
# last_channel.json hic gitmez: icinde bilgisayarin adresi olabilir.
FIRST_DATA = ("kitaplik.json", "kanal_sirasi.json")
FOLDERS = ("static", "onbellek")


def key():
    """Bu bilgisayarin gizli guncelleme anahtari (ilk kez gerekince uretilir)."""
    if not os.path.isfile(KEY_FILE):
        with open(KEY_FILE, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
    with open(KEY_FILE, encoding="utf-8") as f:
        return f.read().strip()


def build(first_install=False):
    """(surum, zip baytlari)"""
    version = time.strftime("%Y%m%d-%H%M%S")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in CODE + (FIRST_DATA if first_install else ()):
            if os.path.isfile(os.path.join(APP, f)):
                z.write(os.path.join(APP, f), f)
        for folder in FOLDERS:
            for root, _, names in os.walk(os.path.join(APP, folder)):
                for n in names:
                    p = os.path.join(root, n)
                    z.write(p, os.path.relpath(p, APP).replace(os.sep, "/"))
        z.writestr("surum.txt", version + "\n")
    return version, buf.getvalue()


def sign(data):
    return hmac.new(key().encode("utf-8"), data, hashlib.sha256).hexdigest()
