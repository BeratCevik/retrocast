<p align="center"><a href="README.md">English</a> | <b>Türkçe</b></p>

<p align="center">
  <img src="docs/hero-tr.gif" width="760" alt="Uykulu eski bir TV, çekmeceden çıkan bir telefon, biraz Python ve TV uyanıyor">
</p>

<h1 align="center">Retrocast</h1>

<p align="center">
  <b>Eski bir akıllı TV + eski bir Android telefon = yeniden canlı TV, radyo, müzik ve film.</b><br>
  Uygulama mağazası yok, yeni cihaz yok: sadece TV'nin kendi tarayıcısı ve çekmecedeki telefon.
</p>

<p align="center">
  <img alt="MIT lisansı" src="https://img.shields.io/badge/lisans-MIT-FF5B3A">
  <img alt="Python 3.10+, standart kütüphane" src="https://img.shields.io/badge/python-3.10%2B%20stdlib-6E8BD8">
  <img alt="Sunucu Android'de Termux ile çalışır" src="https://img.shields.io/badge/sunucu-Android'de%20Termux-4FA585">
  <img alt="TV sayfası düz ES5" src="https://img.shields.io/badge/TV%20sayfas%C4%B1-ES5%2C%20Chrome%2053-D6A652">
</p>

<p align="center">
  <a href="https://beratcevik.github.io/retrocast/tr.html"><img src="docs/poster-tr.jpg" width="440" alt="42 saniyelik filmi oynat"></a><br>
  <a href="https://beratcevik.github.io/retrocast/tr.html"><b>&#9654; 42 saniyelik filmi izle (sesli)</b></a>
</p>

## Neden

