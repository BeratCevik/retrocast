"""Film / dizi kitapligi: YouTube, Google Drive ve dogrudan video linkleri.

Bilgiler (baslik, resim, aciklama, sure) linkten otomatik alinir, panelden duzeltilebilir.
Kalinan yer de burada tutulur. Veriler: kitaplik.json, yuklenen afisler: static/afis/
"""
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.environ.get("TVCAST_LIB_FILE") or os.path.join(HERE, "kitaplik.json")
POSTERS = os.path.join(HERE, "static", "afis")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TYPES = ("film", "dizi", "diger")
MAX_LIST = 150

_lock = threading.RLock()
_items = None
_saved_at = 0.0


def _load():
    global _items
    if _items is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                data = json.load(f)
            _items = data if isinstance(data, list) else []
        except FileNotFoundError:
            _items = []
        except (OSError, ValueError):
            # Bozuk dosyanin uzerine yazma: kenara al
            try:
                os.replace(FILE, FILE + ".bozuk")
            except OSError:
                pass
            _items = []
    return _items


def _save():
    global _saved_at
    tmp = FILE + ".yeni"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)
    _saved_at = time.time()


def all_items():
    with _lock:
        return [dict(i) for i in _load()]


def find(item_id):
    with _lock:
        return next((i for i in _load() if i["id"] == item_id), None)


# ---------------------------------------------------------------- baglanti cozme

def yt_id(url):
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|embed/|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


def yt_list_id(url):
    if not re.search(r"(?:youtube\.com|youtu\.be)/", url):
        return None
    v = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("list", [""])[0]
    return v if re.fullmatch(r"[A-Za-z0-9_-]{2,64}", v) else None


def drive_id(url):
    if not re.search(r"https?://(?:drive|docs)\.google\.com/", url):
        return None
    m = re.search(r"/file/d/([A-Za-z0-9_-]{10,})", url) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", url)
    return m.group(1) if m else None


def _get(url, limit=2_000_000, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read(limit).decode("utf-8", "replace")


def clean_title(t):
    """'Salako | Restorasyonlu 4K (Kemal Sunal...)' -> 'Salako'"""
    raw = re.sub(r"\s+", " ", t or "").strip()
    parts = [p.strip(" -–|•") for p in re.split(r"\s*[|│•]\s*|\s+[-–]\s+(?=(?:Full|Tek Par|HD|4K|T[uü]rk Filmi|Yerli))", raw, flags=re.I)]
    out = next((p for p in parts if len(p) > 1), raw)
    noise = (r"[\(\[][^\)\]]*(?:HD|4K|1080|720|full|izle|restor|tek par|film)[^\)\]]*[\)\]]|\b(?:full\s*hd|ultra\s*hd|full\s*izle|tek\s*par[cç]a|"
             r"hd\s*izle|restorasyonlu|4k|1080p|720p|t[uü]rk\s*filmi|yerli\s*film|full\s*film)\b")
    c = re.sub(r"\s+", " ", re.sub(noise, " ", out, flags=re.I)).strip(" -–|:,.")
    return c if len(c) > 1 else out


def _guess_type(title, dur):
    if re.search(r"\b\d+\.?\s*b[oö]l[uü]m\b|\bsezon\b|\bepisode\b", title or "", re.I):
        return "dizi"
    return "film" if (dur or 0) >= 45 * 60 else "diger"


def _new(**kw):
    item = {"id": uuid.uuid4().hex[:10], "title": "", "sub": "", "desc": "", "year": "", "type": "diger", "image": "",
            "url": "", "source": "", "duration": 0, "pos": 0, "seen": 0, "added": time.time()}
    item.update(kw)
    return item


def _year(*texts):
    for t in texts:
        m = re.search(r"\b(19[2-9]\d|20[0-4]\d)\b", t or "")
        if m:
            return m.group(1)
    return ""


def _from_youtube(vid, ydl):
    if ydl is None:
        raise RuntimeError("yt-dlp kurulu değil")
    with ydl({"quiet": True, "no_warnings": True, "skip_download": True, "source_address": "0.0.0.0", "extractor_args": {"youtube": {"lang": ["tr"]}, "youtubetab": {"lang": ["tr"]}}}) as y:
        i = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
    title, dur, desc = i.get("title") or "", int(i.get("duration") or 0), (i.get("description") or "").strip()
    return _new(title=clean_title(title), sub=i.get("channel") or i.get("uploader") or "", desc=desc[:1500], year=_year(title, desc[:600]),
                type=_guess_type(title, dur), image=i.get("thumbnail") or "https://i.ytimg.com/vi/%s/hqdefault.jpg" % vid,
                url="https://www.youtube.com/watch?v=" + vid, source="youtube", duration=dur)


def _from_youtube_list(lst, ydl):
    if ydl is None:
        raise RuntimeError("yt-dlp kurulu değil")
    if lst.startswith("RD"):
        raise ValueError("Bu bir Mix; YouTube sürekli değiştirdiği için kitaplığa eklenmez. “Link aç” ile oynatabilirsin.")
    with ydl({"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist", "playlistend": MAX_LIST,
              "source_address": "0.0.0.0", "extractor_args": {"youtube": {"lang": ["tr"]}, "youtubetab": {"lang": ["tr"]}}}) as y:
        info = y.extract_info("https://www.youtube.com/playlist?list=" + lst, download=False)
    out = []
    for e in info.get("entries") or []:
        vid = (e or {}).get("id") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) or re.match(r"\[(?:Private|Deleted)", e.get("title") or ""):
            continue
        title, dur = e.get("title") or "", int(e.get("duration") or 0)
        out.append(_new(title=clean_title(title), sub=e.get("channel") or e.get("uploader") or info.get("title") or "", year=_year(title),
                        type=_guess_type(title, dur), image="https://i.ytimg.com/vi/%s/hqdefault.jpg" % vid,
                        url="https://www.youtube.com/watch?v=" + vid, source="youtube", duration=dur))
    if not out:
        raise ValueError("Listede açılabilen video yok")
    return out


