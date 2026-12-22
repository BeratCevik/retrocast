"""Hizli kanal acilisi: kanali sunucu ceker, TV hazir parcalari evin icinden alir.

- Her kanal icin en hizli cevap veren sunucu adresine baglanir (IPv4 / IPv6 yaristirilir),
  takilan baglantiyi birakip baskasindan kaldigi yerden devam eder.
- TV'ye yayinin sadece son ~45 saniyesini gosterir: takilan TV dakikalarca geride kalamaz.
- Sadece izlenen (ya da acilmak uzere olan) kanal indirilir; ayni parca bir kez iner.
"""
import collections
import hashlib
import http.client
import re
import socket
import ssl
import threading
import time
import urllib.parse

UA = "Mozilla/5.0 (Linux ) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/53.0.2785.143 Safari/537.36 OPR/40.0.2207.0"
WINDOW = 45.0          # TV'ye gosterilen sure (sn)
MAX_BYTES = 48 << 20   # bir kanal icin bellekte tutulan en fazla parca
IDLE = 25              # TV bu kadar sn istemezse kanali birak


class Unsupported(Exception):
    """Sifreli / bolunmus liste: eski yoldan acilsin."""


# ------------------------------------------------------------------ baglanti
_lock = threading.Lock()
_dns = {}              # (host, port) -> (zaman, adresler)
_best = {}             # (host, port) -> son kazanan adres
_bad = {}              # ip -> sorun cikardigi zaman
_pool = {}             # (scheme, host, port) -> [(zaman, baglanti)]
_ssl = ssl.create_default_context()
url_ok = None          # sunucu baglar: yonlendirme hedefi internette mi
stats = {"indirilen": 0}


def _addresses(host, port):
    k = (host, port)
    with _lock:
        e = _dns.get(k)
    if not e or time.time() - e[0] > 120:
        try:
            found = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except OSError:
            if not e:
                raise
            found = e[1]   # ad cozulemedi: eski adreslerle dene
        e = (time.time(), found)
        with _lock:
            _dns[k] = e
    seen, v4, v6 = set(), [], []
    for a in e[1]:
        if a[4] not in seen:
            seen.add(a[4])
            (v6 if a[0] == socket.AF_INET6 else v4).append(a)
    mix = [x for p in range(max(len(v4), len(v6))) for x in (v4[p:p + 1] + v6[p:p + 1])]
    now = time.time()
    with _lock:
        best = _best.get(k)
        mix.sort(key=lambda a: (now - _bad.get(a[4][0], 0) < 60, a[4][0] != best))
    return mix


