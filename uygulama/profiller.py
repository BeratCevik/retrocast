"""Profiller, PIN ve yas siniri.

- Her panel (bilgisayar / telefon) bir profil secer; sunucu ona bir oturum anahtari verir.
- Cocuk profili sadece cocuk kanallarini, radyolari ve yas sinirina uyan filmleri acabilir;
  ayar, kitaplik duzenleme ve sistem islemleri yapamaz.
- "Cocuk kilidi" TV'nin kendisini kilitler: TV'de sadece izin verilen icerik acilir, kilit
  bir yetiskin PIN'i ile (panelden ya da TV'de rakam tuslariyla) acilir.
- PIN'ler duz metin saklanmaz (PBKDF2). Ust uste 5 yanlis PIN'de 5 dakika bekletilir.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time

FILE = os.environ.get("TVCAST_PROFIL_FILE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiller.json")
COLORS = ("#D9775F", "#6E8BD8", "#4FA585", "#C99A4A", "#8F79CF", "#C9708F")
KIDS_CHANNELS = ("TRT Çocuk", "Minika Çocuk", "Minika Go", "TRT Diyanet Çocuk", "Cartoon Network", "Cartoonito", "TRT Belgesel")
AGES = (0, 7, 13, 18)

_lock = threading.Lock()
_fails = {"n": 0, "until": 0.0}


def _default():
    return {"profiller": [{"id": "aile", "ad": "Aile", "renk": COLORS[1], "cocuk": False, "yas": 18},
                          {"id": "cocuk", "ad": "Çocuk", "renk": COLORS[3], "cocuk": True, "yas": 7}],
            "oturumlar": {}, "tv_kilit": None}


try:
    with open(FILE, encoding="utf-8") as _f:
        data = json.load(_f)
    data.setdefault("oturumlar", {})
    data.setdefault("tv_kilit", None)
except (OSError, ValueError):
    data = _default()


def _save():
    tmp = FILE + ".yeni"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), 120000).hex()


def public(p):
    return {"id": p["id"], "ad": p["ad"], "renk": p["renk"], "cocuk": bool(p.get("cocuk")),
            "yas": p.get("yas", 18), "pinli": bool(p.get("pin"))}


def listing():
    with _lock:
        return {"profiller": [public(p) for p in data["profiller"]], "tv_kilit": data.get("tv_kilit"),
                "pin_var": any(p.get("pin") and not p.get("cocuk") for p in data["profiller"])}


def find(pid):
    return next((p for p in data["profiller"] if p["id"] == pid), None)


class PinError(Exception):
    pass


def _wrong():
    _fails["n"] += 1
    if _fails["n"] >= 5:
        _fails.update(n=0, until=time.time() + 300)
        raise PinError("Çok fazla yanlış deneme. 5 dakika sonra tekrar dene.")
    raise PinError("PIN yanlış")


def _waiting():
    left = _fails["until"] - time.time()
    if left > 0:
        raise PinError("Çok fazla yanlış deneme. %d saniye sonra tekrar dene." % int(left + 1))


def _matches(p, pin):
    return bool(p.get("pin")) and re.fullmatch(r"\d{4}", str(pin or "")) is not None and \
        secrets.compare_digest(_hash(str(pin), p["tuz"]), p["pin"])


def check_pin(p, pin):
    """Profilin PIN'i dogru mu. Ust uste yanlista bekletir."""
    if not p.get("pin"):
        return True
    _waiting()
    if _matches(p, pin):
        _fails["n"] = 0
        return True
    _wrong()


def adult_pin_ok(pin):
    """Herhangi bir yetiskin profilin PIN'i (TV'de kilit acmak icin)."""
    with _lock:
        adults = [p for p in data["profiller"] if not p.get("cocuk") and p.get("pin")]
        if not adults:
            return True
        _waiting()
        if any(_matches(p, pin) for p in adults):
            _fails["n"] = 0
            return True
        _wrong()


def login(pid, pin):
    with _lock:
        p = find(pid)
        if not p:
            raise KeyError(pid)
        check_pin(p, pin)
        token = secrets.token_urlsafe(24)
        data["oturumlar"][token] = {"id": pid, "t": time.time()}
        for old in sorted(data["oturumlar"], key=lambda k: data["oturumlar"][k]["t"])[:-60]:
            del data["oturumlar"][old]
        _save()
        return token, public(p)


def who(token):
    """Oturum anahtarinin profili. Anahtar yoksa: PIN'siz ilk yetiskin, o da yoksa cocuk kurallari."""
    with _lock:
        s = data["oturumlar"].get(token or "")
        p = find(s["id"]) if s else None
        if p:
            return p
        free = next((x for x in data["profiller"] if not x.get("cocuk") and not x.get("pin")), None)
        return free or {"id": "", "ad": "Misafir", "cocuk": True, "yas": 7, "renk": COLORS[0]}


