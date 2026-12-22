"""Sistemin bakimi: guncelleme, yedek, veri sayaci, kanal sagligi, hata kaydi.

Guncelleme: bilgisayardaki "Telefonu guncelle" kisayolu yeni surumu paket olarak yollar.
Paket, kurulumda telefona yazilan gizli anahtarla imzali olmali (HMAC-SHA256); imzasiz ya da
eski surum paket reddedilir. Dosyalar kopyalanmadan once denenir, eski surum .onceki
klasorunde saklanir; yeni surum acilmazsa baslat.sh eskisine geri doner.
"""
import builtins
import collections
import hashlib
import hmac
import io
import json
import os
import py_compile
import re
import shutil
import threading
import time
import zipfile

APP = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(APP, ".anahtar")
VERSION_FILE = os.path.join(APP, "surum.txt")
USAGE_FILE = os.environ.get("TVCAST_VERI_FILE") or os.path.join(APP, "veri.json")
HEALTH_FILE = os.environ.get("TVCAST_SAGLIK_FILE") or os.path.join(APP, "saglik.json")
# Telefonda kalan, pakette hic olmayan dosyalar
DATA = ("kitaplik.json", "kanal_sirasi.json", "ayarlar.json", "last_channel.json", "veri.json", "saglik.json",
        "profiller.json", "kanallar_ek.json", "muzik.json")
CODE_TOP = ("server.py", "akis.py", "kitaplik.py", "sistem.py", "profiller.py", "medya.py", "muzikler.py", "surum.txt")
CODE_DIRS = ("static/", "onbellek/")
STARTED = time.time()


def version():
    try:
        with open(VERSION_FILE, encoding="utf-8") as f:
            return f.read().strip() or "ilk"
    except OSError:
        return "ilk"


# ------------------------------------------------------------------ hata kaydi
log = collections.deque(maxlen=60)
_print = builtins.print


def _logging_print(*a, **kw):
    if kw.get("file") is None:
        try:
            log.append(time.strftime("%d.%m %H:%M:%S ") + " ".join(str(x) for x in a)[:300])
        except Exception:  # noqa: BLE001
            pass
    _print(*a, **kw)


builtins.print = _logging_print


# ------------------------------------------------------------------ guncelleme
class UpdateError(Exception):
    pass


def _check_names(z):
    for n in z.namelist():
        if n.startswith("/") or "\\" in n or ".." in n.split("/") or ":" in n:
            raise UpdateError("pakette gecersiz dosya adi: " + n)
        if n.endswith("/"):
            continue
        # ust klasorde yeni kod dosyalari da gelebilir (imzali pakette); veri dosyalari asla
        if not (n in CODE_TOP or n.startswith(CODE_DIRS) or re.fullmatch(r"[a-z][a-z0-9_]*\.py", n)):
            raise UpdateError("pakette beklenmeyen dosya: " + n)


def signed_request_ok(what, stamp, signature):
    """Bilgisayardaki guncelleme aracinin imzali istegi mi (yedek almak icin).

    Imza = HMAC(anahtar, "<is>:<zaman>"); zaman 5 dakikadan eski ya da ileri olamaz.
    """
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            key = f.read().strip()
        if not key or abs(time.time() - int(stamp)) > 300:
            return False
    except (OSError, ValueError, TypeError):
        return False
    want = hmac.new(key.encode("utf-8"), ("%s:%s" % (what, stamp)).encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, (signature or "").strip().lower())


