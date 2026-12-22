"""TV Cast - yerel kontrol sunucusu.

Bilgisayarda calisir. TV tarayicisi /tv sayfasini acar ve buradan komut bekler;
icerigi (video, canli yayin, YouTube) TV dogrudan internetten ceker.
Kontrol paneli: http://localhost:8080/
"""
import http.server
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import sistem  # noqa: I001  (once: hata kaydi print'i yakalar)
import akis
import ipaddress
import kitaplik
import medya
try:
    import muzikler
except ImportError:   # eski surumden gecis: muzik bolumu bir sonraki guncellemede gelir
    muzikler = None
import profiller

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080

cond = threading.Condition()
commands = []          # son komutlar: {"id": n, "type": ..., ...}
# Zamana dayali baslangic: sunucu yeniden baslasa da komut numaralari hep buyur,
# acik kalan TV sayfasi yeni komutlari kacirmaz.
next_id = int(time.time() * 10)
# TV yeniden acilinca (ya da sunucu yeniden baslayinca) kaldigi kanaldan devam etsin
LAST_FILE = os.environ.get("TVCAST_LAST_FILE") or os.path.join(os.path.dirname(ROOT), "last_channel.json")
try:
    with open(LAST_FILE, encoding="utf-8") as _f:
        last_load = json.load(_f)
except (OSError, ValueError):
    last_load = None


# Kanal sirasi: panelden degistirilir. Kanal adreslerinin listesi; listede olmayan
# kanallar (sonradan eklenenler) channels.js'deki sirayla sona eklenir.
ORDER_FILE = os.environ.get("TVCAST_ORDER_FILE") or os.path.join(os.path.dirname(ROOT), "kanal_sirasi.json")


def load_order():
    try:
        with open(ORDER_FILE, encoding="utf-8") as f:
            data = json.load(f)
            return [str(u) for u in data] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_order(order):
    if not order:
        try:
            os.remove(ORDER_FILE)  # varsayilan siraya don
        except OSError:
            pass
        return
    with open(ORDER_FILE + ".yeni", "w", encoding="utf-8") as f:
        json.dump(order, f, ensure_ascii=False, indent=1)
    os.replace(ORDER_FILE + ".yeni", ORDER_FILE)


# Veri kullanimi: kalite "yuksek" (1080p), "dengeli" (720p), "tasarruf" (480p);
# arka: bekleme ekraninda arkada yayin oynasin mi
SET_FILE = os.environ.get("TVCAST_SET_FILE") or os.path.join(os.path.dirname(ROOT), "ayarlar.json")
CAPS = {"yuksek": 1080, "dengeli": 720, "tasarruf": 576}
settings = {"kalite": "dengeli", "arka": False, "kota_gb": 0, "kota_gun": 1}


def set_settings(data):
    if data.get("kalite") in CAPS:
        settings["kalite"] = data["kalite"]
    if isinstance(data.get("arka"), bool):
        settings["arka"] = data["arka"]
    if isinstance(data.get("kota_gb"), (int, float)) and not isinstance(data["kota_gb"], bool) and 0 <= data["kota_gb"] <= 10000:
        settings["kota_gb"] = data["kota_gb"]
    if isinstance(data.get("kota_gun"), int) and 1 <= data["kota_gun"] <= 28:
        settings["kota_gun"] = data["kota_gun"]


try:
    with open(SET_FILE, encoding="utf-8") as _f:
        set_settings(json.load(_f))
except (OSError, ValueError, AttributeError):
    pass


def cap_master(body, always=False):
    """Ana listede kalite sinirina uyan tek secenegi birak (TV kendisi kalite dusurmuyor).

    Sinirin altinda secenek yoksa en dusugu kalir. Ana liste degilse ya da "yuksek" ise dokunmaz.
    """
    if (settings["kalite"] == "yuksek" and not always) or "#EXT-X-STREAM-INF" not in body:
        return body
    cap = CAPS[settings["kalite"]]
    head, found = [], []
    lines = [x.strip() for x in body.splitlines() if x.strip()]
    i = 0
    while i < len(lines):
        if not lines[i].startswith("#EXT-X-STREAM-INF"):
            if not lines[i].startswith("#EXT-X-I-FRAME-STREAM-INF"):
                head.append(lines[i])
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j].startswith("#"):
            j += 1
        if j < len(lines):
            h = re.search(r"RESOLUTION=\d+x(\d+)", lines[i])
            bw = re.search(r"[:,]BANDWIDTH=(\d+)", lines[i])
            bw = int(bw.group(1)) if bw else 0
            # cozunurluk yazmiyorsa bant genisliginden tahmin et
            height = int(h.group(1)) if h else (480 if bw < 1_300_000 else 720 if bw < 3_000_000 else 1080)
            codecs = re.search(r'CODECS="([^"]+)"', lines[i])
            video = not codecs or re.search(r"avc|hvc|hev|vp0?9|av01", codecs.group(1))
            ok = not codecs or "avc" in codecs.group(1)
            found.append((bool(ok), bool(video), height, bw, lines[i], lines[j]))
        i = j + 1
    pool = [v for v in found if v[0]] or [v for v in found if v[1]]
    if not pool:
        return body
    fit = [v for v in pool if v[2] <= cap]
    best = max(fit, key=lambda v: (v[2], v[3])) if fit else min(pool, key=lambda v: (v[2], v[3]))
    return "\n".join(head + [best[4], best[5]]) + "\n"


def save_last():
    try:
        with open(LAST_FILE, "w", encoding="utf-8") as f:
            json.dump(last_load, f, ensure_ascii=False)
    except OSError:
        pass
tv_state = {}
tv_seen = 0.0
tv_ip = None

# ---------------------------------------------------------------------------
# Yavas yayin listesi onbellegi
# Bazi CDN'ler (turknet) .m3u8 listesini bazen 20-30 sn'de veriyor; video
# parcalari ise hizli. Bu kanallarin LISTESINI bilgisayar ceker, birkac paralel
# istekle yaristirir ve son iyi kopyayi TV'ye aninda verir. Video parcalari
# yine dogrudan CDN'den TV'ye gider.
# ---------------------------------------------------------------------------
SLOW_HOSTS = ("turknet.ercdn.net",)
UA = "Mozilla/5.0 (Linux ) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/53.0.2785.143 Safari/537.36 OPR/40.0.2207.0"
pl_cache = {}           # url -> {"body": str, "final": str, "t": float, "used": float, "busy": bool}
pl_lock = threading.Lock()