def save(body, actor):
    """Profil ekle / degistir (sadece yetiskin)."""
    with _lock:
        pid = str(body.get("id") or "")
        p = find(pid) if pid else None
        if pid and not p:
            raise KeyError(pid)
        if not p:
            if len(data["profiller"]) >= 8:
                raise ValueError("En fazla 8 profil olabilir")
            p = {"id": secrets.token_hex(4), "renk": COLORS[len(data["profiller"]) % len(COLORS)]}
            data["profiller"].append(p)
        name = str(body.get("ad", p.get("ad", ""))).strip()[:24]
        if not name:
            raise ValueError("Profil adı boş olamaz")
        p["ad"] = name
        if body.get("renk") in COLORS:
            p["renk"] = body["renk"]
        if "cocuk" in body:
            p["cocuk"] = bool(body["cocuk"])
        if body.get("yas") in AGES:
            p["yas"] = body["yas"]
        p.setdefault("yas", 7 if p.get("cocuk") else 18)
        if "pin" in body:
            pin = str(body["pin"] or "")
            if pin == "":
                p.pop("pin", None)
                p.pop("tuz", None)
            elif re.fullmatch(r"\d{4}", pin):
                p["tuz"] = secrets.token_hex(16)
                p["pin"] = _hash(pin, p["tuz"])
            else:
                raise ValueError("PIN 4 rakam olmalı")
        if not any(not x.get("cocuk") for x in data["profiller"]):
            raise ValueError("En az bir yetişkin profil kalmalı")
        _save()
        return public(p)


def remove(pid):
    with _lock:
        p = find(pid)
        if not p:
            raise KeyError(pid)
        rest = [x for x in data["profiller"] if x["id"] != pid]
        if not any(not x.get("cocuk") for x in rest):
            raise ValueError("En az bir yetişkin profil kalmalı")
        data["profiller"] = rest
        data["oturumlar"] = {k: v for k, v in data["oturumlar"].items() if v["id"] != pid}
        if data.get("tv_kilit") == pid:
            data["tv_kilit"] = None
        _save()


def set_tv_lock(pid):
    with _lock:
        if pid and not (find(pid) or {}).get("cocuk"):
            raise ValueError("TV sadece bir çocuk profiline kilitlenebilir")
        if pid and not any(p.get("pin") and not p.get("cocuk") for p in data["profiller"]):
            raise ValueError("Önce bir yetişkin profile PIN koy, yoksa kilit herkes tarafından açılır")
        data["tv_kilit"] = pid or None
        _save()


def tv_lock():
    p = find(data.get("tv_kilit") or "")
    return p if p and p.get("cocuk") else None


# ------------------------------------------------------------------ yas siniri
_KIDS = re.compile(r"kelo[ğg]lan|yumurcak|ay[şs]ecik|pamuk prenses|mia and the white lion|brothers of the wind|red shoes|"
                   r"everlasting story|nasrettin hoca|alaaddin|g[üu]l[şs]ah k[üu][çc][üu]k anne", re.I)
_TEEN = re.compile(r"battal gazi|kara murat|tarkan|karao[ğg]lan|kılıç aslan|k[ıi]l[ıi][çc] aslan|120|nefes|eve giden yol|"
                   r"son osmanl[ıi]|osmanl[ıi] cumhuriyeti|ulak|istanbul'un fethi|maskeli be[şs]ler|cilal[ıi] [ıi]bo ve k[ıi]rk|"
                   r"kanl[ıi] nigar|d[üu]nyay[ıi] kurtaran", re.I)
_FAMILY_GENRE = re.compile(r"Tür:[^\n]*(Komedi|Aile|Çocuk|Animasyon|Müzikal|Fantastik)", re.I)
_FAMILY = re.compile(r"hababam|gırgıriye|g[ıi]rg[ıi]riye|tosun pa[şs]a|s[üu]t karde[şs]ler|[şs]aban|sakar [şs]akir|[çc]öp[çc][üu]ler|neşeli g[üu]nler|ne[şs]eli g[üu]nler|g[üu]len g[öo]zler|bizim aile|mavi boncuk|kibar feyzo", re.I)
_TEEN_GENRE = re.compile(r"Tür:.*(Aksiyon|Savaş|Gerilim|Polisiye|Suç)", re.I)


def age_of(item):
    """Film icin yas siniri: elle girilmisse o, yoksa adina ve turune gore tahmin."""
    if item.get("yas") in AGES:
        return item["yas"]
    text = "%s %s" % (item.get("title", ""), item.get("desc", ""))
    if _KIDS.search(item.get("title", "")):
        return 0
    if _TEEN.search(item.get("title", "")) or _TEEN_GENRE.search(text):
        return 13
    # Bilinmeyen 13+: sadece komedi / aile / cocuk turleri 7+
    if _FAMILY_GENRE.search(text) or _FAMILY.search(item.get("title", "")):
        return 7
    return 13


def allowed(profile, url, channels, radios, library):
    """Bu profil bu adresi acabilir mi."""
    if not profile.get("cocuk"):
        return True
    names = {u: n for n, u in channels}
    if names.get(url) in KIDS_CHANNELS or url in radios:
        return True
    limit = profile.get("yas", 7)
    return any(i.get("url") == url and age_of(i) <= limit for i in library)