def apply_update(body, signature):
    """Paketi dogrula ve kur. Basariliysa (eski, yeni) surum doner; cagiran sunucuyu kapatir."""
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            key = f.read().strip()
    except OSError:
        raise UpdateError("Bu telefonda guncelleme anahtari yok: bir kez Termux'tan kurulum yap")
    want = hmac.new(key.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, (signature or "").strip().lower()):
        raise UpdateError("imza tutmuyor: paket bu bilgisayardan gelmemis")
    z = zipfile.ZipFile(io.BytesIO(body))
    _check_names(z)
    if "server.py" not in z.namelist() or "surum.txt" not in z.namelist():
        raise UpdateError("paket eksik")
    new = z.read("surum.txt").decode("utf-8").strip()
    old = version()
    if old != "ilk" and new <= old:
        raise UpdateError("telefondaki surum (%s) bundan yeni ya da ayni" % old)
    stage = os.path.join(APP, ".yeni")
    shutil.rmtree(stage, ignore_errors=True)
    z.extractall(stage)
    for n in z.namelist():
        if n.endswith(".py"):
            try:
                py_compile.compile(os.path.join(stage, n), doraise=True)
            except py_compile.PyCompileError as ex:
                shutil.rmtree(stage, ignore_errors=True)
                raise UpdateError("yeni surumde hata: %s" % str(ex)[:200])
    # simdiki kodu sakla (geri donus icin)
    keep = os.path.join(APP, ".onceki")
    shutil.rmtree(keep, ignore_errors=True)
    os.makedirs(keep)
    for n in set(CODE_TOP) | {x for x in os.listdir(APP) if x.endswith(".py")}:
        if os.path.isfile(os.path.join(APP, n)):
            shutil.copy2(os.path.join(APP, n), os.path.join(keep, n))
    for d in CODE_DIRS:
        if os.path.isdir(os.path.join(APP, d)):
            shutil.copytree(os.path.join(APP, d), os.path.join(keep, d))
    # yeniyi yerine koy
    for root, _, names in os.walk(stage):
        for n in names:
            src = os.path.join(root, n)
            dst = os.path.join(APP, os.path.relpath(src, stage))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(src, dst)
    shutil.rmtree(stage, ignore_errors=True)
    with open(os.path.join(APP, ".guncellendi"), "w", encoding="utf-8") as f:
        json.dump({"onceki": old, "yeni": new, "zaman": time.time()}, f)
    print("guncellendi", old, "->", new)
    return old, new


def backup_zip():
    """Kitaplik, kanal sirasi ve ayarlarin kopyasi (bilgisayara yedek)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in DATA:
            p = os.path.join(APP, n)
            if not os.path.isfile(p):
                continue
            if n == "profiller.json":   # oturum anahtarlari yedege girmez
                try:
                    with open(p, encoding="utf-8") as f:
                        prof = json.load(f)
                    prof.pop("oturumlar", None)
                    z.writestr(n, json.dumps(prof, ensure_ascii=False, indent=1))
                except (OSError, ValueError):
                    pass
                continue
            z.write(p, n)
    return buf.getvalue()


def daily_backup_loop():
    """Telefonun icinde de son 7 gunun kopyasi dursun."""
    while True:
        try:
            d = os.path.join(APP, "yedekler")
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, time.strftime("%Y-%m-%d") + ".zip")
            if not os.path.exists(p):
                with open(p, "wb") as f:
                    f.write(backup_zip())
            for old in sorted(x for x in os.listdir(d) if x.endswith(".zip"))[:-7]:
                os.remove(os.path.join(d, old))
        except OSError as ex:
            print("yedek alinamadi", ex)
        time.sleep(3600)


# ------------------------------------------------------------------ veri sayaci
# Telefonun indirdigi (hizli yol) gercek bayt; TV'nin dogrudan cektigi (YouTube, film) tahmin.
RATE = ((360, 0.7), (480, 1.1), (576, 1.4), (720, 2.2), (1080, 4.0), (99999, 6.0))   # Mb/s
usage_lock = threading.Lock()
try:
    with open(USAGE_FILE, encoding="utf-8") as _f:
        usage = json.load(_f)
except (OSError, ValueError):
    usage = {}
usage.setdefault("gunler", {})
usage.setdefault("uyarilar", {})


def _today():
    return time.strftime("%Y-%m-%d")


def add_usage(real=0, guess=0):
    with usage_lock:
        g = usage["gunler"].setdefault(_today(), [0, 0])
        g[0] += int(real)
        g[1] += int(guess)


def guess_rate(state):
    """TV dogrudan cekiyorsa saniyede kac bayt (tahmini)."""
    if not isinstance(state, dict) or state.get("paused"):
        return 0
    if state.get("mode") == "youtube":
        return 1.5e6 / 8
    src = str(state.get("src") or "")
    if state.get("mode") != "video" or "/akis/" in src or state.get("buffering"):
        return 0
    try:
        h = int(str(state.get("res") or "").split("x")[1])
    except (IndexError, ValueError):
        return 0
    return next(r for top, r in RATE if h <= top) * 1e6 / 8


def month_start(day=1):
    t = time.localtime()
    y, m = t.tm_year, t.tm_mon
    if t.tm_mday < day:
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return "%04d-%02d-%02d" % (y, m, day)


def usage_summary(quota_gb=0, reset_day=1):
    with usage_lock:
        days = dict(usage["gunler"])
    start = month_start(reset_day)
    month = sum(a + b for d, (a, b) in days.items() if d >= start)
    today = days.get(_today(), [0, 0])
    last = sorted(days.items())[-30:]
    return {"bugun_gb": round(sum(today) / 1e9, 2), "ay_gb": round(month / 1e9, 2), "kota_gb": quota_gb,
            "ay_basi": start, "gunler": [[d, round((a + b) / 1e9, 2)] for d, (a, b) in last]}


def quota_warning(quota_gb, reset_day=1):
    """Kotanin %80 ve %100'unde bir kez uyari metni ver."""
    if not quota_gb:
        return None
    s = usage_summary(quota_gb, reset_day)
    for pct in (100, 80):
        key = "%s-%d" % (s["ay_basi"], pct)
        if s["ay_gb"] >= quota_gb * pct / 100:
            with usage_lock:
                if usage["uyarilar"].get(key):
                    return None
                usage["uyarilar"][key] = True
            return ("Bu ay kotanin %%%d'i kullanildi (%.1f / %g GB)" % (pct, s["ay_gb"], quota_gb))
    return None


