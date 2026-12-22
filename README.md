<p align="center"><b>English</b> | <a href="README.tr.md">Türkçe</a></p>

<p align="center">
  <img src="docs/hero.gif" width="760" alt="A sleepy old TV, a phone climbing out of a drawer, a little Python, and the TV wakes up">
</p>

<h1 align="center">Retrocast</h1>

<p align="center">
  <b>An old smart TV + an old Android phone = live TV, radio, music and films again.</b><br>
  No app store, no new hardware: just the TV's own web browser and a phone from the drawer.
</p>

<p align="center">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-FF5B3A">
  <img alt="Python 3.10+, standard library" src="https://img.shields.io/badge/python-3.10%2B%20stdlib-6E8BD8">
  <img alt="Server runs in Termux on Android" src="https://img.shields.io/badge/server-Termux%20on%20Android-4FA585">
  <img alt="TV page is plain ES5" src="https://img.shields.io/badge/TV%20page-ES5%2C%20Chrome%2053-D6A652">
</p>

<p align="center">
  <a href="https://beratcevik.github.io/retrocast/"><img src="docs/poster.jpg" width="440" alt="Play the 42-second film"></a><br>
  <a href="https://beratcevik.github.io/retrocast/"><b>&#9654; Watch the 42-second film (with sound)</b></a><br>
  <sub><a href="https://beratcevik.github.io/retrocast/tr.html">Türkçe sürümü</a></sub>
</p>

## Why

Retrocast began one winter as a fix for a 2020 Vestel TV. Its browser is stuck on Opera 40 (Chrome 53, from 2016), it has no app store, no aerial, and it can no longer open modern streaming sites. Retrocast runs a small server on an old Android phone (in Termux). The TV opens one web page, and everything else is driven from a phone or computer on the same Wi-Fi.

The interface is in Turkish (the app calls itself “TV Kontrolcü” on screen), and the bundled channel and radio lists are Turkish broadcasters' own free streams. The code is not tied to Turkey: swap the lists and it works anywhere.

## What it does

<p align="center"><img src="docs/gif-features.gif" width="640" alt="Live TV, music, the phone remote, radio and the no-signal screen"></p>

- **Live TV:** 76 channels from the broadcasters' official free streams, plus your own `.m3u8` links. The phone prepares each channel in the background, picks the fastest server, and keeps the TV at most about 45 seconds behind live. In testing, most channels switched in about 1.5 seconds.
- **Radio:** 26 stations from the broadcasters' own streams, numbered from 101 on the TV.
- **Film library:** Add YouTube or Google Drive links. Title, poster and length are filled in automatically, and you resume where you stopped. Shelves are built by actor and genre, with filters.
- **Music and YouTube:** Search YouTube Music or YouTube from the panel; tap a song and it plays on the TV, followed by similar songs. Save favourites, build your own playlists (the TV plays them in order), and see what is playing now and up next, with tap-to-skip.
- **Smart link box:** Paste any link. It recognises live channels, radio, YouTube videos, lists, channels and music, video files and web pages, and offers the right action: play, add to library, add as a channel, or add as a radio station.
- **Remote control on your phone:** A real remote: D-pad, OK, channel and volume rockers, number pad. The TV's own remote keeps working too (OK, P+/P−, digits).
- **Profiles, PIN and age limits:** A "Who's watching?" screen on the controller only; the TV never asks. Kids' profiles see only kids' channels, radio and age-appropriate films.
- **Child lock for the TV itself:** Unlock it with a grown-up PIN typed on the TV remote. Five wrong tries trigger a 5-minute wait.
- **Built for metered internet:** A quality cap (1080p, 720p, or “least data”: 576p and lower), a monthly data counter with quota warnings, no background stream on the idle screen, and an "Are you still watching?" check after 4 idle hours.
- **Looks after itself:** Every channel is health-checked nightly. A watchdog restarts the server if it hangs, backups are taken daily, and the controller shows phone battery and temperature, with a low-battery warning on the TV.
- **One-click updates:** The PC pushes new versions to the phone over Wi-Fi, signed with a secret key. If a new version fails to start, the phone rolls back on its own.

| Controller (desktop) | TV channel list | Remote (phone) |
|---|---|---|
| ![](docs/panel-home.jpg) | ![](docs/tv-guide.jpg) | ![](docs/phone-remote.jpg) |

| Radio on the TV | "No signal" screen | Channel grid |
|---|---|---|
| ![](docs/tv-radio.jpg) | ![](docs/tv-no-signal.jpg) | ![](docs/panel-channels.jpg) |

![Music: search, playlists, now playing and up next](docs/panel-music.jpg)

## How it fits together

