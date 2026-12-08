# HİSSE · otonom haber botu

Gerçek ABD borsası haberlerini tarar, olumlu habere göre alım yapar, kâr al / zarar kes kurallarıyla satar.
**Alım satım tamamen sahte parayla**, bilgisayarındaki cüzdanda yapılır. Hiçbir aracı kuruma bağlanmaz.

## Çalıştırma
1. Python kurulu değilse [python.org](https://www.python.org/downloads/)'dan kur ("Add python.exe to PATH" kutusunu işaretle).
2. `baslat.bat` dosyasına çift tıkla. Ekran tarayıcıda kendiliğinden açılır.
3. **Başlat**'a bas.

Hesap, API anahtarı, ek kütüphane gerekmez.

- Haber ve fiyatlar: Yahoo Finance
- ABD borsası Türkiye saatiyle yaklaşık 17:30–00:00 arası açık. Kapalıyken bot sadece haber toplar.
- `index.html`'i doğrudan açarsan **demo modu** çalışır (uydurma veri).

## Dosyalar
- `bot.py` motor ve yerel sunucu
- `index.html` arayüz
- `wallet.json` sahte cüzdan ve işlem geçmişi (otomatik oluşur)
- `config.json` ayarların (otomatik oluşur)