Retrocast bir kış, 2020 model bir Vestel TV için başladı. TV'nin tarayıcısı Opera 40'ta (2016'dan kalma Chrome 53) takılı kalmış; uygulama mağazası yok, anteni yok ve bugünün yayın sitelerini artık açamıyor. Retrocast eski bir Android telefonda (Termux içinde) küçük bir sunucu çalıştırıyor. TV tek bir web sayfası açıyor, gerisi aynı Wi-Fi'deki bir telefondan ya da bilgisayardan yönetiliyor.

Arayüz Türkçe (ekranda adı "TV Kontrolcü"), hazır gelen kanal ve radyo listeleri de Türk yayıncıların kendi ücretsiz yayınları. Kod Türkiye'ye bağlı değil: listeleri değiştirirsen her yerde çalışır.

## Neler yapıyor

<p align="center"><img src="docs/gif-features-tr.gif" width="640" alt="Canlı TV, müzik, telefon kumandası, radyo ve yayın yok ekranı"></p>

- **Canlı TV:** Yayıncıların resmî ücretsiz yayınlarından 76 kanal, üstüne kendi `.m3u8` linklerin. Telefon her kanalı arka planda hazırlar, en hızlı sunucuyu seçer ve TV'yi canlı yayının en fazla yaklaşık 45 saniye gerisinde tutar. Denemelerde çoğu kanal yaklaşık 1,5 saniyede geçti.
- **Radyo:** Yayıncıların kendi yayınlarından 26 istasyon, TV'de 101'den başlayarak numaralı.
- **Film kitaplığı:** YouTube ya da Google Drive linki ekle. Ad, afiş ve süre kendiliğinden dolar, kaldığın yerden devam edersin. Raflar oyuncuya ve türe göre kurulur, filtrelenebilir.
- **Müzik ve YouTube:** Panelden YouTube Music'te ya da YouTube'da ara; bir şarkıya dokun, TV'de çalsın, ardından benzer şarkılar gelsin. Beğendiklerini kaydet, kendi çalma listelerini yap (TV sırayla çalar), şu an çalanı ve sıradakileri gör, dokunarak atla.
- **Akıllı link kutusu:** Herhangi bir linki yapıştır. Canlı kanalı, radyoyu, YouTube videosunu, listeyi, kanalı, müziği, video dosyasını ve web sayfasını tanır; doğru işlemi önerir: oynat, kitaplığa ekle, kanal olarak ekle ya da radyo olarak ekle.
- **Telefonda kumanda:** Gerçek bir kumanda: yön tuşları, OK, kanal ve ses tuşları, rakam tuşları. TV'nin kendi kumandası da çalışmaya devam eder (OK, P+/P−, rakamlar).
- **Profiller, PIN ve yaş sınırı:** "Kim izliyor?" ekranı yalnızca kumandada çıkar, TV hiç sormaz. Çocuk profilleri yalnızca çocuk kanallarını, radyoyu ve yaşına uygun filmleri görür.
- **TV'nin kendisi için çocuk kilidi:** TV kumandasıyla yetişkin PIN'i girilerek açılır. Beş yanlış denemede 5 dakika beklenir.
- **Kotalı internete göre:** Kalite sınırı (1080p, 720p ya da "en az veri": 576p ve altı), aylık veri sayacı ve kota uyarıları, boşta bekleme ekranında arka planda yayın yok, 4 saat işlem olmazsa "Hâlâ izliyor musun?" sorusu.
- **Kendine bakıyor:** Her gece tüm kanallar kontrol edilir. Sunucu takılırsa bekçi onu yeniden başlatır, her gün yedek alınır; kumanda telefonun pilini ve sıcaklığını gösterir, pil azalınca TV'de uyarı çıkar.
- **Tek tıkla güncelleme:** Bilgisayar yeni sürümü Wi-Fi üzerinden, gizli bir anahtarla imzalayarak telefona gönderir. Yeni sürüm açılmazsa telefon kendiliğinden eski sürüme döner.

| Kumanda (masaüstü) | TV kanal listesi | Kumanda (telefon) |
|---|---|---|
| ![](docs/panel-home.jpg) | ![](docs/tv-guide.jpg) | ![](docs/phone-remote.jpg) |

| TV'de radyo | "Yayın yok" ekranı | Kanal ızgarası |
|---|---|---|
| ![](docs/tv-radio.jpg) | ![](docs/tv-no-signal.jpg) | ![](docs/panel-channels.jpg) |

![Müzik: arama, çalma listeleri, şu an çalan ve sıradakiler](docs/panel-music.jpg)

## Nasıl bir araya geliyor

```mermaid
flowchart LR
  PC["Bilgisayar<br/>telefon/guncelle.py"] -- "imzalı güncelleme (HMAC)" --> S
  subgraph Phone["Android telefon, Termux"]
    S["server.py :8080"]
    S --- A["akis.py<br/>hızlı kanal yolu"]
    S --- PR["profiller.py<br/>profiller ve PIN"]
    S --- M["medya.py<br/>linkler, radyo, müzik"]
    S --- SY["sistem.py<br/>güncelleme ve yedek"]
  end
  TV["TV tarayıcısı, Opera 40<br/>tv.html (ES5)"] <-- "komutlar, HLS, ses" --> S
  C["Telefon ya da bilgisayar tarayıcısı<br/>control.html"] <-- "kumanda API'si" --> S
```

- `uygulama/`: uygulamanın kendisi (Python 3 standart kütüphanesi ve [yt-dlp](https://github.com/yt-dlp/yt-dlp)).
  - `server.py`: HTTP API, komut kuyruğu, HLS yeniden yazımı.
  - `akis.py`: hızlı kanal geçişi (bağlantı yarıştırma, parça önden indirme, canlı pencereyi kırpma).
  - `profiller.py`: profiller, PIN'ler (PBKDF2), yaş kuralları, çocuk kilidi.
  - `medya.py`: link çözücü, radyo ve ek kanallar, müzik arama.
  - `muzikler.py`: kayıtlı şarkılar, son çalınanlar ve çalma listeleri (profil başına).
  - `sistem.py`: geri dönüşlü imzalı güncelleme, yedekler, veri sayacı, kanal sağlığı.
  - `kitaplik.py`: film kitaplığı.
  - `static/`: `tv.html` (eski TV tarayıcıları için ES5), `control.html` (kumanda), `channels.js`, `radios.js`.
- `telefon/`: telefonu kurmak ve bilgisayardan güncellemek.
  - `kur.sh`: tek seferlik Termux kurulumu.
  - `dagit.py`: kurulumu dağıtır.
  - `guncelle.py`: imzalı güncellemeyi gönderir.
  - `paket.py`: paketi hazırlar.

## Kurulum

**Gerekenler:** [Termux](https://f-droid.org/packages/com.termux/), [Termux:Boot](https://f-droid.org/packages/com.termux.boot/) ve pil göstergesi için isteğe bağlı [Termux:API](https://f-droid.org/packages/com.termux.api/) kurulu bir Android telefon. Üçünü de F-Droid'den kur; Play Store sürümleri eski. Ayrıca tek seferlik kurulum ve sonraki güncellemeler için Python 3.10+ olan bir bilgisayar ve herhangi bir tarayıcısı olan bir TV.

1. Bilgisayarda: `python telefon/dagit.py`. `192.168.1.20:8090` gibi bir adres yazar.
2. Telefonda o adresi aç ve adımları izle. Termux'ta tek bir komut çalışır:
   `curl -s 192.168.1.20:8090/kur | bash`
3. Telefon TV adresini gösterir (örneğin `192.168.1.14:8080`). Bunu TV tarayıcısında aç ve yer imlerine ekle.
4. Aynı adresi herhangi bir telefonda ya da bilgisayarda açınca kumanda gelir.
5. Sonraki güncellemeler: bilgisayarda `python telefon/guncelle.py`. Termux'a girmek gerekmez.

İpucu: telefonun IP adresini modemde sabitle (DHCP rezervasyonu), telefonu şarjda tut ve Termux için pil optimizasyonunu kapat.

Telefon yok mu? `uygulama/baslat.ps1` aynı sunucuyu bir Windows bilgisayarda çalıştırır.

## Güvenlik

Retrocast güvendiğin bir ev ağı için tasarlandı.

- Sunucu **yalnızca özel, yerel ağ adreslerine** cevap verir; internetten gelen istekler reddedilir.
- Bir şeyi değiştiren her istek özel bir başlık ister; böylece tarayıcında açık rastgele bir site TV'ye komut veremez.
- Link çözücü yerel ağ adreslerini reddeder, yani modemine ulaşmak için kullanılamaz.
- PIN'ler tuzlanmış PBKDF2 özetleri olarak saklanır ve deneme sayısı sınırlıdır.
- Güncellemeler yalnızca bilgisayarında (`telefon/anahtar.txt`, git dışında) ve telefonunda bulunan gizli bir anahtarla HMAC imzalı olmalıdır. Tek seferlik kurulum anahtarı yalnızca onu ilk indiren cihaza verir, sonra kapanır. Paketler hiçbir şeyin yerine geçmeden önce yol hilelerine karşı denetlenir ve derlenir; açılmayan sürüm geri alınır.
- TV tarayıcısından tanınır. İçerik oynatabilir ama ayarları değiştiremez; yedek indirme (oturum anahtarlarını asla içermez) yetişkin profili ister.
- İstekler ana makine adı olarak IP adresi ya da `localhost` kullanmalıdır; bu, DNS rebinding sayfalarını engeller.
- Yönlendirmeler her adımda denetlenir; herkese açık bir link telefonu ev ağına yönlendiremez.
- Kullanıcı hesabı ve TLS yok: profillere PIN konmadıkça **Wi-Fi'ndaki** herkes kumandayı kullanabilir. 8080 portunu internete açma.

## İçerik ve hukuki not

Retrocast hiçbir videoyu barındırmaz ya da yeniden dağıtmaz. Hazır gelen kanal ve radyo listeleri yalnızca yayıncıların kendi sunucularında ya da resmî dağıtım ağlarında ücretsiz yayımladığı yayınlara işaret eder. Film kitaplığı, hak sahiplerinin kendi YouTube kanallarına yüklediği filmlerin linklerinden oluşur. Yayın adresleri zamanla değişir; gece kontrolü ölenleri işaretler. Spotify desteklenemez: şarkıları DRM korumalıdır ve yalnızca Spotify'ın kendi uygulamalarında çalar.

## Denendiği cihazlar

- Vestel 43F9401 (2020): Opera 40, Vewd OMI 4.9, 1280×720
- Termux ile Samsung Galaxy A10s
- Turkcell 5G ev interneti modemi

## Film hakkında

En üstteki film tamamen kodla çizildi ve bestelendi: titreyen çizgiler için Python, Pillow ve NumPy; müzik için birkaç satırlık ses sentezi; birleştirmek için ffmpeg. Hazır görüntü yok, hazır ses yok.

## Lisans

MIT, bkz. [LICENSE](LICENSE).

<p align="center"><img src="docs/gif-ending-tr.gif" width="420" alt="TV gülümsüyor; son"></p>