def is_slow(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return any(host.endswith(h) for h in SLOW_HOSTS)


def _fetch_once(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
        if "#EXTM3U" not in body:
            raise ValueError("m3u8 degil")
        return r.geturl(), body


def fetch_race(url, n=2, timeout=10):
    """n paralel istek at, ilk basarili cevabi dondur."""
    q = queue.Queue()

    def worker(delay):
        time.sleep(delay)
        try:
            q.put(("ok", _fetch_once(url, timeout)))
        except Exception as e:  # noqa: BLE001
            q.put(("err", e))

    for i in range(n):
        threading.Thread(target=worker, args=(i * 0.7,), daemon=True).start()
    errs = 0
    end = time.time() + timeout + n
    while errs < n:
        try:
            kind, val = q.get(timeout=max(0.1, end - time.time()))
        except queue.Empty:
            break
        if kind == "ok":
            return val
        errs += 1
    raise TimeoutError("liste alinamadi")


def _refresh(url):
    try:
        final, body = fetch_race(url)
        with pl_lock:
            e = pl_cache.setdefault(url, {"used": time.time()})
            e.update(body=body, final=final, t=time.time())
    except Exception:  # noqa: BLE001
        pass
    finally:
        with pl_lock:
            if url in pl_cache:
                pl_cache[url]["busy"] = False


def get_playlist(url):
    now = time.time()
    with pl_lock:
        e = pl_cache.get(url)
        if e:
            e["used"] = now
        age = now - e["t"] if e and "t" in e else None
        start_bg = e is not None and age is not None and age > 4 and not e.get("busy")
        if start_bg:
            e["busy"] = True
    if age is not None and age < 90:  # kaynak teklese de son iyi kopyayi ver
        if start_bg:
            threading.Thread(target=_refresh, args=(url,), daemon=True).start()
        return e["final"], e["body"]
    # ilk istek ya da cok eski: beklemek zorundayiz. Kaynak aralikli tekliyor:
    # hemen hata verme, 25 sn boyunca yeniden dene.
    end = time.time() + 25
    while True:
        try:
            final, body = fetch_race(url)
            break
        except Exception:  # noqa: BLE001
            if time.time() > end:
                raise
            time.sleep(1.5)
    with pl_lock:
        pl_cache[url] = {"body": body, "final": final, "t": time.time(), "used": time.time(), "busy": False}
        for k in [k for k, v in pl_cache.items() if now - v.get("used", 0) > 300]:
            del pl_cache[k]
    return final, body


def warm_loop():
    """TV'nin son 30 sn'de istedigi listeleri 4 sn'de bir arka planda tazele."""
    while True:
        time.sleep(4)
        now = time.time()
        with pl_lock:
            todo = [u for u, e in pl_cache.items()
                    if now - e.get("used", 0) < 30 and now - e.get("t", 0) > 4 and not e.get("busy")]
            for u in todo:
                pl_cache[u]["busy"] = True
        for u in todo:
            threading.Thread(target=_refresh, args=(u,), daemon=True).start()


# ---------------------------------------------------------------------------
# Hizli kanal acilisi (akis.py): sadece kanal listesindeki adresler icin
# ---------------------------------------------------------------------------
def load_channels():
    with open(os.path.join(ROOT, "channels.js"), encoding="utf-8") as f:
        body = f.read().split("window.CHANNELS = ", 1)[1].rstrip().rstrip(";")
    return [c[1] for c in json.loads(body)]


try:
    BASE_CHANNELS = load_channels()
except (OSError, ValueError, IndexError) as _ex:
    print("kanal listesi okunamadi", _ex)
    BASE_CHANNELS = []
CHANNEL_URLS = []


def refresh_channels():
    CHANNEL_URLS[:] = BASE_CHANNELS + [c[1] for c in medya.extra_channels()]


refresh_channels()
akis.url_ok = medya.public_url   # yonlendirmelerde ev agina gitme


def channel_pairs():
    with open(os.path.join(ROOT, "channels.js"), encoding="utf-8") as f:
        body = f.read().split("window.CHANNELS = ", 1)[1].rstrip().rstrip(";")
    return [(c[0], c[1]) for c in json.loads(body)] + [(c[0], c[1]) for c in medya.extra_channels()]


def may_open(profile, url):
    """Profil (ya da kilitli TV) bu adresi acabilir mi."""
    url = real_url(url)
    return profiller.allowed(profile, url, channel_pairs(), {r[1] for r in medya.radios()}, kitaplik.all_items())
master_cache = {}      # ana liste adresi -> (zaman, son adres, icerik)


def master_url(url):
    """TRT'nin master_1080 adresi tek kalite; secenekler master.m3u8 icinde."""
    return re.sub(r"(medya\.trt\.com\.tr/.*master)_\d+\.m3u8", r"\1.m3u8", url)


def get_master(url, fresh=False, total=6):
    """Kanalin ana listesi: 15 dk'ya kadar hazir kopya; alinamazsa son 12 saatteki."""
    ask = master_url(url)
    old = master_cache.get(ask)
    if old and not fresh and time.time() - old[0] < 900 and "#EXT-X-STREAM-INF" in old[2]:
        return old[1], old[2]
    try:
        final, body = akis.get_text(ask, total)
    except Exception:  # noqa: BLE001
        if old and time.time() - old[0] < 12 * 3600 and "#EXT-X-STREAM-INF" in old[2]:
            return old[1], old[2]
        raise
    if "#EXT-X-STREAM-INF" in body:
        master_cache[ask] = (time.time(), final, body)
    return final, body


def choose_stream(url, fresh=False):
    """Kalite ayarina uyan tek yayinin adresi."""
    if settings["kalite"] == "yuksek" and "medya.trt.com.tr" in url:
        return url   # en yuksegi 1440p, TV acamiyor: 1080p adresi zaten elimizde
    final, body = get_master(url, fresh)
    if "#EXT-X-STREAM-INF" not in body:
        return url
    lines = [x for x in cap_master(body, always=True).splitlines() if x.strip()]
    if re.search(r'AUDIO="', lines[-2]) and re.search(r"TYPE=AUDIO.*URI=", "\n".join(lines)):
        raise akis.Unsupported("ses ayri yayinda")
    return urllib.parse.urljoin(final, lines[-1].strip())


def real_url(url):
    """Bu sunucu uzerinden verilen adresin (?u=) aslini bul."""
    p = urllib.parse.urlparse(url)
    if p.path.startswith(("/hls/", "/cap/", "/akis/")):
        return urllib.parse.parse_qs(p.query).get("u", [url])[0]
    return url


def live_channel(url):
    return akis.channel(url, settings["kalite"], choose_stream)


def prepare(url, watch=False):
    """Acilmak uzere olan kanali / videoyu arkada hazirlamaya basla."""
    url = real_url(url)
    fast = url in CHANNEL_URLS and not url.startswith("ytlive:")
    if watch:
        akis.leave_others(live_channel(url) if fast else None)
    if fast:
        live_channel(url).touch(watch)
        return
    vid = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    if vid or url.startswith("ytlive:@"):
        def go():
            try:
                yt_info(vid.group(1) if vid else yt_live_id(url[7:]))
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=go, daemon=True).start()


def master_loop():
    """TV acikken kanallarin kucuk ana listelerini (~1 KB) hazir tut."""
    while True:
        time.sleep(3)
        for url in CHANNEL_URLS:
            if not tv_seen or time.time() - tv_seen > 60:
                break
            if url.startswith("ytlive:"):
                continue
            ask = master_url(url)
            old = master_cache.get(ask)
            if old and time.time() - old[0] < 720:
                continue
            try:
                body = get_master(url, True, 8)[1]
                if "#EXT-X-STREAM-INF" not in body:   # tek kalite: tekrar tekrar sorma
                    master_cache[ask] = (time.time(), ask, "#EXTM3U\n")
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)


# ---------------------------------------------------------------------------
# Bakim: kanal sagligi, veri sayaci, uyku zamanlayici, YouTube arama
# ---------------------------------------------------------------------------
def check_one(url):
    if url.startswith("ytlive:"):
        yt_live_id(url[7:])
        return
    body = get_master(url, True, 10)[1]
    if "#EXTM3U" not in body:
        raise ValueError("yayin listesi gelmedi")


checking = threading.Lock()


def run_check(full):
    if not checking.acquire(blocking=False):
        return
    try:
        sistem.check_channels(CHANNEL_URLS, check_one, slow_ok=full)
    finally:
        checking.release()