def usage_save_loop():
    while True:
        time.sleep(60)
        with usage_lock:
            cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 120 * 86400))
            for d in [d for d in usage["gunler"] if d < cut]:
                del usage["gunler"][d]
            data = json.dumps(usage)
        try:
            with open(USAGE_FILE + ".yeni", "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(USAGE_FILE + ".yeni", USAGE_FILE)
        except OSError:
            pass


# ------------------------------------------------------------------ kanal sagligi
try:
    with open(HEALTH_FILE, encoding="utf-8") as _f:
        health = json.load(_f)
except (OSError, ValueError):
    health = {}


def check_channels(urls, check_one, slow_ok=False):
    """Her kanalin yayin listesini bir kez iste (~1 KB). YouTube canli yayinlari slow_ok ise."""
    out = {}
    for u in urls:
        if u.startswith("ytlive:") and not slow_ok:
            if u in health.get("kanallar", {}):
                out[u] = health["kanallar"][u]
            continue
        try:
            check_one(u)
            out[u] = {"ok": True}
        except Exception as ex:  # noqa: BLE001
            out[u] = {"ok": False, "hata": str(ex)[:80]}
        time.sleep(0.3)
    health.update({"kanallar": out, "zaman": time.time()})
    try:
        with open(HEALTH_FILE, "w", encoding="utf-8") as f:
            json.dump(health, f)
    except OSError:
        pass
    return out


def broken():
    return sorted(u for u, r in health.get("kanallar", {}).items() if not r.get("ok"))


# ------------------------------------------------------------------ telefon bilgisi
def machine():
    out = {"surum": version(), "acik_sure_sa": round((time.time() - STARTED) / 3600, 1)}
    try:
        with open("/proc/self/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["bellek_mb"] = round(int(line.split()[1]) / 1024)
        with open("/proc/meminfo", encoding="utf-8") as f:
            m = dict((ln.split(":")[0], int(ln.split()[1])) for ln in f if ln.split()[1:2])
        out["telefon_bos_bellek_mb"] = round(m.get("MemAvailable", 0) / 1024)
    except (OSError, ValueError, IndexError):
        pass
    try:
        du = shutil.disk_usage(APP)
        out["disk_bos_gb"] = round(du.free / 1e9, 1)
    except OSError:
        pass
    return out