def _from_drive(did):
    try:
        final, page = _get("https://drive.google.com/file/d/%s/view" % did)
    except Exception:  # noqa: BLE001
        raise ValueError("Drive dosyası açılamadı. Paylaşım ayarı “Bağlantıya sahip olan herkes” olmalı.")
    m = re.search(r'<meta property="og:title" content="([^"]+)"', page)
    if "accounts.google.com" in final or not m:
        raise ValueError("Drive dosyası herkese açık değil. Paylaşım ayarını “Bağlantıya sahip olan herkes” yap.")
    name = html.unescape(m.group(1))
    ext = (re.search(r"\.(\w{2,4})$", name) or [None, ""])[1].lower()
    base = re.sub(r"[._]+", " ", re.sub(r"\.\w{2,4}$", "", name)).strip()
    sub = "Google Drive"
    if ext in ("mkv", "avi", "wmv", "flv"):
        sub += ", .%s (TV açamayabilir)" % ext
    return _new(title=clean_title(base), sub=sub, year=_year(base), type="film", url="https://drive.google.com/file/d/%s/view" % did,
                image="https://drive.google.com/thumbnail?id=%s&sz=w800" % did, source="drive")


def add(url, ydl):
    """Linki cozup ekle. Dondurur: (eklenenler, zaten_var_sayisi)"""
    url = (url or "").strip()
    if not re.match(r"https?://", url, re.I):
        raise ValueError("Link http:// ya da https:// ile başlamalı")
    vid, lst, did = yt_id(url), yt_list_id(url), drive_id(url)
    if vid:
        key = "https://www.youtube.com/watch?v=" + vid
        if any(i["url"] == key for i in all_items()):
            return [], 1
        found = [_from_youtube(vid, ydl)]
    elif lst:
        found = _from_youtube_list(lst, ydl)
    elif did:
        found = [_from_drive(did)]
    elif re.search(r"drive\.google\.com/.*folders/", url):
        raise ValueError("Klasör linki açılmıyor, filmin kendi dosya linkini ekle")
    elif re.search(r"\.(?:mp4|m4v|webm|mov|m3u8)(?:[?#]|$)", url, re.I):
        name = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
        base = re.sub(r"[._]+", " ", re.sub(r"\.\w+$", "", name)).strip() or "Video"
        found = [_new(title=clean_title(base), sub=urllib.parse.urlparse(url).hostname or "", year=_year(base), type="film", url=url, source="video")]
    else:
        raise ValueError("Bu link tanınmadı. YouTube, Google Drive ya da .mp4 / .m3u8 linki ekle.")
    with _lock:
        items = _load()
        have = {i["url"] for i in items}
        fresh = [f for f in found if f["url"] not in have]
        items.extend(fresh)
        if fresh:
            _save()
    return fresh, len(found) - len(fresh)


def update(item_id, data):
    with _lock:
        it = find(item_id)
        if not it:
            raise KeyError(item_id)
        for k, n in (("title", 200), ("sub", 200), ("desc", 4000), ("year", 10)):
            if isinstance(data.get(k), str):
                it[k] = data[k].strip()[:n]
        if data.get("type") in TYPES:
            it["type"] = data["type"]
        if isinstance(data.get("image"), str) and (not data["image"] or re.match(r"https?://|/afis/[\w.-]+$", data["image"])):
            it["image"] = data["image"][:2000]
        if data.get("yas") in (0, 7, 13, 18):
            it["yas"] = data["yas"]
        if isinstance(data.get("pos"), (int, float)):
            it["pos"] = max(0, float(data["pos"]))
        _save()
        return dict(it)


def remove(item_id):
    with _lock:
        items = _load()
        it = find(item_id)
        if not it:
            raise KeyError(item_id)
        items.remove(it)
        _save()
        _drop_poster(it)


def _drop_poster(it):
    m = re.fullmatch(r"/afis/([\w-]+\.\w+)", it.get("image") or "")
    if m:
        try:
            os.remove(os.path.join(POSTERS, m.group(1)))
        except OSError:
            pass


def save_poster(item_id, data):
    """Bilgisayardan secilen resmi kaydet (tur, dosyanin icinden anlasilir)."""
    ext = ("jpg" if data[:3] == b"\xff\xd8\xff" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n"
           else "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)
    if not ext:
        raise ValueError("Resim JPG, PNG ya da WEBP olmalı")
    with _lock:
        it = find(item_id)
        if not it:
            raise KeyError(item_id)
        os.makedirs(POSTERS, exist_ok=True)
        _drop_poster(it)
        name = "%s-%d.%s" % (item_id, int(time.time()), ext)
        with open(os.path.join(POSTERS, name), "wb") as f:
            f.write(data)
        it["image"] = "/afis/" + name
        _save()
        return dict(it)


def progress(item_id, pos, dur):
    """TV'nin bildirdigi konum. Sonuna gelince basa sarilir."""
    if not isinstance(pos, (int, float)) or pos < 5:
        return
    with _lock:
        it = find(item_id)
        if not it:
            return
        if isinstance(dur, (int, float)) and dur > 0:
            it["duration"] = int(dur)
            if pos > dur - max(60, dur * 0.04):
                pos = 0
        it["pos"], it["seen"] = round(pos, 1), time.time()
        if time.time() - _saved_at > 15:
            _save()