def health_loop():
    time.sleep(600)
    run_check(False)
    while True:
        time.sleep(60)
        if time.strftime("%H:%M") == "04:30":   # gece: YouTube canli yayinlari dahil hepsi
            run_check(True)


def usage_loop():
    """Telefonun indirdigi gercek veriyi gunluk sayaca ekle; kota uyarisi ver."""
    last = akis.stats["indirilen"]
    while True:
        time.sleep(10)
        now = akis.stats["indirilen"]
        sistem.add_usage(real=now - last)
        last = now
        msg = sistem.quota_warning(settings["kota_gb"], settings["kota_gun"])
        if msg:
            push({"type": "bilgi", "metin": msg + ". Panelden g\u00f6r\u00fcnt\u00fc kalitesini d\u00fc\u015f\u00fcrebilirsin."})


sleep_at = 0.0         # uyku zamanlayicinin bitecegi an
sleep_warned = False


def sleep_loop():
    global sleep_at, sleep_warned
    while True:
        time.sleep(5)
        if not sleep_at:
            continue
        left = sleep_at - time.time()
        if left <= 60 and not sleep_warned:
            sleep_warned = True
            push({"type": "bilgi", "metin": "Uyku zamanlay\u0131c\u0131: yay\u0131n 1 dakika sonra kapanacak"})
        if left <= 0:
            sleep_at = 0
            akis.leave_others(None)
            push({"type": "stop"})


def yt_search(q):
    if yt_dlp is None:
        raise RuntimeError("yt-dlp kurulu degil")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
            "source_address": "0.0.0.0", "noplaylist": True}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info("ytsearch16:" + q, download=False)
    out = []
    for e in info.get("entries") or []:
        if e and re.fullmatch(r"[A-Za-z0-9_-]{11}", e.get("id") or ""):
            out.append({"id": e["id"], "title": e.get("title") or "", "kanal": e.get("channel") or e.get("uploader") or "",
                        "sure": e.get("duration"), "canli": e.get("live_status") == "is_live"})
    return out


def lock_info():
    p = profiller.tv_lock()
    if not p:
        return None
    pairs = channel_pairs()
    return {"ad": p["ad"], "kanallar": [u for n, u in pairs if profiller.allowed(p, u, pairs, set(), [])]}


def akis_state():
    """Teshis: hazirlanan kanallar ve ilk listenin kac sn'de hazir oldugu."""
    out = []
    for (url, q), c in list(akis.channels.items()):
        if c.running:
            out.append({"kanal": url[:70], "izleniyor": c.watched, "parca": len(c.items),
                        "hazir_sn": round(c.ready - c.opened, 1) if c.ready else None,
                        "hata": str(c.error)[:80] if c.error else ""})
    return {"kanallar": out, "indirilen_mb": round(akis.stats["indirilen"] / 1e6, 1)}


def prewarm(url):
    """Kanal secilir secilmez listeyi cekmeye basla; TV istediginde hazir olsun."""
    def go():
        try:
            get_playlist(url)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=go, daemon=True).start()


def rewrite_playlist(final, body, base=""):
    """Alt listeleri onbellege, video parcalarini dogrudan CDN'e yonlendir."""
    def fix(u):
        absu = urllib.parse.urljoin(final, u.strip())
        if is_slow(absu) and ".m3u8" in urllib.parse.urlparse(absu).path:
            return base + "/hls/live.m3u8?u=" + urllib.parse.quote(absu, safe="")
        return absu

    out = []
    for line in cap_master(body).splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            out.append(re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % fix(m.group(1)), s))
        else:
            out.append(fix(s))
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# YouTube: gomulu oynatici yerine videoyu yt-dlp ile coz, TV kendi oynaticisinda
# (HLS) acsin. Boylece "baska sitelerde oynatilamaz" (hata 150) engeli olmaz.
# Adresler istegi yapan IP'ye bagli: IPv4 ile cozulur (ev agindaki herkes ayni
# IPv4 ile cikar, TV de acabilir).
# ---------------------------------------------------------------------------
try:
    import yt_dlp  # noqa: E402
except ImportError:  # yt-dlp kurulu degilse YouTube eski yontemle (gomulu) acilir
    yt_dlp = None
import http.client  # noqa: E402

yt_cache = {}          # video id -> {"t": zaman, "manifest": url, "title": str}
YT_MAX_LEVEL = 0x29    # H.264 seviye 4.1
yt_lock = threading.Lock()


yt_errors = []         # son YouTube hatalari (teshis: /api/status icinde gorunur)


def yt_note(vid, ex):
    yt_errors.append("%s %s %s" % (time.strftime("%d.%m %H:%M:%S"), vid, str(ex)[:200]))
    del yt_errors[:-5]


yt_busy = {}           # video id -> kilit: ayni videoyu ayni anda iki kez cozme


def yt_info(vid):
    with yt_lock:
        mine = yt_busy.setdefault(vid, threading.Lock())
    with mine:
        return yt_info_now(vid)


def yt_info_now(vid):
    with yt_lock:
        e = yt_cache.get(vid)
        if e and time.time() - e["t"] < 3 * 3600:
            return e
    if yt_dlp is None:
        raise RuntimeError("yt-dlp kurulu degil")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "source_address": "0.0.0.0"}
    for attempt in range(2):  # ara sira tek seferlik hata geliyor: bir kez daha dene
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
            break
        except Exception as ex:  # noqa: BLE001
            yt_note(vid, ex)
            if attempt:
                raise
            time.sleep(1)
    man = next((f["manifest_url"] for f in info.get("formats", [])
                if f.get("manifest_url") and str(f.get("protocol", "")).startswith("m3u8")), None)
    if not man:
        raise RuntimeError("bu video icin HLS yok")
    e = {"t": time.time(), "manifest": man, "title": info.get("title") or "", "live": bool(info.get("is_live"))}
    with yt_lock:
        yt_cache[vid] = e
    return e


yt_titles = {}


def yt_title(vid):
    """Video basligi: oEmbed hizli (cozmeyi beklemez), olmazsa yt-dlp bilgisinden."""
    if vid in yt_titles:
        return yt_titles[vid]
    try:
        url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
            "https://www.youtube.com/watch?v=" + vid, safe="")
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8) as r:
            title = json.loads(r.read().decode("utf-8")).get("title") or ""
    except Exception:  # noqa: BLE001
        title = yt_info(vid)["title"]
    if title:
        yt_titles[vid] = title
    return title


ytlist_cache = {}  # (list, v) -> {"t": zaman, "items": [{"id", "title"}]}


def yt_list(list_id, vid=""):
    """Playlist / Mix icerigini (video id + baslik) dondur."""
    if list_id.startswith("yerel-"):   # kendi calma listen
        items = muzikler.queue(list_id) if muzikler else None
        if items is None:
            raise RuntimeError("liste bulunamadi")
        return items
    key = (list_id, vid)
    with yt_lock:
        c = ytlist_cache.get(key)
        if c and time.time() - c["t"] < 1800:
            return c["items"]
    if yt_dlp is None:
        raise RuntimeError("yt-dlp kurulu degil")
    url = ("https://www.youtube.com/watch?v=%s&list=%s" % (vid, list_id)) if vid else \
        ("https://www.youtube.com/playlist?list=%s" % list_id)
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
            "playlistend": 200, "source_address": "0.0.0.0", "noplaylist": False}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    items = [{"id": e.get("id"), "title": e.get("title") or ""} for e in (info.get("entries") or [])
             if e and re.fullmatch(r"[A-Za-z0-9_-]{11}", e.get("id") or "")]
    if vid and not any(i["id"] == vid for i in items):
        items.insert(0, {"id": vid, "title": ""})
    with yt_lock:
        ytlist_cache[key] = {"t": time.time(), "items": items}
    return items


