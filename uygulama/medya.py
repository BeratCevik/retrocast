"""Link cozucu, eklenen kanallar / radyolar, muzik aramasi.

Yapistirilan bir linkin ne oldugunu bulur: YouTube videosu, oynatma listesi, kanalin canli
yayini, YouTube Music sarkisi, Google Drive dosyasi, canli TV yayini, film / dizi bolumu,
radyo yayini ya da sadece bir web sayfasi. Panel buna gore dogru secenekleri gosterir.
"""
import ipaddress
import json
import os
import re
import socket
import threading
import urllib.parse
import urllib.request

APP = os.path.dirname(os.path.abspath(__file__))
EXTRA_FILE = os.environ.get("TVCAST_EK_FILE") or os.path.join(APP, "kanallar_ek.json")
UA = "Mozilla/5.0 (Linux ) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/53.0.2785.143 Safari/537.36"
YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})")
_lock = threading.Lock()


def _load_js(name, var):
    with open(os.path.join(APP, "static", name), encoding="utf-8") as f:
        body = f.read().split("window.%s = " % var, 1)[1].rstrip().rstrip(";")
    return json.loads(body)


BUILTIN_RADIOS = _load_js("radios.js", "RADIOS")
try:
    with open(EXTRA_FILE, encoding="utf-8") as _f:
        extra = json.load(_f)
except (OSError, ValueError):
    extra = []


def _save():
    with open(EXTRA_FILE + ".yeni", "w", encoding="utf-8") as f:
        json.dump(extra, f, ensure_ascii=False, indent=1)
    os.replace(EXTRA_FILE + ".yeni", EXTRA_FILE)


def extra_channels():
    return [[e["ad"], e["url"], e.get("logo", ""), 0, "ek"] for e in extra if e.get("tur") == "tv"]


def radios():
    return BUILTIN_RADIOS + [[e["ad"], e["url"], e.get("renk", "#3A4255"), "ek"] for e in extra if e.get("tur") == "radyo"]


def add_extra(name, url, kind, logo=""):
    name = str(name or "").strip()[:40]
    if kind not in ("tv", "radyo") or not name or not (re.match(r"https?://\S+$", url or "") or re.fullmatch(r"ytlive:@[\w.-]{2,60}", url or "")):
        raise ValueError("Ad ve geçerli bir adres gerekli")
    with _lock:
        if any(e["url"] == url for e in extra):
            raise ValueError("Bu yayın zaten ekli")
        extra.append({"ad": name, "url": url, "tur": kind, "logo": logo if re.match(r"https?://", logo or "") else ""})
        _save()


def remove_extra(url):
    with _lock:
        before = len(extra)
        extra[:] = [e for e in extra if e["url"] != url]
        if len(extra) == before:
            raise KeyError(url)
        _save()


# ------------------------------------------------------------------ link cozucu
def public_url(url):
    """Sadece internetteki adresler: telefon evdeki diger cihazlara (modem vb.) aracilik etmesin."""
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(p.hostname, p.port or 443)}
    except OSError:
        return False
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_url(newurl):
            raise ValueError("Bu adres internette değil")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect)


def _head(url, timeout=10):
    if not public_url(url):
        raise ValueError("Bu adres internette değil")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-65535"})
    with _opener.open(req, timeout=timeout) as r:
        return r.geturl(), (r.headers.get("Content-Type") or "").lower(), r.read(65536)


