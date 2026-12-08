# HİSSE · momentum + haber botu

ABD borsasında 50 hisseyi dakika dakika izler. Hızla yükselen ve hacmi patlayan hisseyi alır (olumlu haber varsa ek puan, olumsuz haber varsa almaz), kâr al / zarar kes / ivme bitti kurallarıyla satar. **Geriye Dönük Test** sekmesi aynı kuralları son 5 günün gerçek verisinde dener.
**Alım satım tamamen sahte parayla**, bilgisayarındaki cüzdanda yapılır. Hiçbir aracı kuruma bağlanmaz.

## Çalıştırma
1. Python kurulu değilse [python.org](https://www.python.org/downloads/)'dan kur ("Add python.exe to PATH" kutusunu işaretle).
2. `baslat.bat` dosyasına çift tıkla. Ekran tarayıcıda kendiliğinden açılır.
3. **Başlat**'a bas.

Hesap, API anahtarı, ek kütüphane gerekmez.

- Fiyat, hacim ve haberler: Yahoo Finance
- ABD borsası Türkiye saatiyle yaklaşık 17:30–00:00 arası açık. Kapalıyken bot sadece haber toplar.

## Dosyalar
- `bot.py` motor ve yerel sunucu
- `index.html` arayüz
- `wallet.json` sahte cüzdan ve işlem geçmişi (otomatik oluşur)
- `config.json` ayarların (otomatik oluşur)
