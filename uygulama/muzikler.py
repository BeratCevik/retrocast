"""Muzik: kaydedilen sarkilar, son calinanlar ve kendi calma listelerin (profil basina).

Sarki = {"id": YouTube video kimligi, "title": ad}. TV kendi listeni "yerel-<liste>" adli bir
YouTube listesi gibi sirayla calar (server.yt_list bunu buradan verir).
"""
import json
import os
import re
import secrets
import threading
import time

FILE = os.environ.get("TVCAST_MUZIK_FILE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "muzik.json")
VID = re.compile(r"[A-Za-z0-9_-]{11}")
_lock = threading.Lock()
try:
    with open(FILE, encoding="utf-8") as _f:
        data = json.load(_f)
except (OSError, ValueError):
    data = {}


def _save():
    with open(FILE + ".yeni", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(FILE + ".yeni", FILE)


def _me(pid):
    return data.setdefault(pid or "misafir", {"kayitli": [], "son": [], "listeler": []})


def _song(s):
    if not isinstance(s, dict) or not VID.fullmatch(str(s.get("id", ""))):
        raise ValueError("Geçersiz şarkı")
    return {"id": s["id"], "title": str(s.get("title") or "")[:200]}


def library(pid):
    with _lock:
        return json.loads(json.dumps(_me(pid)))


def played(pid, song):
    with _lock:
        me, s = _me(pid), _song(song)
        me["son"] = [s] + [x for x in me["son"] if x["id"] != s["id"]][:39]
        _save()


def toggle_saved(pid, song):
    with _lock:
        me, s = _me(pid), _song(song)
        if any(x["id"] == s["id"] for x in me["kayitli"]):
            me["kayitli"] = [x for x in me["kayitli"] if x["id"] != s["id"]]
            on = False
        else:
            me["kayitli"].insert(0, s)
            on = True
        _save()
        return on


def playlist_op(pid, body):
    """olustur / adlandir / sil / ekle / cikar / sirala"""
    with _lock:
        me, op = _me(pid), body.get("islem")
        if op == "olustur":
            name = str(body.get("ad") or "").strip()[:60]
            if not name:
                raise ValueError("Listeye bir ad ver")
            if len(me["listeler"]) >= 50:
                raise ValueError("En fazla 50 liste olabilir")
            pl = {"id": secrets.token_hex(4), "ad": name, "sarkilar": [], "t": time.time()}
            if body.get("sarki"):
                pl["sarkilar"].append(_song(body["sarki"]))
            me["listeler"].insert(0, pl)
            _save()
            return pl
        pl = next((x for x in me["listeler"] if x["id"] == body.get("liste")), None)
        if not pl:
            raise KeyError("liste")
        if op == "adlandir":
            name = str(body.get("ad") or "").strip()[:60]
            if not name:
                raise ValueError("Listeye bir ad ver")
            pl["ad"] = name
        elif op == "sil":
            me["listeler"] = [x for x in me["listeler"] if x is not pl]
        elif op == "ekle":
            s = _song(body.get("sarki"))
            if not any(x["id"] == s["id"] for x in pl["sarkilar"]):
                if len(pl["sarkilar"]) >= 500:
                    raise ValueError("Bir listede en fazla 500 şarkı olabilir")
                pl["sarkilar"].append(s)
        elif op == "cikar":
            pl["sarkilar"] = [x for x in pl["sarkilar"] if x["id"] != body.get("sarki_id")]
        elif op == "sirala":
            order = body.get("sira") or []
            by = {x["id"]: x for x in pl["sarkilar"]}
            pl["sarkilar"] = [by[i] for i in order if i in by] + [x for x in pl["sarkilar"] if x["id"] not in order]
        else:
            raise ValueError("Bilinmeyen işlem")
        _save()
        return pl


def queue(list_id):
    """TV icin: yerel-<kimlik> listesinin sarkilari (hangi profilde olursa olsun)."""
    key = list_id[6:] if list_id.startswith("yerel-") else ""
    if key.startswith("k-"):          # bir profilin kaydettikleri
        return saved_queue(key[2:]) or None
    with _lock:
        for me in data.values():
            if key == "kayitli":
                continue
            for pl in me.get("listeler", []):
                if pl["id"] == key:
                    return [dict(x) for x in pl["sarkilar"]]
    return None


def saved_queue(pid):
    with _lock:
        return [dict(x) for x in _me(pid)["kayitli"]]