yt_live_ids = {}   # "@hesap" -> {"t": zaman, "id": video id}


def yt_live_id(handle):
    """Kanalin su anki resmi YouTube canli yayini."""
    with yt_lock:
        c = yt_live_ids.get(handle)
        if c and time.time() - c["t"] < 3 * 3600:
            return c["id"]
    if yt_dlp is None:
        raise RuntimeError("yt-dlp kurulu degil")
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "source_address": "0.0.0.0"}) as y:
        info = y.extract_info("https://www.youtube.com/%s/live" % handle, download=False)
    if not info.get("is_live"):
        raise RuntimeError("kanal su an canli yayinda degil")
    vid = info["id"]
    man = next((f["manifest_url"] for f in info.get("formats", [])
                if f.get("manifest_url") and str(f.get("protocol", "")).startswith("m3u8")), None)
    with yt_lock:
        yt_live_ids[handle] = {"t": time.time(), "id": vid}
        if man:
            yt_cache[vid] = {"t": time.time(), "manifest": man, "title": info.get("title") or "", "live": True}
    return vid


def get_ipv4(url, timeout=20):
    """IPv4 uzerinden GET (YouTube adresleri IP'ye bagli)."""
    p = urllib.parse.urlparse(url)
    c = http.client.HTTPSConnection(p.hostname, timeout=timeout, source_address=("0.0.0.0", 0))
    try:
        c.request("GET", p.path + ("?" + p.query if p.query else ""), headers={"User-Agent": UA})
        r = c.getresponse()
        body = r.read().decode("utf-8", "replace")
        if r.status != 200:
            raise RuntimeError("HTTP %d" % r.status)
        return body
    finally:
        c.close()


# YouTube'un alt listeleri uzun videolarda dev (90 dk film: 1.3 MB, 1000+ parca,
# her adres ~1200 karakter); TV'nin oynaticisi bogulur. Alt listeleri bilgisayar
# alir, her parcaya kisa yerel adres verir (/yts/<anahtar>/<n>.ts); TV o adresi
# isteyince asil YouTube adresine yonlendirilir (302). Video yine dogrudan
# YouTube'dan TV'ye gider.
ytp_urls = {}      # anahtar -> YouTube alt liste adresi
ytp_cache = {}     # anahtar -> {"t": zaman, "segs": [adresler], "body": kisa liste (base olmadan)}
ytp_live = set()   # canli yayin anahtarlari (liste surekli degisir)


def ytp_key(url):
    import hashlib
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def ytp_register(url, live):
    k = ytp_key(url)
    with yt_lock:
        ytp_urls[k] = url
        if live:
            ytp_live.add(k)
    return k


def ytp_playlist(k, base):
    with yt_lock:
        url = ytp_urls.get(k)
        c = ytp_cache.get(k)
        live = k in ytp_live
    if not url:
        raise KeyError(k)
    if not c or time.time() - c["t"] > (3 if live else 3 * 3600):
        body = get_ipv4(url)
        seq = re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", body)
        num = int(seq.group(1)) if seq else 0   # parca numarasi = yayinin kendi sira numarasi
        segs = dict(c["segs"]) if c else {}     # canlida eski numaralar bir sure gecerli kalsin
        out = []
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                m = re.search(r'URI="([^"]+)"', s)
                if m:  # EXT-X-MAP / anahtar: kisaltma gerekmez, mutlak adres yap
                    s = s.replace(m.group(1), urllib.parse.urljoin(url, m.group(1)))
                out.append(s)
            else:
                segs[num] = urllib.parse.urljoin(url, s)
                out.append("@BASE@/yts/%s/%d.ts" % (k, num))
                num += 1
        if live and len(segs) > 400:
            for old in sorted(segs)[:-400]:
                del segs[old]
        c = {"t": time.time(), "segs": segs, "body": "\n".join(out) + "\n"}
        with yt_lock:
            ytp_cache[k] = c
    return c["body"].replace("@BASE@", base)


def ytp_segment(k, n):
    with yt_lock:
        c = ytp_cache.get(k)
    if not c or n not in c["segs"]:
        raise KeyError(n)
    return c["segs"][n]


def yt_master(vid, base="", sort=True, shorten=True):
    """TV'ye uygun ana liste: sadece H.264 (avc1) ve en fazla 1080p."""
    e = yt_info(vid)
    try:
        body = get_ipv4(e["manifest"])
    except Exception:  # noqa: BLE001  adres suresi dolmus olabilir: bir kez yeniden coz
        with yt_lock:
            yt_cache.pop(vid, None)
        e = yt_info(vid)
        body = get_ipv4(e["manifest"])
    head, variants, lines, i = [], [], body.splitlines(), 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF"):
            uri = lines[i + 1] if i + 1 < len(lines) else ""
            codecs = re.search(r'CODECS="([^"]+)"', line)
            h = re.search(r"RESOLUTION=\d+x(\d+)", line)
            bw = re.search(r"[:,]BANDWIDTH=(\d+)", line)
            height = int(h.group(1)) if h else 0
            # H.264 seviyesi (avc1.PPCCLL, LL onaltilik): TV 4.1 ustunu (or. 1080p50 = 4.2) reddediyor
            lvl = re.search(r"avc1\.[0-9A-Fa-f]{4}([0-9A-Fa-f]{2})", codecs.group(1)) if codecs else None
            level_ok = not lvl or int(lvl.group(1), 16) <= YT_MAX_LEVEL
            if (not codecs or "avc1" in codecs.group(1)) and height <= 1080 and level_ok:
                variants.append((height, int(bw.group(1)) if bw else 0, line, uri))
            i += 2
            continue
        head.append(line)
        i += 1
    # TV ilk siradakiyle baslayip pek yukseltmiyor: en iyi kalite en uste
    if sort:
        variants.sort(key=lambda v: (v[0], v[1]), reverse=True)
        cap = CAPS[settings["kalite"]]
        variants = [v for v in variants if v[0] <= cap] or variants[-1:]  # veri siniri
        # TV hep en dusuk bant genisligindekini seciyor ve yukseltmiyor: sadece en iyisini ver
        variants = variants[:1]
    live = e.get("live", False)

    def short(u):
        if not shorten:
            return u.strip()
        return "%s/ytp/%s.m3u8" % (base, ytp_register(u.strip(), live))

    head = [re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % short(m.group(1)), h) for h in head]
    out = head + [x for v in variants for x in (v[2], short(v[3]))]
    return "\n".join(out) + "\n"


def proxied(url):
    """Yavas kanal ise TV'nin bu bilgisayar uzerinden acacagi adresi dondur."""
    ips = lan_ips()
    ip = ips[0] if ips else "127.0.0.1"
    if tv_ip:
        same = [i for i in ips if i.rsplit(".", 1)[0] == tv_ip.rsplit(".", 1)[0]]
        if same:
            ip = same[0]
    return "http://%s:%d/hls/live.m3u8?u=%s" % (ip, PORT, urllib.parse.quote(url, safe=""))


def push(cmd):
    global next_id, last_load
    with cond:
        cmd["id"] = next_id
        next_id += 1
        commands.append(cmd)
        del commands[:-100]
        if cmd.get("type") == "load":
            last_load = cmd
            save_last()
        elif cmd.get("type") == "stop":
            last_load = None
            save_last()
        cond.notify_all()
    return cmd["id"]


