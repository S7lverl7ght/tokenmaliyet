# TokenMaliyet — Search Console, Cloudflare ve Ziyaretçi Artırma Kampanyası (09.12.2026)

## 1. Cloudflare Dashboard Kontrol Listesi (2 Dakika)
Search Console'da `http://` ve `www.` sürümlerinin hâlâ tıklama/yönlendirme üretmesini tamamen sonlandırmak için:
1. **Cloudflare Dashboard → `tokenmaliyet.com` → SSL/TLS → Edge Certificates:**
   - **Always Use HTTPS**: `ON` (Açık)
   - **Automatic HTTPS Rewrites**: `ON`
2. **Rules → Redirect Rules:**
   - Yeni Kural: `www.tokenmaliyet.com` → `https://tokenmaliyet.com` (`301 Permanent Redirect`, *Preserve path & query string*).
   *(Pages `_middleware.js` yedeği zaten aktif; edge kuralı Googlebot'un Worker'a düşmeden 301 görmesini hızlandırır).*

## 2. Google Search Console Yapılacaklar (Deploy Sonrası)
1. **Site Haritaları:** `https://tokenmaliyet.com/sitemap.xml` → **Yeniden Gönder**.
2. **Dizin Doğrulama Kuralı:**
   - `Bulunamadı (404)` ve `Ayrıştırılamayan yapılandırılmış veri / Veri kümeleri` ve `Robots.txt tarafından engellendi` için **Düzeltmeyi Doğrula**'ya basın.
   - `Yönlendirmeli sayfa` içindeki `http://`, `www.`, `/` adresleri *isteyerek yönlendirilen* adresler olduğu için doğrulamaya basmayın (zamanla kendiliğinden düşer).
3. **URL Denetimi → Dizine Eklenmesini İste:**
   - `https://tokenmaliyet.com/saglayici/openai/`
   - `https://tokenmaliyet.com/saglayici/anthropic/`
   - `https://tokenmaliyet.com/saglayici/gemini/`
   - `https://tokenmaliyet.com/saglayici/deepseek/`
   - `https://tokenmaliyet.com/token-sayaci/`
   - `https://tokenmaliyet.com/hesaplayici/ses-maliyeti/`

---

## 3. Sıfır Maliyetli İlk 1.000+ Ziyaretçi ve Backlink Kampanyası (Hazır Metinler)

### A) X / Twitter (Türkçe Geliştirici Flood)
> OpenAI, Anthropic, Gemini ve DeepSeek API fiyatlarını tek yerden takip ederken şunu ölçtük:
> **Türkçe metinler aynı içerik için İngilizceye göre ortalama 2,29× daha fazla token harcıyor.**
> Yani yurtdışında $100 gelen API faturası, Türkiye'deki bir SaaS/bot için $229 tutuyor.
>
> 450+ modelin güncel USD & TL maliyetini hesaplayan ücretsiz araç:
> https://tokenmaliyet.com/hesaplayici/
>
> + Prompt caching tasarruf simülatörü
> + Ücretsiz JSON API (`/api-dokumantasyon/`)
> + ElevenLabs / Runway ses ve görsel maliyet hesaplayıcı
>
> *(Yanına `/hesaplayici/` ekran görüntüsü ekleyin)*

### B) LinkedIn (B2B Şirket Kurucuları / CTO'lar için)
> **AI API Faturaları Neden Beklenenin 2–3 Katı Geliyor?**
>
> Son dönemde Türkiye'deki SaaS ve yapay zeka ekiplerinin en sık karşılaştığı sorun sürpriz OpenAI/Anthropic faturaları:
> 1. Türkçe eklemeli dil yapısı nedeniyle token sayısı İngilizceye kıyasla **2,29×** artıyor.
> 2. Tekrarlayan system prompt'lar **Prompt Caching** açılmadığı için her istekte tam fiyattan yazılıyor (%50–90 kayıp).
> 3. Basit sınıflandırma işleri pahalı amiral gemisi modellere gönderiliyor.
>
> Tüm modellerin güncel USD ve TCMB kuruyla TL maliyetlerini kıyaslayabileceğiniz açık ve ücretsiz hesaplayıcıyı yayına aldık: https://tokenmaliyet.com/hesaplayici/

### C) Hacker News (`Show HN`) & Reddit (`r/LocalLLaMA`, `r/OpenAI`) — İngilizce
- **Başlık:** `Show HN: TokenMaliyet – Verified LLM API & GPU prices with prompt caching and source URLs`
- **Metin:**
  `Hi HN, I built a zero-telemetry, statically exported AI API & GPU pricing tracker (https://tokenmaliyet.com/en/hesaplayici/). Every price entry scrapes official provider docs/APIs, preserves change history in Postgres, links back to the source URL, and offers a no-key JSON API (/api-dokumantasyon/). Also includes a Turkish vs English tokenizer multiplier benchmark (2.29x average token overhead). Would love feedback on missing models or workflow edge cases!`

### D) Ücretsiz Dizin Kayıtları (Yüksek DR Backlink İçin)
1. **AlternativeTo** (AI Pricing / OpenRouter / LLM Cost Calculator alternatifi olarak ekle)
2. **There's An AI For That (TAAFT)** & **Futurepedia**
3. **GitHub Awesome Lists** (`awesome-llm-tools`, `awesome-ai-tools` depolarına ücretsiz JSON API kaynağı olarak PR)
4. **Dev.to / Medium** teknik yazı: `"Why Non-English Prompts Cost 2.3x More on LLM APIs (Benchmarked Across 450+ Models)"`