def connect(host, port, timeout=6.0):
    """Adresleri 0.25 sn arayla yaristir, ilk baglanani dondur."""
    todo = _addresses(host, port)[:6]
    cv = threading.Condition()
    st = {"won": None, "failed": 0, "over": False}

    def attempt(a):
        s = socket.socket(a[0], socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(a[4])
        except OSError:
            s.close()
            with _lock:
                _bad[a[4][0]] = time.time()
            with cv:
                st["failed"] += 1
                cv.notify_all()
            return
        with cv:
            if st["won"] is None and not st["over"]:
                st["won"] = (s, a[4][0])
                cv.notify_all()
                return
        s.close()

    end = time.time() + timeout
    started = 0
    with cv:
        while st["won"] is None:
            if started < len(todo):
                threading.Thread(target=attempt, args=(todo[started],), daemon=True).start()
                started += 1
                cv.wait(0.25)
            else:
                left = end - time.time()
                if left <= 0 or st["failed"] >= len(todo):
                    st["over"] = True
                    raise OSError("baglanilamadi: " + host)
                cv.wait(left)
        s, ip = st["won"]
    with _lock:
        _best[(host, port)] = ip
    return s, ip


def _open(p, timeout):
    port = p.port or (443 if p.scheme == "https" else 80)
    s, ip = connect(p.hostname, port)
    s.settimeout(timeout)
    try:
        if p.scheme == "https":
            s = _ssl.wrap_socket(s, server_hostname=p.hostname)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        s.close()
        with _lock:
            _bad[ip] = time.time()
        raise
    c = http.client.HTTPConnection(p.hostname, port, timeout=timeout)
    c.sock = s
    c.ip, c.auto_open = ip, 0
    return c


def request(url, timeout=5.0, start=0):
    """GET: (cevap, son adres, baglanti). Acik baglantilar yeniden kullanilir."""
    for _ in range(6):
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            raise OSError("gecersiz adres")
        key = (p.scheme, p.hostname, p.port)
        path = (p.path or "/") + ("?" + p.query if p.query else "")
        head = {"User-Agent": UA, "Accept": "*/*", "Connection": "keep-alive"}
        if start:
            head["Range"] = "bytes=%d-" % start
        while True:
            with _lock:
                idle = _pool.get(key) or []
                t, c = idle.pop() if idle else (0, None)
            reused = c is not None
            if reused and time.time() - t > 8:
                c.close()
                continue
            try:
                if not reused:
                    c = _open(p, timeout)
                c.sock.settimeout(timeout)
                c.request("GET", path, headers=head)
                r = c.getresponse()
                break
            except (OSError, http.client.HTTPException):
                if c:
                    c.close()
                    if not reused:
                        with _lock:
                            _bad[c.ip] = time.time()
                if not reused:
                    raise
        if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            url = urllib.parse.urljoin(url, r.headers["Location"])
            if url_ok and not url_ok(url):
                c.close()
                raise OSError("yonlendirme ev agina gidiyor")
            r.read()
            release((p.scheme, p.hostname, p.port), c, r)
            continue
        if r.status not in (200, 206):
            c.close()
            raise OSError("HTTP %d" % r.status)
        r.pool_key = key
        return r, url, c
    raise OSError("cok fazla yonlendirme")


def release(key, c, r):
    if r.will_close or not r.isclosed() or c.sock is None:
        c.close()
        return
    with _lock:
        idle = _pool.setdefault(key, [])
        idle.append((time.time(), c))
        old = idle[:-4]
        del idle[:-4]
    for _, x in old:
        x.close()


def get_text(url, total=10.0):
    """Listeyi al. 1.2 sn'de gelmezse ikinci, sonra ucuncu istekle yaristir."""
    cv = threading.Condition()
    st = {"ok": None, "err": None, "done": 0}

    def go():
        try:
            r, final, c = request(url, timeout=min(6.0, total))
            body = r.read().decode("utf-8", "replace")
            release(r.pool_key, c, r)
            if "#EXTM3U" not in body:
                raise ValueError("m3u8 degil")
            with cv:
                st["ok"] = st["ok"] or (final, body)
        except Exception as ex:  # noqa: BLE001
            with cv:
                st["err"] = ex
        with cv:
            st["done"] += 1
            cv.notify_all()

    end, n = time.time() + total, 0
    with cv:
        while not st["ok"]:
            left = end - time.time()
            if left <= 0 or (n >= 4 and st["done"] >= n):
                raise st["err"] or OSError("liste gecikti")
            if n < 4:
                threading.Thread(target=go, daemon=True).start()
                n += 1
            d = st["done"]
            cv.wait_for(lambda: st["ok"] or st["done"] > d, min(left, 1.2 if n < 4 else left))
        return st["ok"]


# ------------------------------------------------------------------ parcalar
class Segment:
    def __init__(self, url):
        self.url, self.cv = url, threading.Condition()
        self.data, self.state, self.type, self.length = bytearray(), "bos", "video/mp2t", None

    def start(self):
        with self.cv:
            if self.state not in ("bos", "hata"):
                return
            self.state, self.data, self.length = "iniyor", bytearray(), None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        err = None
        for attempt in range(5):
            try:
                have = len(self.data)
                r, _, c = request(self.url, timeout=4.0 + attempt, start=have)
                skip = have if r.status == 200 else 0   # sunucu kaldigi yerden vermiyorsa bastaki kismi atla
                with self.cv:
                    if r.length is not None and self.length is None:
                        self.length = have - skip + r.length
                    self.type = r.headers.get("Content-Type") or self.type
                    self.cv.notify_all()
                while True:
                    b = r.read1(65536)
                    if not b:
                        break
                    if skip:
                        n = min(skip, len(b))
                        b, skip = b[n:], skip - n
                    with self.cv:
                        self.data += b
                        self.cv.notify_all()
                    stats["indirilen"] += len(b)
                if self.length is not None and len(self.data) < self.length:
                    c.close()
                    raise OSError("eksik parca")
                release(r.pool_key, c, r)
                with self.cv:
                    self.state = "tamam"
                    self.length = len(self.data)
                    self.cv.notify_all()
                return
            except Exception as ex:  # noqa: BLE001
                err = ex
                time.sleep(0.15 * attempt)
        with self.cv:
            self.state = "hata"
            self.cv.notify_all()
        print("parca alinamadi", str(err)[:100])

    def chunks(self):
        """Geldikce ver: once (uzunluk, tur), sonra baytlar."""
        self.start()
        with self.cv:
            self.cv.wait_for(lambda: self.length is not None or len(self.data) or self.state in ("tamam", "hata"), 25)
            if self.state == "hata" or not (self.length is not None or self.data):
                raise OSError("parca yok")
            data = self.data
            first = (self.length, self.type)
        yield first
        pos = 0
        while True:
            with self.cv:
                if not self.cv.wait_for(lambda: len(data) > pos or self.state in ("tamam", "hata") or data is not self.data, 25):
                    raise OSError("parca takildi")
                if data is not self.data:
                    raise OSError("parca yeniden basladi")
                b, st = bytes(data[pos:pos + 262144]), self.state
            if b:
                pos += len(b)
                yield b
            elif st == "tamam":
                return
            else:
                raise OSError("parca yarim kaldi")


# ------------------------------------------------------------------ kanal
def parse_media(final, body):
    """(hedef sure, ilk sira, [(sure, adres, kesinti, saat)])"""
    if re.search(r"#EXT-X-(KEY:(?!METHOD=NONE)|MAP|BYTERANGE|ENDLIST)", body):
        raise Unsupported("bu liste dogrudan acilmali")
    t = re.search(r"#EXT-X-TARGETDURATION:(\d+)", body)
    m = re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", body)
    out, dur, disc, pdt = [], 0.0, False, None
    for s in body.splitlines():
        s = s.strip()
        if s.startswith("#EXTINF:"):
            dur = float(re.match(r"#EXTINF:\s*([\d.]+)", s).group(1))
        elif s == "#EXT-X-DISCONTINUITY":
            disc = True
        elif s.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            pdt = s
        elif s and not s.startswith("#"):
            out.append((dur, urllib.parse.urljoin(final, s), disc, pdt))
            disc, pdt = False, None
    if not out:
        raise ValueError("bos liste")
    return int(t.group(1)) if t else 10, int(m.group(1)) if m else 0, out


class Channel:
    def __init__(self, url, choose):
        self.url, self.choose = url, choose
        self.id = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
        self.cv = threading.Condition()
        self.items = collections.deque()   # (no, sure, adres, kesinti, saat)
        self.segs = collections.OrderedDict()   # no -> Segment
        self.last_src, self.next_no, self.disc_seq, self.target = None, 0, 0, 10
        self.used, self.watched, self.running, self.error = time.time(), False, False, None
        self.opened, self.ready, self.media = time.time(), None, None

    # --- disaridan
    def touch(self, watch):
        with self.cv:
            self.used = time.time()
            grow = watch and not self.watched
            self.watched = self.watched or watch
            if not self.running:
                self.running, self.error, self.opened = True, None, time.time()
                threading.Thread(target=self._run, daemon=True).start()
        if grow:
            self._prefetch()

    def playlist(self, base, wait=14.0):
        self.touch(True)
        with self.cv:
            self.cv.wait_for(lambda: self.items or self.error, wait)
            if isinstance(self.error, Unsupported) or not self.items:
                raise self.error or OSError("kanal gecikti")
            items = list(self.items)
            out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:%d" % self.target,
                   "#EXT-X-MEDIA-SEQUENCE:%d" % items[0][0], "#EXT-X-DISCONTINUITY-SEQUENCE:%d" % self.disc_seq]
        for no, dur, _, disc, pdt in items:
            if disc:
                out.append("#EXT-X-DISCONTINUITY")
            if pdt:
                out.append(pdt)
            out += ["#EXTINF:%.3f," % dur, "%s/akis/%s/%d.ts" % (base, self.id, no)]
        return "\n".join(out) + "\n"

    def segment(self, no):
        self.touch(True)
        with self.cv:
            return self.segs[no]

    # --- icerde
    def _merge(self, final, body):
        target, first, found = parse_media(final, body)
        with self.cv:
            self.target = max(target, int(max(f[0] for f in found) + 0.5))
            last = first + len(found) - 1
            if self.last_src is None:
                # basta listenin sadece sonu
                keep, total = 0, 0.0
                for f in reversed(found):
                    if keep >= 3 and total + f[0] > WINDOW:
                        break
                    keep, total = keep + 1, total + f[0]
                self.next_no = max(self.next_no, last - keep + 1)
                new = found[-keep:]
            elif last < self.last_src - 5:       # yayin numaralamayi sifirladi
                new = [(f[0], f[1], f[2] or i == 0, f[3]) for i, f in enumerate(found[-3:])]
            else:
                skip = self.last_src + 1 - first
                new = found[max(0, skip):]
                if skip < 0 and new:             # arada parca kacti
                    new[0] = (new[0][0], new[0][1], True, new[0][3])
            if not new:
                return False
            self.last_src = last
            for f in new:
                self.items.append((self.next_no,) + f)
                self.segs[self.next_no] = Segment(f[1])
                self.next_no += 1
            while len(self.items) > 3 and sum(i[1] for i in self.items) - self.items[0][1] >= WINDOW - 5:
                if self.items.popleft()[3]:
                    self.disc_seq += 1
            # listeden dusen parcalar kisa sure daha istenebilir
            while self.segs and next(iter(self.segs)) < self.items[0][0] - 4:
                self.segs.popitem(last=False)
            self.ready = self.ready or time.time()
            self.error = None
            self.cv.notify_all()
        self._prefetch()
        return True

    def _prefetch(self):
        with self.cv:
            nos = [i[0] for i in self.items][-3:]
            # sadece hazirlanan (henuz izlenmeyen) kanalda tek parca: kota bosa gitmesin
            todo = [self.segs[n] for n in (nos if self.watched else nos[:1]) if n in self.segs]
            size = sum(len(s.data) for s in self.segs.values())
            for s in list(self.segs.values()):
                if size <= MAX_BYTES:
                    break
                if s.state == "tamam" and s not in todo:
                    with s.cv:
                        size -= len(s.data)
                        s.data, s.state, s.length = bytearray(), "bos", None
                        s.cv.notify_all()
        for s in todo:
            if s.state == "bos":
                s.start()

    def _run(self):
        fails = 0
        while True:
            with self.cv:
                if time.time() - self.used > (IDLE if self.watched else 8):
                    # birakildi: bir daha acilinca temiz baslasin
                    self.running, self.watched, self.last_src, self.ready, self.media = False, False, None, None, None
                    self.items.clear()
                    self.segs.clear()
                    return
            t = time.time()
            changed = False
            try:
                if self.media is None:
                    self.media = self.choose(self.url, fails > 0)
                changed = self._merge(*get_text(self.media, 8.0))
                fails = 0
            except Exception as ex:  # noqa: BLE001
                fails += 1
                if fails >= 2 or not self.items:
                    self.media = None             # adres eskimis olabilir: bastan coz
                if isinstance(ex, Unsupported) or fails >= 3:
                    with self.cv:
                        self.error = ex
                        self.cv.notify_all()
                        if isinstance(ex, Unsupported) or fails >= 12:
                            self.running = False
                            return
            wait = min(self.target / 2.0, 5.0) if changed else min(1.5, self.target / 3.0)
            time.sleep(max(0.3, wait - (time.time() - t)))


channels = {}          # (adres, ayar) -> Channel


def channel(url, quality, choose):
    with _lock:
        c = channels.get((url, quality))
        if c is None:
            c = channels[(url, quality)] = Channel(url, choose)
            c.id = hashlib.sha1((quality + url).encode("utf-8")).hexdigest()[:10]
        return c


def by_id(cid):
    with _lock:
        for c in channels.values():
            if c.id == cid:
                return c
    raise KeyError(cid)


def leave_others(keep):
    """Baska kanala gecildi: oncekini indirmeyi hemen birak."""
    with _lock:
        rest = [c for c in channels.values() if c is not keep]
    for c in rest:
        with c.cv:
            c.used = 0