def resolve(url, yt_info, yt_list, yt_live_id):
    """Linkin turu ve onerilen islemler."""
    url = (url or "").strip()
    if url.startswith("ytlive:@"):
        url = "https://www.youtube.com/" + url[7:]
    if not re.match(r"https?://", url):
        url = "https://" + url
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    q = urllib.parse.parse_qs(p.query)
    out = {"url": url, "baslik": "", "resim": "", "sure": 0}

    if host.endswith(("youtube.com", "youtu.be")):
        vid = YT_ID.search(url)
        handle = re.match(r"/(@[\w.-]{2,60})", p.path or "")
        if q.get("list") and not vid:
            items = yt_list(q["list"][0])
            out.update(tur="liste", baslik="YouTube listesi", adet=len(items),
                       resim=items and "https://i.ytimg.com/vi/%s/mqdefault.jpg" % items[0]["id"] or "")
            out["islemler"] = ["oynat"]
            return out
        if handle and not vid:
            vid = yt_live_id(handle.group(1))
            out.update(tur="youtube_kanal", url="ytlive:" + handle.group(1), baslik=handle.group(1),
                       resim="https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid)
            out["islemler"] = ["oynat", "kanal"]
            return out
        if not vid:
            raise ValueError("Bu YouTube adresinde video bulunamadı")
        info = yt_info(vid.group(1))
        live = bool(info.get("live"))
        out.update(tur="youtube_canli" if live else ("muzik" if "music." in host else "youtube"),
                   baslik=info.get("title") or "YouTube", resim="https://i.ytimg.com/vi/%s/mqdefault.jpg" % vid.group(1),
                   url="https://www.youtube.com/watch?v=" + vid.group(1))
        out["islemler"] = ["oynat"] + ([] if live else ["kitaplik"]) + (["muzik_mix"] if not live else [])
        if q.get("list"):
            out["islemler"].insert(1, "liste")
            out["liste"] = url
        return out

    if host == "drive.google.com":
        out.update(tur="video", baslik="Google Drive videosu")
        out["islemler"] = ["oynat", "kitaplik"]
        return out

    final, ctype, head = _head(url)
    text = head.decode("utf-8", "replace")
    if "#EXTM3U" in text:
        audio_only = "#EXT-X-STREAM-INF" in text and "RESOLUTION=" not in text and re.search(r'CODECS="mp4a[^"]*"', text)
        live = "#EXT-X-ENDLIST" not in text and "#EXT-X-PLAYLIST-TYPE:VOD" not in text
        if "#EXT-X-STREAM-INF" in text and not audio_only:
            sub = re.findall(r"#EXT-X-STREAM-INF[^\n]*\n+([^\n#]+)", text)
            if sub:
                t2 = _head(urllib.parse.urljoin(final, sub[0].strip()))[2].decode("utf-8", "replace")
                live = "#EXT-X-ENDLIST" not in t2 and "#EXT-X-PLAYLIST-TYPE:VOD" not in t2
        if audio_only:
            out.update(tur="radyo", baslik="Radyo yayını")
            out["islemler"] = ["oynat", "radyo"]
        elif live:
            out.update(tur="canli", baslik="Canlı yayın")
            out["islemler"] = ["oynat", "kanal"]
        else:
            out.update(tur="video", baslik="Video")
            out["islemler"] = ["oynat", "kitaplik"]
        return out
    if ctype.startswith("audio/") or re.search(r"\.(mp3|aac|ogg|m4a)(\?|$)", p.path or "") or ctype in ("application/ogg",):
        out.update(tur="radyo", baslik="Ses yayını")
        out["islemler"] = ["oynat", "radyo"]
        return out
    if ctype.startswith("video/") or re.search(r"\.(mp4|m4v|webm|mov|mkv)(\?|$)", p.path or ""):
        out.update(tur="video", baslik=urllib.parse.unquote(os.path.basename(p.path or "")) or "Video")
        out["islemler"] = ["oynat", "kitaplik"]
        return out
    title = re.search(r"<title[^>]*>([^<]{1,120})", text, re.I)
    out.update(tur="sayfa", baslik=(title.group(1).strip() if title else host))
    out["islemler"] = ["oynat"]
    return out


# ------------------------------------------------------------------ muzik
def music_search(q, ydl):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
            "playlistend": 20, "source_address": "0.0.0.0"}
    with ydl(opts) as y:
        info = y.extract_info("https://music.youtube.com/search?q=%s#songs" % urllib.parse.quote(q), download=False)
    return [{"id": e["id"], "title": e.get("title") or ""} for e in info.get("entries") or []
            if e and re.fullmatch(r"[A-Za-z0-9_-]{11}", e.get("id") or "")]
