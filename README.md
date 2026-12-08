# HİSSE · momentum + haber botu

ABD borsasında izleme listesini dakika dakika tarayan, **sahte parayla** al-sat yapan bot. İki strateji, 11 trader skill'i ve geriye dönük test içerir.

## Stratejiler
- **Momentum:** son 5 dakikada hızla yükselen, hacmi patlayan, VWAP üstündeki hisse. Kâr al, zarar kes, ivme bitti (takip eden stop), süre doldu.
- **Açılış kırılımı (ORB):** ilk 15 dakikanın tepesinin üstünde kapanan ilk 5 dk mum. Stop aralığın ortasında, hedef 2R, kapanış öncesi her şey kapanır.

## Skill'ler (Day Trader Skill yöntemleri)
| Skill | Botta |
| --- | --- |
| Scanner | Tarayıcı sekmesi: 20 gün zirve kırılımı, boğa bayrağı, 20 gün ortalama, RSI aşırı satım |
| Entry | ORB girişi |
| Exit | Stop aralık ortası, hedef 2R, dar stop reddi |
| Time Machine | Her girişten önce son 60 günle 2.000 simülasyon, oran kötüyse almaz |
| Risk | Günlük zarar limiti, işlem sayısı, giriş saatleri, kapanış öncesi kapatma, yasaklı hisse |
| Budget | İşlem başı en fazla kayba göre adet, emir sınırı, nakit tamponu |
| News | Haber etiketleri + SEC 8-K bildirimleri |
| Alerts | Alım, satım, limit ve açılış zilinde ses + bildirim |
| Analyst | Bilanço sekmesi: SEC'ten çeyreklik gelir, marj, net kâr, EPS |
| Pelosi | Kongre sekmesi: Meclis üyelerinin hisse işlem bildirimleri |
| Broker | Sahte cüzdan (gerçek kuruma bağlanmaz) |

Yöntemler [Day Trader Skill](https://github.com/Jakeschincariol/day-trader-skill) (MIT, Jake Schincariol) paketinden alınıp bu bota uyarlandı. Lisans: `LICENSE-day-trader-skill.txt`.

## Çalıştırma
1. Python kurulu değilse [python.org](https://www.python.org/downloads/)'dan kur ("Add python.exe to PATH" kutusunu işaretle).
2. `baslat.bat`'a çift tıkla. Ekran Edge'de açılır.
3. SEC verisi (8-K, bilanço) için Ayarlar'a "Ad Soyad e-posta" yaz.
4. **Başlat**'a bas.

Hesap, API anahtarı, ek kütüphane gerekmez. Veri: Yahoo Finance, SEC EDGAR, ABD Meclisi.

## Dosyalar
- `bot.py` motor ve yerel sunucu · `araclar.py` skill motorları · `index.html` arayüz
- `wallet.json` sahte cüzdan · `config.json` ayarlar (otomatik oluşur)
