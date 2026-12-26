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

## 26.12.2026 — Search Console Derin Denetim ve Düzeltmeler

18 Search Console CSV dışa aktarımı ve canlı site taraması sonucunda şu kök nedenler tespit edilip kapatıldı:

1. **Canlı 404'ler (36 etkilenen / 24 canlı 404):**
   - `compare_pairs.py`: Anthropic 16 modele ulaşınca `chats[:12]` yalnızca Anthropic seçip tüm otomatik çapraz-sağlayıcı çiftleri atlıyordu. Sağlayıcı bazında dengeli (round-robin) seçim getirildi ve taranan 5 EN GPT-6 vs Claude çifti `PREFERRED_PAIRS` listesine eklendi.
   - `_redirects`: Emekli `/modeller/`, `/modeller/openrouter/deepseek/deepseek-flash-latest/` ve 18 eski Claude karşılaştırma URL'si `301` ile ilgili aktif sayfalara yönlendirildi.
2. **Yönlendirmeli sayfa doğrulama hataları (14 başarısız / 109 eğik çizgisiz URL):**
   - `base.html`: Eğik çizgisiz `action="{{ path }}"` üreten gereksiz `<form class="pref-form">` kaldırılıp `<div class="pref-form" role="group">` yapıldı; `brand` linki `href="/"` yerine `href="{{ ep }}/hesaplayici/"` ve arama butonu `href="{{ ep }}/fiyatlar/#filtreler"` oldu.
   - `gpu.html`: filtre formu `action="/gpu-maliyetleri/"` olarak düzeltildi.
   - `export_static.py`: `_finalize_pages()` artık `#anchor` içeren iç bağlantılarda da eğik çizgiyi normalize ediyor.
3. **`hreflang`, H1, EN iç linkleme ve Türkçe karakterler:**
   - `render.py`: `_hreflang_pairs()` artık `currency` bilgisini de alıyor (`/try/` ve `/en/try/` self-referencing).
   - `export_static.py`: `/gpu/<slug>/` sayfalarındaki hatalı `/gpu-maliyetleri/` `hreflang` etiketleri kaldırıldı; `/karsilastir/<slug>/` ve `/en/karsilastir/<slug>/` sayfalarına karşılıklı `hreflang` ve özgün `<h1>` (`vs`) eklendi; Türkçe karakterler düzeltildi.
   - `base.html` ve `provider.html`: EN sayfalarda menü/footer/CTA bağlantıları `/en/` önekiyle bağlanıyor; `WebSite` JSON-LD `inLanguage` dile duyarlı (`en-US` / `tr-TR`).
4. **Gerçek `<lastmod>` tarihleri:**
   - `routes.py` `sitemap()`: model slug'ı, GPU ailesi, rehber ve sabit sayfalar için ayrı gerçek `lastmod` tarihleri kullanılıyor.