def poll(since, timeout=20.0):
    end = time.time() + timeout
    with cond:
        if since < 0:  # TV yeni acildi
            cmd = last_load
            if cmd and cmd.get("lib"):  # film: kalinan yerden devam
                it = kitaplik.find(cmd["lib"])
                cmd = dict(cmd, start=it.get("pos", 0)) if it else cmd
            return {"last": next_id - 1, "cmds": [cmd] if cmd else []}
        while True:
            new = [c for c in commands if c["id"] > since]
            if new:
                return {"last": next_id - 1, "cmds": new}
            left = end - time.time()
            if left <= 0:
                return {"last": since, "cmds": []}
            cond.wait(left)


# ---------------------------------------------------------------------------
# Telefonun pili: sistem telefonda calisirken Termux:API uygulamasindan okunur.
# Bilgisayarda bu komut olmadigi icin gosterge hic cikmaz.
# ---------------------------------------------------------------------------
battery = {}           # {"yuzde": 80, "sarjda": True, "t": zaman}


def read_battery():
    exe = shutil.which("termux-battery-status")
    if not exe:
        return None
    # Termux:API kurulu degilse komut sonsuza kadar bekler: kendi grubunda ac, sureyi asarsa hepsini kapat
    p = subprocess.Popen([exe], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (AttributeError, OSError):
            p.kill()
        return None
    info = json.loads(out.decode("utf-8", "replace"))
    plugged = str(info.get("plugged", ""))
    return {"yuzde": max(0, min(100, int(info["percentage"]))),
            "sarjda": plugged.startswith("PLUGGED"), "sicaklik": info.get("temperature"), "t": time.time()}


def battery_loop():
    while True:
        try:
            new = read_battery()
        except Exception as ex:  # noqa: BLE001
            print("pil okunamadi", str(ex)[:100])
            new = None
        if new:
            battery.update(new)
        time.sleep(20)


def page_version():
    """TV sayfasinin surumu: guncelleme gelince TV kendini yeniler."""
    return "%x" % int(os.path.getmtime(os.path.join(ROOT, "tv.html")))


def battery_now():
    """Son okunan pil; 10 dakikadir okunamadiysa eski bilgiyi gosterme."""
    if battery and time.time() - battery["t"] < 600:
        return {"yuzde": battery["yuzde"], "sarjda": battery["sarjda"], "sicaklik": battery.get("sicaklik")}
    return None


# Kanal logolari: bir kez alinip onbellek/ klasorunde saklanir; TV ve panel buradan okur.
LOGO_DIR = os.path.join(os.path.dirname(ROOT), "onbellek")


def channel_logos():
    with open(os.path.join(ROOT, "channels.js"), encoding="utf-8") as f:
        return {c[2] for c in json.loads(f.read().split("window.CHANNELS = ", 1)[1].rstrip().rstrip(";")) if c[2]}


def image_type(b):
    return ("image/png" if b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if b[:3] == b"\xff\xd8\xff" else "image/gif" if b[:4] == b"GIF8"
            else "image/webp" if b[:4] == b"RIFF" and b[8:12] == b"WEBP" else None)


def get_logo(url):
    """Sadece hazir logoyu verir; indirme arka planda. Istek hic beklemez, komutlar gecikmez."""
    with open(os.path.join(LOGO_DIR, ytp_key(url)), "rb") as f:
        return f.read()


def logo_loop():
    """Eksik logolari teker teker, kaynaklari yormadan indir."""
    while True:
        missing = 0
        try:
            os.makedirs(LOGO_DIR, exist_ok=True)
            for url in channel_logos():
                path = os.path.join(LOGO_DIR, ytp_key(url))
                if os.path.exists(path):
                    continue
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "TVKontrolcu/1.0 (ev kullanimi)"})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        data = r.read(3_000_000)
                    if not image_type(data):
                        raise ValueError("resim degil")
                    with open(path + ".yeni", "wb") as f:
                        f.write(data)
                    os.replace(path + ".yeni", path)
                except Exception as ex:  # noqa: BLE001
                    missing += 1
                    print("logo alinamadi", url[-60:], str(ex)[:60])
                time.sleep(1.5)
        except Exception as ex:  # noqa: BLE001
            print("logo listesi okunamadi", ex)
        time.sleep(600 if missing else 6 * 3600)


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.1.1", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    def log_message(self, fmt, *args):
        if not any(p in (self.path or "") for p in ("/api/", "/yts/", "/akis/", "/logo")):
            super().log_message(fmt, *args)

    def end_headers(self):
        self.send_header("Cache-Control", "max-age=604800" if getattr(self, "keep", False) else "no-store")
        self.keep = False
        super().end_headers()

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            n = 0
        if not 0 < n <= 2_000_000:
            return {}
        raw = self.rfile.read(n).decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _lan(self):
        """Sadece ev agindan (ve bu cihazdan) gelen isteklere cevap ver."""
        try:
            ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not (ip.is_private or ip.is_loopback or ip.is_link_local):
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            host = host[1:host.find("]")] if "]" in host else host
        else:
            host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if host in ("", "localhost"):
            return True
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False   # ad ile gelen istek: baska bir siteden yonlendirilmis olabilir

    def _me(self):
        """Istegi yapan: TV ise ve kilitliyse kilitli profil, degilse panelin profili."""
        lock = profiller.tv_lock()
        if self.headers.get("X-TV") == "1" and self._is_tv():
            # TV icerik acabilir ama ayar degistiremez (bkz. _adult)
            return lock or {"id": "tv", "ad": "TV", "cocuk": False, "yas": 18, "tv": True}
        if lock and self._is_tv():
            return lock
        return profiller.who(self.headers.get("X-Profil"))

    def _is_tv(self):
        """Istek TV'nin tarayicisindan mi: TV tarayicisinin kimligi ya da bu cihazin kendisi (deneme)."""
        ua = self.headers.get("User-Agent", "")
        return any(k in ua for k in ("SmartTv", "OMI/", "Vestel", "SMART-TV", "HbbTV")) or \
            self.client_address[0] in ("127.0.0.1", "::1")

    def _adult(self):
        me = self._me()
        if me.get("cocuk") or me.get("tv"):
            self._json({"error": "Bu işlem için yetişkin profiline geç"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._lan():
            self.send_error(403)
            return
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            # Bilgisayarin kendisi acarsa panel, baska cihaz (TV) acarsa oynatici
            # TV tarayicisi -> oynatici; bilgisayar / telefon -> kumanda paneli
            ua = self.headers.get("User-Agent", "")
            is_tv = any(k in ua for k in ("SmartTv", "OMI/", "Vestel", "SMART-TV", "HbbTV"))
            local = self.client_address[0] in ("127.0.0.1", "::1") or self.client_address[0] in lan_ips()
            self.path = "/tv.html" if (is_tv and not local) else "/control.html"
        elif u.path == "/panel":
            self.path = "/control.html"
        elif u.path in ("/tv", "/tv/"):
            self.path = "/tv.html"
        elif u.path == "/api/poll":
            q = urllib.parse.parse_qs(u.query)
            try:
                since = int(q.get("since", ["-1"])[0])
            except ValueError:
                since = -1
            return self._json(dict(poll(since), pil=battery_now(), surum=page_version()))
        elif u.path.startswith("/ytp/"):
            k = u.path[5:].split(".")[0]
            try:
                data = ytp_playlist(k, "http://" + (self.headers.get("Host") or "127.0.0.1:%d" % PORT)).encode("utf-8")
            except KeyError:
                self.send_error(404)
                return
            except Exception as ex:  # noqa: BLE001
                print("YouTube listesi alinamadi", str(ex)[:100])
                self.send_error(502)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path.startswith("/yts/"):
            parts = u.path.split("/")  # ["", "yts", anahtar, "n.ts"]
            try:
                target = ytp_segment(parts[2], int(parts[3].split(".")[0]))
            except (KeyError, IndexError, ValueError):
                self.send_error(404)
                return
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        elif u.path.startswith("/yt/") or u.path.startswith("/ytlive/"):
            vid = urllib.parse.parse_qs(u.query).get("v", [""])[0]
            handle = urllib.parse.parse_qs(u.query).get("c", [""])[0]
            if u.path.startswith("/ytlive/"):
                if not re.fullmatch(r"@[\w.-]{2,60}", handle):
                    self.send_error(400)
                    return
                try:
                    vid = yt_live_id(handle)
                except Exception as ex:  # noqa: BLE001
                    print("canli yayin bulunamadi", handle, str(ex)[:100])
                    self.send_error(502)
                    return
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                self.send_error(400)
                return
            try:
                q = urllib.parse.parse_qs(u.query)
                data = yt_master(vid, "http://" + (self.headers.get("Host") or "127.0.0.1:%d" % PORT),
                                 sort=q.get("sort", ["1"])[0] != "0",
                                 shorten=q.get("short", ["1"])[0] != "0").encode("utf-8")
            except Exception as ex:  # noqa: BLE001
                with yt_lock:
                    yt_live_ids.pop(handle, None)  # yayin degismis olabilir: sonraki denemede yeniden bul
                print("YouTube cozulemedi", vid, str(ex)[:100])
                yt_note(vid, ex)
                self.send_error(502)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/akis/canli.m3u8":
            target = urllib.parse.parse_qs(u.query).get("u", [""])[0]
            if target not in CHANNEL_URLS:
                self.send_error(400)
                return
            base = "http://" + (self.headers.get("Host") or "127.0.0.1:%d" % PORT)
            data = b""
            try:
                data = live_channel(target).playlist(base).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            except Exception as ex:  # noqa: BLE001  olmadi: eski yol
                print("hizli yol acilamadi", target[:80], str(ex)[:80])
                self.send_response(302)
                self.send_header("Location", "/%s/live.m3u8?u=%s" % (
                    "hls" if is_slow(target) else "cap", urllib.parse.quote(target, safe="")))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path.startswith("/akis/"):
            sent = False
            try:
                _, _, cid, name = u.path.split("/")
                parts = akis.by_id(cid).segment(int(name.split(".")[0])).chunks()
                length, kind = next(parts)
                self.send_response(200)
                sent = True
                self.send_header("Content-Type", kind)
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.end_headers()
                for b in parts:
                    self.wfile.write(b)
            except (KeyError, ValueError):
                self.send_error(404)
            except OSError:   # kaynak koptu ya da TV vazgecti
                if not sent:
                    self.send_error(502)
                self.close_connection = True
            return
        elif u.path == "/cap/live.m3u8":
            # Kalite siniri: kanalin ana listesini tek secenege indir. Alt liste ve video
            # dogrudan kanalin sunucusundan gelir. Olmazsa asil adrese yonlendir.
            target = urllib.parse.parse_qs(u.query).get("u", [""])[0]
            if not re.match(r"https?://[^\s]+$", target) or not medya.public_url(target):
                self.send_error(400)
                return
            data = None
            try:
                final, body = (target, "") if settings["kalite"] == "yuksek" else get_master(target)
                if settings["kalite"] != "yuksek" and "#EXT-X-STREAM-INF" in body:
                    data = rewrite_playlist(final, body).encode("utf-8")
            except Exception as ex:  # noqa: BLE001
                print("kalite siniri uygulanamadi", str(ex)[:100])
            self.send_response(200 if data else 302)
            if data:
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            else:
                self.send_header("Location", target)
            self.send_header("Content-Length", str(len(data or b"")))
            self.end_headers()
            self.wfile.write(data or b"")
            return
        elif u.path == "/api/ayar":
            return self._json(settings)
        elif u.path == "/api/sistem":
            out = sistem.machine()
            out.update({"pil": battery_now(), "veri": sistem.usage_summary(settings["kota_gb"], settings["kota_gun"]),
                        "bozuk": sistem.broken(), "kontrol_zamani": sistem.health.get("zaman"),
                        "kontrol_suruyor": checking.locked(), "hatalar": list(sistem.log)[-25:],
                        "ayar": settings, "tv_age": (time.time() - tv_seen) if tv_seen else None})
            return self._json(out)
        elif u.path == "/api/yedek":
            # Yetiskin profili ya da bilgisayardaki guncelleme aracinin imzali istegi
            signed = sistem.signed_request_ok("yedek", self.headers.get("X-Zaman"), self.headers.get("X-Imza"))
            if not signed and not self._adult():
                return
            data = sistem.backup_zip()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="tv-kontrolcu-yedek-%s.zip"' % time.strftime("%Y-%m-%d"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/api/ytara":
            q = urllib.parse.parse_qs(u.query).get("q", [""])[0].strip()[:120]
            if not q:
                return self._json({"items": []})
            try:
                return self._json({"items": yt_search(q)})
            except Exception as ex:  # noqa: BLE001
                print("YouTube aramasi yapilamadi", str(ex)[:120])
                return self._json({"error": "YouTube’da arama yapılamadı, biraz sonra tekrar dene"}, 502)
        elif u.path == "/hls" or u.path.startswith("/hls/"):
            target = urllib.parse.parse_qs(u.query).get("u", [""])[0]
            if not target.startswith(("http://", "https://")) or not is_slow(target):
                self.send_error(400)
                return
            try:
                final, body = get_playlist(target)
            except Exception:  # noqa: BLE001
                self.send_error(502, "Yayin listesi alinamadi")
                return
            host = self.headers.get("Host") or "%s:%d" % (self.server.server_address[0], PORT)
            data = rewrite_playlist(final, body, "http://" + host).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/api/yttitle":
            vid = urllib.parse.parse_qs(u.query).get("v", [""])[0]
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
                return self._json({"error": "gecersiz video"}, 400)
            try:
                return self._json({"title": yt_title(vid)})
            except Exception as ex:  # noqa: BLE001
                return self._json({"error": str(ex)[:120]}, 502)
        elif u.path == "/api/ytlist":
            q = urllib.parse.parse_qs(u.query)
            lst = q.get("list", [""])[0]
            vid = q.get("v", [""])[0]
            if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", lst) or (vid and not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid)):
                return self._json({"error": "gecersiz liste"}, 400)
            try:
                return self._json({"items": yt_list(lst, vid)})
            except Exception as ex:  # noqa: BLE001
                return self._json({"error": str(ex)[:120]}, 502)
        elif u.path == "/logo":
            try:
                data = get_logo(urllib.parse.parse_qs(u.query).get("u", [""])[0])
            except Exception:  # noqa: BLE001
                self.send_error(404)
                return
            self.keep = True
            self.send_response(200)
            self.send_header("Content-Type", image_type(data) or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/api/library":
            me = self._me()
            items = [dict(i, yas=profiller.age_of(i)) for i in kitaplik.all_items()]
            if me.get("cocuk"):
                items = [i for i in items if i["yas"] <= me.get("yas", 7)]
            return self._json({"items": items})
        elif u.path == "/api/profiller":
            out = profiller.listing()
            out["ben"] = profiller.public(self._me()) if self._me().get("id") else None
            return self._json(out)
        elif u.path == "/channels.js":
            with open(os.path.join(ROOT, "channels.js"), encoding="utf-8") as f:
                data = (f.read() + "\nwindow.CHANNELS = window.CHANNELS.concat(%s);\n" % json.dumps(
                    medya.extra_channels(), ensure_ascii=False)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/radios.js":
            data = ("window.RADIOS = %s;\n" % json.dumps(medya.radios(), ensure_ascii=False)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/api/coz":
            target = urllib.parse.parse_qs(u.query).get("url", [""])[0][:2000]
            try:
                return self._json(medya.resolve(target, yt_info, yt_list, yt_live_id))
            except ValueError as ex:
                return self._json({"error": str(ex)}, 400)
            except Exception as ex:  # noqa: BLE001
                print("link cozulemedi", target[:80], str(ex)[:120])
                return self._json({"error": "Bu linke ulaşılamadı. Adresi kontrol et ya da biraz sonra tekrar dene."}, 502)
        elif u.path == "/api/muzik/kitaplik":
            if muzikler is None:
                return self._json({"kayitli": [], "son": [], "listeler": []})
            return self._json(muzikler.library(self._me().get("id")))
        elif u.path == "/api/muzik":
            q = urllib.parse.parse_qs(u.query).get("q", [""])[0].strip()[:120]
            if not q:
                return self._json({"items": []})
            if yt_dlp is None:
                return self._json({"error": "YouTube desteği kurulu değil"}, 502)
            try:
                return self._json({"items": medya.music_search(q, yt_dlp.YoutubeDL)})
            except Exception as ex:  # noqa: BLE001
                print("muzik aramasi yapilamadi", str(ex)[:120])
                return self._json({"error": "Müzik araması yapılamadı, biraz sonra tekrar dene"}, 502)
        elif u.path == "/api/order":
            return self._json({"order": load_order()})
        elif u.path == "/order.js":
            data = ("window.ORDER = %s;\nwindow.AYAR = %s;\nwindow.SURUM = %s;\nwindow.BOZUK = %s;\nwindow.KILIT = %s;\n" % (
                json.dumps(load_order(), ensure_ascii=False), json.dumps(settings), json.dumps(page_version()),
                json.dumps(sistem.broken(), ensure_ascii=False), json.dumps(lock_info(), ensure_ascii=False))).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        elif u.path == "/api/status":
            return self._json({
                "tv": tv_state,
                "tv_age": (time.time() - tv_seen) if tv_seen else None,
                "current": last_load,
                "ips": lan_ips(),
                "port": PORT,
                "pil": battery_now(),
                "yt_hata": yt_errors,
                "akis": akis_state(),
                "surum": sistem.version(),
                "uyku": max(0, round(sleep_at - time.time())) if sleep_at else 0,
                "kilit": lock_info(),
            })
        return super().do_GET()

    def _library(self, u):
        op = u.path.rsplit("/", 1)[-1]
        try:
            if op in ("add", "update", "remove", "poster") and (self._me().get("cocuk") or self._me().get("tv")):
                return self._json({"error": "Kitaplığı değiştirmek için yetişkin profiline geç"}, 403)
            if op == "poster":
                n = int(self.headers.get("Content-Length", 0) or 0)
                if not 0 < n <= 8_000_000:
                    raise ValueError("Resim en fazla 8 MB olabilir")
                iid = urllib.parse.parse_qs(u.query).get("id", [""])[0]
                return self._json({"item": kitaplik.save_poster(iid, self.rfile.read(n))})
            data = self._body()
            data = data if isinstance(data, dict) else {}
            if op == "add":
                new, dup = kitaplik.add(str(data.get("url", "")), yt_dlp.YoutubeDL if yt_dlp else None)
                return self._json({"added": new, "existing": dup})
            if op == "update":
                if data.get("yas") is not None and data.get("yas") not in profiller.AGES:
                    raise ValueError("Yaş sınırı 0, 7, 13 ya da 18 olmalı")
                return self._json({"item": kitaplik.update(str(data.get("id")), data)})
            if op == "remove":
                kitaplik.remove(str(data.get("id")))
                return self._json({"ok": True})
            if op == "play":
                it = kitaplik.find(str(data.get("id")))
                if not it:
                    raise KeyError
                if not may_open(self._me(), it["url"]):
                    return self._json({"error": "Bu film bu profilde açılamaz"}, 403)
                prepare(it["url"], watch=True)
                start = 0 if data.get("restart") else it.get("pos", 0)
                return self._json({"id": push({"type": "load", "url": it["url"], "title": it["title"], "lib": it["id"], "start": start,
                                               "group": it.get("sub", "")})})
            self.send_error(404)
        except KeyError:
            self._json({"error": "Bu kayıt artık yok"}, 404)
        except ValueError as ex:
            self._json({"error": str(ex)}, 400)
        except Exception as ex:  # noqa: BLE001
            print("kitaplik hatasi", op, str(ex)[:200])
            self._json({"error": "Bilgiler alınamadı: video kapalı, gizli ya da yaş sınırlı olabilir"}, 502)

    def _music(self, op):
        if muzikler is None:
            return self._json({"error": "Müzik bölümü bir sonraki güncellemede gelecek"}, 503)
        me, data = self._me(), self._body()
        pid = me.get("id") or "misafir"
        try:
            if op == "kaydet":
                return self._json({"kayitli": muzikler.toggle_saved(pid, data.get("sarki"))})
            if op == "liste":
                return self._json({"liste": muzikler.playlist_op(pid, data)})
            if op == "cal":
                mod = data.get("mod")
                if mod == "liste":   # kendi listen ya da kaydettiklerin, sirayla
                    lid = "yerel-k-" + pid if data.get("liste") == "kayitli" else "yerel-" + str(data.get("liste", ""))
                    items = muzikler.queue(lid) or []
                    if not items:
                        raise ValueError("Bu listede şarkı yok")
                    first = next((x for x in items if x["id"] == data.get("bas")), items[0])
                    url, title = "https://www.youtube.com/watch?v=%s&list=%s" % (first["id"], lid), first["title"]
                else:
                    s = muzikler._song(data.get("sarki"))
                    muzikler.played(pid, s)
                    url = "https://www.youtube.com/watch?v=%s%s" % (s["id"], "&list=RDAMVM" + s["id"] if mod == "mix" else "")
                    title = s["title"]
                if not may_open(me, url):
                    return self._json({"error": "Bu profilde müzik açılamaz"}, 403)
                prepare(url, watch=True)
                return self._json({"id": push({"type": "load", "url": url, "title": title})})
        except KeyError:
            return self._json({"error": "Liste bulunamadı"}, 404)
        except ValueError as ex:
            return self._json({"error": str(ex)}, 400)
        self.send_error(404)

    def _update(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if not 0 < n <= 40_000_000:
            return self._json({"error": "paket boyutu gecersiz"}, 400)
        body = self.rfile.read(n)
        try:
            old, new = sistem.apply_update(body, self.headers.get("X-Imza"))
        except sistem.UpdateError as ex:
            print("guncelleme reddedildi:", ex)
            return self._json({"error": str(ex)}, 403)
        except Exception as ex:  # noqa: BLE001
            print("guncelleme yapilamadi:", ex)
            return self._json({"error": "guncelleme yapilamadi: %s" % str(ex)[:150]}, 500)
        self._json({"ok": True, "onceki": old, "yeni": new})
        # baslat.sh sunucuyu yeni surumle yeniden acar
        threading.Timer(1.5, os._exit, args=(0,)).start()

    def do_POST(self):
        global tv_seen, tv_state, tv_ip
        if not self._lan():
            self.send_error(403)
            return
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/guncelle":
            return self._update()
        # Sadece kendi sayfalarimiz bu basligi gonderebilir; baska bir site tarayicidan komut yollayamaz
        if self.headers.get("X-TVK") != "1":
            return self._json({"error": "izin yok"}, 403)
        if u.path.startswith("/api/library/"):
            return self._library(u)
        if u.path in ("/api/kontrol", "/api/order", "/api/ayar", "/api/kanal/ekle", "/api/kanal/sil", "/api/profil/kaydet",
                      "/api/profil/sil", "/api/kilit") and not self._adult():
            return
        if u.path.startswith("/api/muzik/"):
            return self._music(u.path.rsplit("/", 1)[-1])
        if u.path == "/api/profil/giris":
            data = self._body()
            try:
                token, prof = profiller.login(str(data.get("id", "")), data.get("pin"))
            except KeyError:
                return self._json({"error": "Profil bulunamadı"}, 404)
            except profiller.PinError as ex:
                return self._json({"error": str(ex)}, 403)
            return self._json({"anahtar": token, "profil": prof})
        if u.path == "/api/profil/kaydet":
            try:
                return self._json({"profil": profiller.save(self._body(), self._me())})
            except (ValueError, KeyError) as ex:
                return self._json({"error": str(ex) if isinstance(ex, ValueError) else "Profil bulunamadı"}, 400)
        if u.path == "/api/profil/sil":
            try:
                profiller.remove(str(self._body().get("id", "")))
            except (ValueError, KeyError) as ex:
                return self._json({"error": str(ex) if isinstance(ex, ValueError) else "Profil bulunamadı"}, 400)
            return self._json({"ok": True})
        if u.path == "/api/kilit":
            try:
                profiller.set_tv_lock(self._body().get("profil"))
            except ValueError as ex:
                return self._json({"error": str(ex)}, 400)
            push({"type": "reload"})   # TV kanal listesini yeni kurala gore kursun
            return self._json({"kilit": lock_info()})
        if u.path == "/api/kilit/ac":
            try:
                profiller.adult_pin_ok(str(self._body().get("pin", "")))
            except profiller.PinError as ex:
                return self._json({"error": str(ex)}, 403)
            profiller.set_tv_lock(None)
            push({"type": "reload"})
            return self._json({"kilit": None})
        if u.path == "/api/kanal/ekle":
            data = self._body()
            try:
                medya.add_extra(data.get("ad"), str(data.get("url", "")), data.get("tur"), str(data.get("logo", "")))
            except ValueError as ex:
                return self._json({"error": str(ex)}, 400)
            refresh_channels()
            push({"type": "reload"})
            return self._json({"ok": True})
        if u.path == "/api/kanal/sil":
            try:
                medya.remove_extra(str(self._body().get("url", "")))
            except KeyError:
                return self._json({"error": "Bu yayın bulunamadı"}, 404)
            refresh_channels()
            push({"type": "reload"})
            return self._json({"ok": True})
        if u.path == "/api/kontrol":
            threading.Thread(target=run_check, args=(True,), daemon=True).start()
            return self._json({"ok": True})
        if u.path == "/api/uyku":
            global sleep_at, sleep_warned
            data = self._body()
            mins = data.get("dakika", 0) if isinstance(data, dict) else 0
            mins = mins if isinstance(mins, int) and 0 <= mins <= 600 else 0
            sleep_at, sleep_warned = (time.time() + mins * 60 if mins else 0), False
            if mins:
                push({"type": "bilgi", "metin": "Uyku zamanlay\u0131c\u0131: %d dakika sonra yay\u0131n kapanacak" % mins})
            return self._json({"uyku": mins * 60})
        if u.path == "/api/order":
            data = self._body()
            order = data.get("order") if isinstance(data, dict) else None
            if not isinstance(order, list):
                return self._json({"error": "order listesi gerekli"}, 400)
            clean = [str(x)[:2000] for x in order if x][:1000]
            save_order(clean)
            push({"type": "order", "order": clean})  # TV listesini ve numaralari kesmeden guncellesin
            return self._json({"order": clean})
        if u.path == "/api/ayar":
            data = self._body()
            set_settings(data if isinstance(data, dict) else {})
            with open(SET_FILE + ".yeni", "w", encoding="utf-8") as f:
                json.dump(settings, f)
            os.replace(SET_FILE + ".yeni", SET_FILE)
            push({"type": "ayar", "ayar": dict(settings)})  # TV yeni kaliteye hemen gecsin
            return self._json(settings)
        if u.path == "/api/hazirla":
            data = self._body()
            prepare(str(data.get("url", "")) if isinstance(data, dict) else "")
            return self._json({"ok": True})
        if u.path == "/api/cmd":
            cmd = self._body()
            if not isinstance(cmd, dict) or not cmd.get("type"):
                return self._json({"error": "type gerekli"}, 400)
            me = self._me()
            if cmd.get("type") in ("tus", "next", "prev", "kuyruk", "order", "ayar", "reload") and me.get("cocuk"):
                return self._json({"error": "Bu işlem için yetişkin profiline geç"}, 403)
            if cmd.get("type") in ("order", "ayar"):
                return self._json({"error": "Bunu ayarlar bölümünden yap"}, 400)
            if "ch" in cmd:
                try:
                    cmd["ch"] = max(0, int(cmd["ch"]))
                except (TypeError, ValueError):
                    cmd["ch"] = 0
            if cmd.get("type") == "load" and not may_open(me, str(cmd.get("url", ""))):
                return self._json({"error": "Bu içerik bu profilde ya da çocuk kilidinde açılamaz"}, 403)
            if cmd.get("type") == "load" and is_slow(str(cmd.get("url", ""))):
                prewarm(cmd["url"])
                cmd["url"] = proxied(cmd["url"])
                cmd["as"] = "video"
            if cmd.get("type") == "load":
                prepare(str(cmd.get("url", "")), watch=True)
            elif cmd.get("type") == "stop":
                akis.leave_others(None)
            return self._json({"id": push(cmd)})
        if u.path == "/api/state":
            prev = tv_seen
            tv_state = self._body()
            tv_seen = time.time()
            if prev:
                sistem.add_usage(guess=sistem.guess_rate(tv_state) * min(5.0, tv_seen - prev))
            tv_ip = self.client_address[0]
            if isinstance(tv_state, dict) and tv_state.get("lib"):
                kitaplik.progress(str(tv_state["lib"]), tv_state.get("time"), tv_state.get("duration"))
            return self._json({"ok": True})
        self.send_error(404)


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    threading.Thread(target=warm_loop, daemon=True).start()
    threading.Thread(target=logo_loop, daemon=True).start()
    threading.Thread(target=battery_loop, daemon=True).start()
    threading.Thread(target=master_loop, daemon=True).start()
    for loop in (health_loop, usage_loop, sleep_loop, sistem.usage_save_loop, sistem.daily_backup_loop):
        threading.Thread(target=loop, daemon=True).start()
    print("TV Kontrolcu surum", sistem.version())
    print(f"Kontrol paneli: http://localhost:{PORT}/")
    for ip in lan_ips():
        print(f"TV adresi:      http://{ip}:{PORT}/tv")
    sys.stdout.flush()
    srv.serve_forever()
