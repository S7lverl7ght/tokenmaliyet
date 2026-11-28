# Search Console Doğrulama Hataları — Çözüm (28.11.2026)

Kullanıcı dört hata raporu gönderdi. **Toplam 891 sayfa** etkileniyordu.

| Rapor | Etkilenen |
|---|---|
| Yönlendirmeli sayfa | 265 |
| Doğru standart etikete sahip alternatif sayfa | 263 |
| "noindex" etiketi tarafından hariç tutuldu | 100 |
| Bulunamadı (404) | 7 |

## Kök neden 1: `www` yönlendirmiyordu (→ 265 + 263)

`www.tokenmaliyet.com` Pages projesine **ayrı bir custom domain** olarak eklenmişti ve
yönlendirme tanımlı değildi. Sonuç: aynı içerik iki host'ta **200** dönüyordu.

```
https://tokenmaliyet.com/fiyatlar/       -> 200
https://www.tokenmaliyet.com/fiyatlar/   -> 200   ← yönlendirme yok
```

`_redirects` host bazlı kural **desteklemez**. Çözüm: `functions/_middleware.js`.

```
https://www.tokenmaliyet.com/fiyatlar/   -> 301 -> https://tokenmaliyet.com/fiyatlar/
```

Yol ve sorgu dizesi korunuyor.

## Kök neden 2: parametreli URL'ler indeksleniyordu (→ 265 + 263)

Şu desenler tek tek taranıyordu; her biri aynı sayfanın sonsuz varyantı:

```
/hesaplayici?from=openai|gpt-6-1-terra
/karsilastir?models=openrouter|tencent/hy-mt2-1.8b
/en/try/fiyatlar?sort=popular&page=5
```

Çözüm: `robots.txt` ile kapatıldı. Ayrıca hesaplayıcıdaki `noindex` kuralı kaldırıldı
(canonical zaten tek sayfaya indirgiyor; `noindex` gereksiz ve zararlıydı).

## Kök neden 3: fiyatlı model sayfaları noindex'ti (→ 100)

`is_indexable()` yalnızca "bilinen sağlayıcı + bilinen aile" için `True` dönüyordu.
Oysa o sayfalar artık **boş değil** — her birinde 330–520 kelime var:

- 3 farklı aylık hacim için maliyet tablosu (USD + TRY)
- Sağlayıcı içindeki fiyat sıralaması (kaç model daha ucuz/pahalı, medyan)
- Önbellek tasarruf yüzdesi
- Kaynak URL, gözlem tarihi, TRY kuru

Yeni kural: **fiyatı olan model indekslenir** (alias hariç).

**Sonuç: 100 noindex → 8.**

## Kök neden 4: sitemap'te 404 (→ 7)

Sitemap'e test/sentetik sağlayıcıların modelleri giriyordu. Artık yalnızca aktif
sağlayıcılar listelenir.

## Ek düzeltme: slug bazında birleştirme

Aynı modelin iki varyantı olabiliyor:

```
kimi-k3          (batch değil, fiyatsız)
kimi-k3 (batch)  (fiyatlı)
```

`primary` alfabetik ilk varyant olduğu için fiyatsız olan seçilebiliyordu → sayfa
`noindex`, ama sitemap'te görünüyordu. Artık karar **slug bazında**: herhangi bir
varyantta fiyat varsa indekslenir.

## Ölçüm — önce / sonra

| | Önce | Sonra |
|---|---|---|
| Sitemap URL | 133 | **521** |
| İndekslenebilir model sayfası | ~40 | **387** |
| noindex model sayfası | ~100 | **6** |
| Sitemap ↔ noindex çakışması | 2 | **0** |
| `www` yönlendirmesi | yok | **301** |

## Canlı doğrulama

```
www -> apex 301                          4/4 PASS (yol+query korunuyor)
model sayfaları indekslenebilir           3/3 PASS
robots parametreli URL'leri kapatıyor    4/4 PASS
sitemap 521 URL                           PASS
sitemap <-> noindex çakışması             0
```

**Testler: 348 geçiyor, 6 atlandı** (11 yeni regresyon testi).

## Search Console'da yapılacaklar

1. **DÜZELTMEYİ DOĞRULA** düğmesine basın (4 rapor için ayrı ayrı).
2. `sitemap.xml` yeniden gönderin.
3. 2–4 hafta bekleyin; Google önce www kopyalarını, sonra noindex kayıtlarını düşürür.

## Not: `/uyari` bilinçli olarak noindex

Form sayfası; indekslenecek içerik yok ve sitemap'te de yer almıyor. Bu doğru davranış.