```mermaid
flowchart LR
  PC["PC<br/>telefon/guncelle.py"] -- "signed update (HMAC)" --> S
  subgraph Phone["Android phone, Termux"]
    S["server.py :8080"]
    S --- A["akis.py<br/>fast channel path"]
    S --- PR["profiller.py<br/>profiles and PINs"]
    S --- M["medya.py<br/>links, radio, music"]
    S --- SY["sistem.py<br/>updates and backups"]
  end
  TV["TV browser, Opera 40<br/>tv.html (ES5)"] <-- "commands, HLS, audio" --> S
  C["Phone or PC browser<br/>control.html"] <-- "controller API" --> S
```

- `uygulama/`: the app (Python 3 standard library plus [yt-dlp](https://github.com/yt-dlp/yt-dlp)).
  - `server.py`: HTTP API, command queue, HLS rewriting.
  - `akis.py`: fast channel switching (connection racing, segment prefetch, live-window trimming).
  - `profiller.py`: profiles, PINs (PBKDF2), age rules, child lock.
  - `medya.py`: link resolver, radio and extra channels, music search.
  - `muzikler.py`: saved songs, recently played and playlists (per profile).
  - `sistem.py`: signed updates with rollback, backups, data counter, channel health.
  - `kitaplik.py`: the film library.
  - `static/`: `tv.html` (ES5, for old TV browsers), `control.html` (the controller), `channels.js`, `radios.js`.
- `telefon/`: setting up the phone and updating it from the PC.
  - `kur.sh`: one-time Termux installer.
  - `dagit.py`: serves the installer.
  - `guncelle.py`: pushes signed updates.
  - `paket.py`: builds the package.

## Setup

**You need:** an Android phone with [Termux](https://f-droid.org/packages/com.termux/), [Termux:Boot](https://f-droid.org/packages/com.termux.boot/) and optionally [Termux:API](https://f-droid.org/packages/com.termux.api/) for the battery gauge. Install all three from F-Droid; the Play Store builds are outdated. You also need a PC with Python 3.10+ for the one-time install and later updates, and a TV with any web browser.

1. On the PC: `python telefon/dagit.py`. It prints an address such as `192.168.1.20:8090`.
2. On the phone, open that address and follow the steps. Termux runs one command:
   `curl -s 192.168.1.20:8090/kur | bash`
3. The phone shows the TV address (for example `192.168.1.14:8080`). Open it in the TV browser and bookmark it.
4. Open the same address on any phone or PC to get the controller.
5. Later updates: `python telefon/guncelle.py` on the PC. No Termux needed.

Tip: reserve the phone's IP address in your router (DHCP reservation), and keep the phone on the charger with battery optimisation turned off for Termux.

No phone? `uygulama/baslat.ps1` runs the same server on a Windows PC.

## Security

Retrocast is meant for a trusted home network.

- The server answers **only private, local network addresses**; requests from the internet are refused.
- Every state-changing request needs a custom header, so a random website open in your browser cannot command the TV.
- The link resolver refuses local network targets, so it cannot be used to reach your router.
- PINs are stored as salted PBKDF2 hashes and rate-limited.
- Updates must be HMAC-signed with a secret key that exists only on your PC (`telefon/anahtar.txt`, git-ignored) and your phone. The one-time installer hands the key to the first device that downloads it and then shuts down. Packages are checked for path tricks and compiled before they replace anything, and a failed start rolls back.
- The TV is recognised by its browser. It may play content but cannot change settings, and the backup download (which never contains session tokens) needs a grown-up profile.
- Requests must use an IP address or `localhost` as the host name, which blocks DNS-rebinding pages.
- Redirects are checked on every hop, so a public link cannot bounce the phone into your home network.
- There are no user accounts and no TLS: anyone **on your Wi-Fi** can use the controller unless profiles have PINs. Do not expose port 8080 to the internet.

## Content and legal note

Retrocast does not host or redistribute any video. The bundled channel and radio lists point only to streams that broadcasters publish for free, on their own servers or their official delivery networks. The film library is a list of links to films the rights holders uploaded to their own YouTube channels. Stream addresses change over time; the nightly check marks dead ones. Spotify cannot be supported: its tracks are DRM-protected and only play in Spotify's own apps.

## Tested with

- Vestel 43F9401 (2020): Opera 40, Vewd OMI 4.9, 1280×720
- Samsung Galaxy A10s with Termux
- Turkcell 5G home router

## About the film

The film at the top was drawn and scored in code: Python, Pillow and NumPy for the wobbly line art, a few lines of synthesis for the music, and ffmpeg to put it together. No stock footage, no samples.

## License

MIT, see [LICENSE](LICENSE).

<p align="center"><img src="docs/gif-ending.gif" width="420" alt="The TV smiles; the end"></p>
