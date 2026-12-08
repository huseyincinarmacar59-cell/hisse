# HİSSE · 7 ajanlı borsa sistemi

ABD borsasını sürekli izleyen, **sahte parayla** al-sat yapan 7 ajanlı sistem.

| # | Ajan | Görevi |
|---|---|---|
| 1 | Gözcü | 50 hisseyi 1 dakikalık mumlarla sürekli izler |
| 2 | Kâhin | Her hisse için 5.000 senaryo simüle eder (hissenin kendi geçmiş hareketlerinden, o anki duruma göre) |
| 3 | Sıralayıcı | Senaryoları ve fırsatları en olasıdan en olasısıza dizer |
| 4 | Tüccar | Sahte cüzdanda alır-satar: stop, hedef, süre, gün sonu, kaldıraç (1x–5x) |
| 5 | Eleştirmen | Her karara "lehine / aleyhine" yazar |
| 6 | Denetçi | Kapanan her işlemi sorgular, Kâhin'in tutma oranını ölçer ve tahminlerini düzeltir |
| 7 | Haberci | Haberleri takip eder, olumsuz haberde alımı engeller |

## Çalıştırma
1. Python kurulu değilse [python.org](https://www.python.org/downloads/)'dan kur ("Add python.exe to PATH" kutusunu işaretle).
2. `baslat.bat`'a çift tıkla. Ekran Edge'de açılır.
3. **Başlat**'a bas. ABD borsası Türkiye saatiyle 17:30–00:00 arası açık (kışın).

Ek kütüphane, hesap ya da API anahtarı gerekmez. Hiçbir aracı kuruma bağlanmaz.

## Dosyalar
- `bot.py` ajanlar, sahte cüzdan, yerel sunucu · `ajanlar.py` ajan beyinleri · `index.html` ekran
- `wallet.json` cüzdan, işlemler, karar akışı · `config.json` ayarlar (otomatik oluşur)
