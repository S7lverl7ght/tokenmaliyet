"""SSR rotalari: herkese acik sayfalar + sitemap/robots."""
from __future__ import annotations

import datetime as dt
import math
import os
import re
from decimal import Decimal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from sqlalchemy import func as sqlfunc
from sqlalchemy import select as sselect
from sqlalchemy.orm import Session

from ..db import get_session
from . import default_models as web_defaults
from . import queries
from ..collectors import COLLECTORS
from .affiliate import with_affiliate
from .render import (PROVIDER_LABELS, SITE_NAME, SITE_URL, TEMPLATES, base_context,
                     canonical_url, configure, price_value, turkce_multiplier)

router = APIRouter()
configure()

CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "omerktn55@gmail.com")

DIM_ORDER = ["input", "output", "cache_read", "cache_write", "image_input", "image_output",
             "audio_input", "audio_output", "request", "second", "gpu_hour"]

SORT_KEYS = {
    "popular": ("popular", False),      # varsayilan: taninmis saglayicilar once
    "input_asc": ("input", False),
    "input_desc": ("input", True),
    "output_asc": ("output", False),
    "output_desc": ("output", True),
    "name_asc": ("name", False),
    "recent": ("recent", True),
}

# Inceleme raporu (11.11.2026): varsayilan gorunumde taninmayan pazaryeri modelleri
# yerine bilinen saglayicilar gorunmeli. Sira: dogrudan saglayicilar -> alfabetik -> fiyat.
POPULAR_PROVIDERS = ["openai", "anthropic", "gemini", "deepseek"]


def _popular_key(r: queries.PriceRow):
    direct = 0 if r.channel == "direct" else 1
    known = 0 if r.provider_slug in POPULAR_PROVIDERS else 1
    price = r.dim("input")
    price_value_ = price.get("usd_per_1m") if price else None
    return (direct, known, price_value_ if price_value_ is not None else float("inf"))


def _filter_sort(rows: list[queries.PriceRow], q: str, provider: str, channel: str, sort: str):
    out = rows
    if provider:
        out = [r for r in out if r.provider_slug == provider]
    if channel:
        out = [r for r in out if r.channel == channel]
    if q:
        needle = q.strip().lower()
        out = [r for r in out if needle in r.name.lower() or needle in r.provider_name.lower()]

    key, reverse = SORT_KEYS.get(sort, SORT_KEYS["popular"])
    if key == "popular":
        out = sorted(out, key=_popular_key)
        return out
    if key == "name":
        out = sorted(out, key=lambda r: r.name.lower(), reverse=reverse)
    elif key == "recent":
        out = sorted(out, key=lambda r: r.observed_at, reverse=True)
    else:
        def price_val(r: queries.PriceRow):
            d = r.dim(key)
            if d is None or d.get("usd_per_1m") is None:
                return float("inf")
            return d["usd_per_1m"]
        out = sorted(out, key=price_val, reverse=reverse)
    return out


def _page_links(page: int, page_count: int) -> list:
    if page_count <= 7:
        return list(range(1, page_count + 1))
    if page <= 4:
        return [1, 2, 3, 4, 5, "…", page_count]
    if page >= page_count - 3:
        return [1, "…"] + list(range(page_count - 4, page_count + 1))
    return [1, "…", page - 1, page, page + 1, "…", page_count]


def _calc_try(amount: float, fx: float | None) -> float | None:
    return amount * fx if fx else None


@router.get("/", include_in_schema=False)
def home():
    """Ana sayfa = maliyet hesaplayici.

    Sitenin amaci token maliyeti hesaplamak; kullaniciyi once aradigi isi
    yaptirmak gerekiyor. Fiyat listesi menuden erisilebilir.
    """
    return RedirectResponse("/hesaplayici", status_code=302)


@router.get("/fiyatlar", response_class=HTMLResponse, include_in_schema=False)
def prices_page(
    request: Request,
    q: str = "",
    provider: str = "",
    channel: str = "",
    kind: str = "chat",
    sort: str = "popular",
    page: int = 1,
    db: Session = Depends(get_session),
):
    page_size = 50
    rows = queries.price_rows(db)
    # Inceleme raporu madde 4: alias ('~...-latest') kayitlari varsayilan listede gorunmez.
    visible_rows = [r for r in rows if not r.is_alias]
    # Rapor 3. tur: ilk ekranda embedding/gorsel/ses modelleri gorunmesin.
    if kind and kind != "all":
        visible_rows = [r for r in visible_rows if queries.model_kind(r.name) == kind]
    filtered = _filter_sort(visible_rows, q, provider, channel, sort)
    page_count = max(1, math.ceil(len(filtered) / page_size))
    requested_page = page
    page = max(1, min(page, page_count))
    start = (page - 1) * page_size
    visible = filtered[start:start + page_size]

    active = []
    if q:
        active.append(f"Arama: {q}")
    if provider:
        active.append(f"Sağlayıcı: {PROVIDER_LABELS.get(provider, provider)}")
    if channel:
        active.append("Kanal: " + ("Doğrudan API" if channel == "direct" else "Pazaryeri"))

    base_q = {"q": q, "provider": provider, "channel": channel, "sort": sort}
    ctx = base_context(
        db, request,
        nav="fiyatlar",
        rows=visible,
        total=len(visible_rows),
        alias_count=len(rows) - len(visible_rows),
        total_filtered=len(filtered),
        provider_count=len({r.provider_slug for r in rows}),
        direct_provider_count=len({r.provider_slug for r in rows if r.channel == "direct"}),
        marketplace_provider_count=len({r.provider_slug for r in rows if r.channel != "direct"}),
        approved_count=sum(1 for r in rows for _ in r.dims),
        provider_options=queries.providers(db),
        f={"q": q, "provider": provider, "channel": channel, "sort": sort, "kind": kind},
        page=page,
        page_size=page_size,
        page_count=page_count,
        page_links=_page_links(page, page_count),
        base_q=base_q,
        active_filters=active,
    )
    ctx["canonical"] = canonical_url("/fiyatlar")
    # Filtre kombinasyonlari indekslenmesin (kilavuz: ince/tekrarlanan URL kirliligi).
    # Kilavuz: filtre/sayfa parametreleri indekslenmesin. Istenen sayfa (kisitlanmadan once)
    # esas alinir; aksi halde olmayan sayfa istegi indekslenebilir gorunur.
    ctx["noindex"] = bool(q or provider or channel or sort != "popular" or kind != "chat"
                          or requested_page > 1)
    return TEMPLATES.TemplateResponse(request, "prices.html", ctx)




@router.get("/saglayici/{provider_slug}", response_class=HTMLResponse, include_in_schema=False)
@router.get("/en/saglayici/{provider_slug}", response_class=HTMLResponse, include_in_schema=False)
def provider_page(provider_slug: str, request: Request, db: Session = Depends(get_session)):
    """Saglayici hub sayfasi: tum modeller, ozet istatistik ve ic baglantilar."""
    provs = queries.providers(db)
    prov = next((p for p in provs if p.slug == provider_slug), None)
    if prov is None:
        return TEMPLATES.TemplateResponse(
            request, "404.html",
            base_context(db, request, nav="fiyatlar", noindex=True,
                         message="Bu sağlayıcı bulunamadı."),
            status_code=404,
        )
    all_rows = [
        r for r in queries.price_rows(db, provider_slug=provider_slug)
        if r.has_tokens and not r.is_alias
    ]
    all_rows.sort(key=_popular_key)
    inputs = [price_value(r.dim("input"))[0] for r in all_rows]
    inputs = [v for v in inputs if v is not None]
    min_input = min(inputs) if inputs else None
    median_input = sorted(inputs)[len(inputs) // 2] if inputs else None
    cache_count = sum(1 for r in all_rows if r.dim("cache_read") is not None)
    is_marketplace = any(r.channel == "marketplace" for r in all_rows)
    other_providers = [p for p in provs if p.slug != provider_slug]

    ctx = base_context(
        db, request, nav="fiyatlar",
        provider=prov,
        pricing_url=with_affiliate(prov.pricing_url, prov.slug),
        models=all_rows,
        min_input=min_input,
        median_input=median_input,
        cache_count=cache_count,
        is_marketplace=is_marketplace,
        other_providers=other_providers,
    )
    ctx["canonical"] = canonical_url(request.url.path)
    ctx["noindex"] = len(all_rows) == 0
    return TEMPLATES.TemplateResponse(request, "provider.html", ctx)


@router.get("/modeller/{provider_slug}/{slug:path}", response_class=HTMLResponse, include_in_schema=False)
def model_page(provider_slug: str, slug: str, request: Request, db: Session = Depends(get_session)):
    variants = queries.variants_for(db, provider_slug, slug)
    if not variants:
        return TEMPLATES.TemplateResponse(
            request, "404.html",
            base_context(db, request, nav="fiyatlar", noindex=True,
                         message="Bu model bulunamadı veya yayından kaldırılmış olabilir."),
            status_code=404,
        )
    variants.sort(key=lambda r: (r.variant or ""))
    primary = variants[0]
    dims = sorted(primary.dims.items(), key=lambda kv: DIM_ORDER.index(kv[0]) if kv[0] in DIM_ORDER else 99)
    history_rows = queries.history(db, primary.model_id)[:12]

    # Benzer modeller: ayni saglayicida, girdi fiyati en yakin 5 model
    base_val = price_value(primary.dim("input"))[0]
    # Alias kayitlarin kendi sayfasi yok (mark_aliases) -> listeye girmemeli, yoksa 404.
    pool = [r for r in queries.price_rows(db, provider_slug=provider_slug)
            if r.slug != slug and r.has_tokens and not r.is_alias]
    if base_val is not None:
        def _dist(r):
            v = price_value(r.dim("input"))[0]
            return abs(v - base_val) if v is not None else float("inf")
        pool.sort(key=_dist)
    similar = pool[:5]

    # --- OZGUN ICERIK (thin content korumasi) ---
    # Her model sayfasina YALNIZCA O MODELE ait, veriden hesaplanan bilgiler konur:
    # aylik maliyet ornekleri, saglayici icindeki fiyat konumu, onbellek tasarrufu.
    # Sablon metin degil; sayilar veritabanindan gelir (uydurma yok).
    _in = price_value(primary.dim("input"))[0]
    _out = price_value(primary.dim("output"))[0]
    _cache = price_value(primary.dim("cache_read"))[0]

    monthly = []
    if _in is not None and _out is not None:
        for tin, tout in ((1_000_000, 250_000), (10_000_000, 2_500_000), (100_000_000, 25_000_000)):
            cost = (tin / 1_000_000) * _in + (tout / 1_000_000) * _out
            monthly.append({"in": tin, "out": tout, "usd": cost,
                            "try": cost * float(fx.rate) if (fx := queries.get_fx(db)) else None})

    # Saglayici ici fiyat konumu: ayni saglayicida kac model daha pahali/ucuz?
    _peers = [r for r in queries.price_rows(db, provider_slug=primary.provider_slug)
              if r.has_tokens and not r.is_alias]
    _pin = [price_value(r.dim("input"))[0] for r in _peers]
    _pin = [p for p in _pin if p is not None]
    position = None
    if _in is not None and len(_pin) > 1:
        cheaper = sum(1 for p in _pin if p < _in)
        position = {"total": len(_pin), "cheaper": cheaper,
                    "pricier": len(_pin) - cheaper - 1,
                    "rank": cheaper + 1,
                    "median": sorted(_pin)[len(_pin) // 2]}

    # Onbellek tasarrufu: cache_read fiyati varsa yuzde kazanc
    cache_saving = None
    if _in and _cache is not None and _cache < _in:
        cache_saving = round((1 - _cache / _in) * 100)

    labels = queries.DIMENSIONS
    ctx = base_context(
        db, request, nav="fiyatlar",
        primary=primary,
        monthly=monthly,
        position=position,
        cache_saving=cache_saving,
        variants=variants,
        provider_label=PROVIDER_LABELS.get(primary.provider_slug, primary.provider_name),
        dimension_labels=labels,
        dims=dims,
        history_rows=history_rows,
        similar=similar,
    )
    ctx["canonical"] = canonical_url(f"/modeller/{primary.provider_slug}/{primary.slug}")
    from .render import age_days
    _age = age_days(primary.observed_at)
    ctx["is_archived"] = bool(_age is not None and _age > 7)
    # INDEKSLEME KARARI (28.11.2026'da degisti).
    #
    # ONCE: yalnizca "bilinen saglayici + bilinen aile" (is_indexable) indekslenirdi.
    # 498 modelin ~100'u noindex kaliyordu. Search Console: "noindex etiketi
    # tarafindan haric tutuldu - 100 sayfa".
    #
    # SORUN: o sayfalar artik BOS DEGIL. Her birinde ~520 kelime var:
    #   - 3 farkli aylik hacim icin maliyet tablosu (USD + TRY)
    #   - saglayici icindeki fiyat siralamasi (kac model daha ucuz/pahali, medyan)
    #   - onbellek tasarruf yuzdesi
    #   - kaynak URL, gozlem tarihi, TRY kuru
    # Bunlari noindex tutmak, elimizdeki gercek icerigi Google'dan saklamak olur.
    #
    # YENI KURAL: token fiyati VARSA indekslenir. Yalnizca fiyati olmayan
    # (hesaplanamayan) sayfalar noindex kalir - onlar gercekten bos.
    #
    # DIKKAT (28.11.2026):
    #   Ayni slug'in BIRDEN FAZLA varyanti olabiliyor:
    #     kimi-k3 (fiyatsiz)  +  kimi-k3 (batch, fiyatli)
    #   "primary" alfabetik ilk varyant oldugu icin fiyatsiz olan basa gecebiliyor.
    #   Bu durumda sayfa noindex oluyor ama sitemap'te fiyatli varyant yuzunden
    #   gorunuyordu -> "sitemap'te var ama noindex" tutarsizligi.
    #   Cozum: HERHANGI bir varyantta fiyat varsa indeksle.
    has_prices = any(
        v.dim("input") is not None and v.dim("output") is not None for v in variants
    )
    # Alias ('~...-latest') kayitlari gercek modelin kopyasidir -> noindex.
    ctx["noindex"] = bool(primary.is_alias) or not has_prices
    return TEMPLATES.TemplateResponse(request, "model.html", ctx)




def _parse_tokens(raw: str) -> tuple[int | None, str | None]:
    """Turkce binlik ayracli girdiyi (100.000.000) guvenli bicimde sayiya cevirir."""
    if raw is None or str(raw).strip() == "":
        return (0, None)
    cleaned = str(raw).strip().replace(" ", "").replace(".", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return (None, "Sayi girin. Ornek: 100000000 veya 100.000.000")
    if value < 0:
        return (None, "Negatif token olamaz.")
    if value > 1_000_000_000_000:
        return (None, "Cok buyuk bir deger girdiniz.")
    return (int(value), None)


def _model_options(rows: list[queries.PriceRow], direct_only: bool = False) -> list[dict]:
    """Secenek listesi.

    Ilk HTML'de yalnizca dogrudan saglayici modelleri gomulur (kucuk sayfa, hizli LCP).
    Tam liste (/api/v1/model-options) JavaScript ile yuklenip seceneklere eklenir;
    JS kapaliysa uygulama yine dogrudan API modelleriyle calisir.
    """
    options = []
    # Alias ('~...-latest') kayitlari secenek listesinde de gorunmemeli:
    # sayfalari yok ve ayni fiyati tasiyan gercek kayit zaten listede.
    pool = [x for x in rows
            if x.has_tokens and not x.is_alias and (x.channel == "direct" or not direct_only)]
    for r in sorted(pool, key=lambda x: (x.provider_slug, x.name)):
        label = f"{PROVIDER_LABELS.get(r.provider_slug, r.provider_slug)} · {r.name}"
        if r.variant:
            label += f" ({r.variant})"
        pin = price_value(r.dim("input"))[0]
        pout = price_value(r.dim("output"))[0]
        # Onbellek fiyati: istemci tarafli hesap (calc_client.js) bunu kullanir.
        pcache = price_value(r.dim("cache_read"))[0]
        options.append({
            "value": f"{r.provider_slug}|{r.slug}|{r.variant or ''}",
            "label": label,
            "group": r.channel,
            "input_price": pin,
            "output_price": pout,
            "cache_price": pcache,
        })
    return options


def _find(rows: list[queries.PriceRow], key: str) -> queries.PriceRow | None:
    provider_slug, _, rest = (key or "").partition("|")
    slug, _, variant = rest.partition("|")
    for r in rows:
        if r.provider_slug == provider_slug and r.slug == slug and (r.variant or "") == variant:
            return r
    return None


# Inceleme raporu: bos forma bakan kullaniciyi hizli sonuca goturen hazir senaryolar.
SCENARIOS = [
    {
        "label": {"tr": "Destek botu (küçük)", "en": "Support bot (small)"},
        "note": {
            "tr": "Günde ~2.000 sohbet, sohbet başına 750 girdi + 200 çıktı token",
            "en": "~2,000 chats/day, 750 input + 200 output tokens per chat",
        },
        "inp": "45000000", "out": "12000000",
    },
    {
        "label": {"tr": "Kod asistanı", "en": "Code assistant"},
        "note": {
            "tr": "10 geliştirici, günde ~300 istek, uzun bağlam",
            "en": "10 developers, ~300 requests/day, long context",
        },
        "inp": "90000000", "out": "27000000",
    },
    {
        "label": {"tr": "Doküman özetleme", "en": "Document summarisation"},
        "note": {
            "tr": "Günde 500 dosya, uzun girdi ve kısa çıktı",
            "en": "500 documents/day, long input and short output",
        },
        "inp": "180000000", "out": "24000000",
    },
    {
        "label": {"tr": "İçerik üretimi", "en": "Content generation"},
        "note": {
            "tr": "Ayda ~1.500 uzun metin, dengeli girdi/çıktı",
            "en": "~1,500 long texts/month, balanced input/output",
        },
        "inp": "120000000", "out": "120000000",
    },
]


@router.get("/hesaplayici", response_class=HTMLResponse, include_in_schema=False)
def calculator_page(
    request: Request,
    source: str = Query("", alias="from"),
    target: str = Query("", alias="to"),
    tokens_in: str = Query("100000000", alias="in"),
    tokens_out: str = Query("25000000", alias="out"),
    cache: str = Query("0"),
    dil: str = Query("tr"),
    db: Session = Depends(get_session),
):
    _lang = base_context(db, request).get("lang", "tr")
    rows = queries.price_rows(db)
    options = _model_options(rows, direct_only=False)
    if not options:
        return TEMPLATES.TemplateResponse(request, "404.html",
            base_context(db, request, nav="hesaplayici", noindex=True,
                         message="Henuz hesaplanabilir model fiyati yok."), status_code=404)

    # Varsayilanlar tek kaynaktan (defaults.py) - inceleme raporu madde 7.
    _primary = web_defaults.pick(rows, web_defaults.PREFERRED_PRIMARY)
    _alt = web_defaults.pick(rows, web_defaults.PREFERRED_ALTERNATIVE)
    default_from = web_defaults.key(_primary) if _primary else options[0]["value"]
    default_to = web_defaults.key(_alt) if _alt else options[min(1, len(options) - 1)]["value"]

    # SEO: noindex karari — 28.11.2026'da DEGISTI.
    #
    # ONCE: parametre VARSA noindex. Sonuc: Search Console'da "noindex etiketi
    # tarafindan haric tutuldu" altinda yuzlerce /hesaplayici?from=... URL'i.
    # Bunlarin hepsi AYNI sayfanin farkli secimlerle acilmis haliydi ve
    # canonical'lari zaten ana sayfayi gosteriyordu (cift koruma).
    #
    # Simdi:
    #   - VARSAYILAN secim (hic parametre yok)               -> indekslenir
    #   - Model/token secilmis ama canonical ana sayfa        -> indekslenir
    #     (canonical zaten tek sayfaya indirger; noindex gereksiz ve zararli)
    #   - Yalnizca GERCEKTEN ozel/benzersiz kombinasyonlar   -> indekslenir
    #
    # Kural: hesaplayici sayfasi her zaman canonical'i kendine gosterir
    # (asagida). Bu yuzden noindex'e GEREK YOK; kaldirildi.
    user_selected = False

    source = source or default_from
    target = target or default_to

    errors: dict[str, str] = {}
    n_in, err_in = _parse_tokens(tokens_in)
    n_out, err_out = _parse_tokens(tokens_out)
    if err_in:
        errors["in"] = err_in
    if err_out:
        errors["out"] = err_out

    a = _find(rows, source)
    b = _find(rows, target)
    result = None

    # Onbellek orani: serbest giris (0-95).
    # Hatali deger sessizce yutulmaz; kullaniciya soylenir, hesap 0 ile devam eder.
    cache_share = 0.0
    _cache_raw = (cache or "0").strip().replace("%", "").replace(",", ".")
    try:
        _cache_val = float(_cache_raw or 0)
        if _cache_val < 0 or _cache_val > 95:
            errors["cache"] = (
                "Önbellek oranı 0 ile 95 arasında olmalı."
                if (dil or "tr").lower() != "en"
                else "Cache ratio must be between 0 and 95."
            )
            _cache_val = max(0.0, min(95.0, _cache_val))
        cache_share = _cache_val / 100.0
    except ValueError:
        errors["cache"] = (
            "Önbellek oranı için sayı girin (0–95)."
            if (dil or "tr").lower() != "en"
            else "Enter a number for the cache ratio (0–95)."
        )
        cache_share = 0.0

    # Turkce token carpani: OLCULMUS deger (tek kaynak).
    # Rapor 3. tur: carpan HER IKI modele de uygulanir; tek tarafli uygulama tutarsizdi.
    tr_mult = 1.0
    if (dil or "").lower() == "tr":
        tr_mult = float(turkce_multiplier().get("ratio") or 1.0)
    try:
        cache_share = max(0.0, min(0.95, float(cache or 0) / 100))
    except ValueError:
        cache_share = 0.0

    a = _find(rows, source)
    b = _find(rows, target)
    result = None
    comparison = None
    if not errors and a is not None and b is not None and n_in is not None and n_out is not None:
        from .queries import to_model_price
        import app.web.calc as calc

        # TEK HESAPLAMA MODULU: Compare, Calculator ve Token sayaci ayni fonksiyonu cagirir.
        comparison = calc.compare_models(
            to_model_price(a), to_model_price(b),
            n_in, n_out, tokens_multiplier=tr_mult, cache_share=cache_share,
        )
        fx_row = queries.get_fx(db)
        fx = float(fx_row.rate) if fx_row else None
        ca, cb = comparison["a"], comparison["b"]
        diff = comparison["diff_usd"]
        pct = comparison["saving_pct"]
        result = {
            "from_name": ca.model.name, "to_name": cb.model.name,
            "from_usd": ca.total_usd, "to_usd": cb.total_usd,
            "from_try": ca.total_usd * fx if fx else None,
            "to_try": cb.total_usd * fx if fx else None,
            "diff_usd": diff, "diff_try": diff * fx if fx else None,
            "year_diff_try": diff * fx * 12 if fx else None,
            "pct": pct, "saving": diff > 0,
            "from_in": ca.model.input_per_1m, "from_out": ca.model.output_per_1m,
            "to_in": cb.model.input_per_1m, "to_out": cb.model.output_per_1m,
            "from_tier": ca.model.tier_label, "to_tier": cb.model.tier_label,
            "from_cache": ca.cache_usd, "to_cache": cb.cache_usd,
            "to_bar": round(min(100.0, (cb.total_usd / ca.total_usd * 100) if ca.total_usd else 100), 1),
            "cache_share": round(cache_share * 100),
            "cache_used": cache_share > 0 and (ca.cache_usd > 0 or cb.cache_usd > 0),
            "tr_mult": tr_mult,
            "dil": dil,
            "eff_in": ca.effective_input_tokens,
            "eff_out": ca.effective_output_tokens,
        }

    ctx = base_context(
        db, request, nav="hesaplayici",
        options=options,
        f={"from": source, "to": target, "in": tokens_in, "out": tokens_out,
           "cache": cache, "dil": dil},
        errors=errors,
        result=result,
        scenarios=[
            {
                "label": s["label"].get(_lang, s["label"]["tr"]) if isinstance(s["label"], dict) else s["label"],
                "note": s["note"].get(_lang, s["note"]["tr"]) if isinstance(s["note"], dict) else s["note"],
                "inp": s["inp"],
                "out": s["out"],
            }
            for s in SCENARIOS
        ],
    )
    # Kanonik adres SAYFANIN KENDISI olmali (dile duyarli).
    # Onceki hata: burada sabit "/" yaziyordu; bu yuzden /en/hesaplayici sayfasi da
    # Turkce ana sayfayi kanonik gosteriyordu -> Ingilizce sayfa indekslenemiyordu.
    # request.url.path sorgu dizesi tasimaz; bu yuzden /en/hesaplayici kendi adresini,
    # /hesaplayici de kendi adresini alir. Ikisi de query'siz oldugu icin mukerrerlik yok.
    ctx["canonical"] = canonical_url(request.url.path)
    ctx["noindex"] = user_selected
    return TEMPLATES.TemplateResponse(request, "calculator.html", ctx)




@router.get("/hesaplayici/ses-maliyeti", response_class=HTMLResponse, include_in_schema=False)
def media_cost_page(
    request: Request,
    grup: str = "tts",
    miktar: str = "",
    db: Session = Depends(get_session),
):
    """Ses / gorsel / video uretim maliyeti (rapor 8. tur arastirmasi).

    Neden bu ozellik: seslendirme maliyeti en yuksek ROI'li arac cikti
    (ElevenLabs affiliate %22, TR'de gercek arama talebi, zayif rekabet).
    """
    from . import media_cost as mc

    lang = base_context(db, request).get("lang", "tr")
    group = grup if grup in ("tts", "stt", "image", "video") else "tts"

    # Varsayilan miktar: gruba gore anlamli bir sayi (uydurma fiyat degil, ornek hacim)
    defaults = {"tts": "10000", "stt": "60", "image": "100", "video": "30"}
    raw = (miktar or defaults[group]).strip()
    try:
        qty = float(re.sub(r"[^\d.]", "", raw) or 0)
    except ValueError:
        qty = 0.0
    qty = max(0.0, min(qty, 100_000_000))

    unit_labels = {
        "tts": "karakter" if lang == "tr" else "characters",
        "stt": "dakika" if lang == "tr" else "minutes",
        "image": "görsel" if lang == "tr" else "images",
        "video": "saniye" if lang == "tr" else "seconds",
    }

    rows = mc.compare(group, qty) if qty > 0 else []

    # TUM gruplarin satirlari istemciye verilir (21.11.2026).
    # Neden: statik sitede "Tur" secildiginde sunucu yok; tablo ses modellerinde
    # kaliyordu. Artik JS, secilen grubun satirlarini bu JSON'dan cizip
    # miktara gore aninda hesaplar. Sunucu ile AYNI fonksiyon (mc.compare) kullanilir.
    all_rows = {g: mc.compare(g, qty_by_group) for g, qty_by_group in {
        "tts": qty if group == "tts" else float(defaults["tts"]),
        "stt": qty if group == "stt" else float(defaults["stt"]),
        "image": qty if group == "image" else float(defaults["image"]),
        "video": qty if group == "video" else float(defaults["video"]),
    }.items()}

    ctx = base_context(db, request, nav="hesaplayici",
                       grup=group, miktar=raw, birim=unit_labels[group], rows=rows,
                       all_rows=all_rows, unit_labels=unit_labels)
    ctx["canonical"] = canonical_url("/hesaplayici/ses-maliyeti")
    return TEMPLATES.TemplateResponse(request, "ses_maliyeti.html", ctx)


@router.get("/karsilastir", response_class=HTMLResponse, include_in_schema=False)
def compare_page(
    request: Request,
    models: list[str] = Query(default=[]),
    tokens_in: str = Query("100000000", alias="in"),
    tokens_out: str = Query("25000000", alias="out"),
    dil: str = Query("tr"),
    db: Session = Depends(get_session),
):
    rows = queries.price_rows(db)
    options = _model_options(rows, direct_only=True)
    # Kanal etiketi dile gore (EN sayfada Turkce etiket kaliyordu).
    _lang = base_context(db, request).get("lang", "tr")
    chosen = [m for m in models if m][:4]
    error = None
    cards: list[dict] = []

    # Inceleme raporu: sayfa bos acilmasin. Iki farkli bilinen model varsayilan secilir,
    # boylece kullanici acilista ornek sonucu gorur. 3. ve 4. secici bos kalir.
    if not chosen:
        # Iki farkli, bilinen model varsayilan secilir: sayfa bos acilmasin.
        # Once taninmis modeller denenir; yoksa en ucuz iki dogrudan model kullanilir.
        defaults: list[str] = []
        for needle_set in (web_defaults.PREFERRED_PRIMARY, web_defaults.PREFERRED_ALTERNATIVE):
            row = web_defaults.pick(rows, needle_set)
            if row is not None:
                k = web_defaults.key(row)
                if k not in defaults:
                    defaults.append(k)
        if len(defaults) < 2:
            # Yedek secim: once farkli saglayicilardan, yetmezse ayni saglayicidan devam et.
            candidates = sorted(
                (r for r in rows if r.has_tokens and r.channel == "direct"),
                key=lambda r: (price_value(r.dim("input"))[0] or 0),
            )
            picked: list[str] = []
            for r in candidates:
                key = f"{r.provider_slug}|{r.slug}|{r.variant or ''}"
                if key in picked or key in defaults:
                    continue
                picked.append(key)
                if len(picked) >= 2:
                    break
            # Bilinen modellerden gelenleri koru, eksigi yedekten tamamla.
            for key in picked:
                if len(set(defaults)) >= 2:
                    break
                if key not in defaults:
                    defaults.append(key)
        chosen = list(dict.fromkeys(defaults))[:2]

    n_in, err_in = _parse_tokens(tokens_in)
    n_out, err_out = _parse_tokens(tokens_out)
    if err_in or err_out:
        error = err_in or err_out

    fx = queries.get_fx(db)
    fx_rate = float(fx.rate) if fx else None

    if len(chosen) < 2:
        if chosen:
            error = "En az iki model seçin."
    elif not error and n_in is not None and n_out is not None:
        picked = []
        for key in chosen:
            row = _find(rows, key)
            if row is not None and row.has_tokens:
                picked.append(row)
        if len(picked) < 2:
            error = "Seçilen modellerden en az biri için girdi/çıktı fiyatı bulunamadı."
        else:
            # TEK HESAPLAMA MODULU: Hesaplayici ile ayni fonksiyon, ayni varsayimlar.
            from .queries import to_model_price
            import app.web.calc as calc

            # Rapor 4. tur P0-3: carpan sessizce uygulanmasin; dil secici ve rozet var.
            tr_mult = 1.0
            if (dil or "").lower() == "tr":
                tr_mult = float(turkce_multiplier().get("ratio") or 1.0)
            costs = []
            for row in picked:
                breakdown = calc.monthly_cost(
                    to_model_price(row), n_in, n_out, tokens_multiplier=tr_mult
                )
                costs.append((row, breakdown))
            if costs:
                cheapest = min(c[1].total_usd for c in costs)
                top = max(c[1].total_usd for c in costs) or 1.0
                for row, bd in costs:
                    cards.append({
                        "name": bd.model.name,
                        "provider_slug": bd.model.provider,
                        "slug": bd.model.slug,
                        "provider_label": PROVIDER_LABELS.get(bd.model.provider, row.provider_name),
                        "channel_label": (
                            CHANNEL_LABELS_EN["direct"] if row.channel == "direct" else CHANNEL_LABELS_EN["marketplace"]
                        ) if _lang == "en" else (
                            "Doğrudan API" if row.channel == "direct" else "Pazaryeri"
                        ),
                        "in_price": bd.model.input_per_1m,
                        "out_price": bd.model.output_per_1m,
                        "month_usd": bd.total_usd,
                        "month_try": bd.total_usd * fx_rate if fx_rate else None,
                        "diff_try": (bd.total_usd - cheapest) * fx_rate if fx_rate else None,
                        "saving_pct": ((cheapest - bd.total_usd) / cheapest * 100) if cheapest else None,
                        "bar_pct": max(4, min(100, bd.total_usd / top * 100)),
                        "best": abs(bd.total_usd - cheapest) < 1e-9,
                        "observed": row.observed_at,
                        "tier": bd.model.tier_label,
                        "tr_mult": tr_mult,
                    })
                cards.sort(key=lambda c: c["month_usd"])

    ctx = base_context(
        db, request, nav="karsilastir",
        options=options, selected=chosen, cards=cards, error=error,
        f={"from": "", "to": "", "in": tokens_in, "out": tokens_out,
           "cache": "0", "dil": "tr"},
        base_q={"models": chosen, "in": tokens_in, "out": tokens_out, "dil": dil},
    )
    ctx["canonical"] = canonical_url("/karsilastir")
    ctx["noindex"] = False   # varsayilan ornek her zaman ayni; indekslenebilir
    return TEMPLATES.TemplateResponse(request, "compare.html", ctx)


@router.get("/token-sayaci", response_class=HTMLResponse, include_in_schema=False)
def token_counter(request: Request, db: Session = Depends(get_session)):
    rows = queries.price_rows(db)
    options = _model_options(rows, direct_only=True)
    _counter = web_defaults.pick(rows, web_defaults.PREFERRED_COUNTER)
    ctx = base_context(db, request, nav="token", options=options,
                       default_model=web_defaults.key(_counter) if _counter else "")
    ctx["canonical"] = canonical_url("/token-sayaci")
    return TEMPLATES.TemplateResponse(request, "token_sayaci.html", ctx)


@router.get("/gpu-maliyetleri", response_class=HTMLResponse, include_in_schema=False)
def gpu_page(
    request: Request,
    provider: str = "",
    kind: str = "",
    family: str = "",
    sort: str = "vram",
    db: Session = Depends(get_session),
):
    from sqlalchemy import func as sqlfunc, select as sselect
    from ..models import GpuPrice, GpuProvider

    # Saglayici + GPU ailesi bazinda en iyi (en dusuk on-demand) fiyat
    stmt = (
        sselect(GpuPrice, GpuProvider)
        .join(GpuProvider, GpuProvider.id == GpuPrice.provider_id)
        .where(GpuPrice.status == "approved")
        .order_by(GpuPrice.price_per_hour)
    )
    # Inceleme raporu: GPU tablosunda filtre/siralama yoktu.
    if provider:
        stmt = stmt.where(GpuProvider.slug == provider)
    if kind:
        stmt = stmt.where(GpuPrice.price_kind == kind)
    if family:
        stmt = stmt.where(GpuPrice.gpu_family == family)
    rows = db.execute(stmt).all()

    fam_map: dict[str, dict] = {}
    prov_map: dict[str, dict] = {}
    for price, gp in rows:
        key = price.gpu_family
        entry = fam_map.setdefault(key, {
            "family": key, "vram": price.vram_gb, "best": None, "offers": [],
            "kinds": set(),
        })
        entry["offers"].append({
            "provider": gp.name, "provider_slug": gp.slug,
            "gpu_model": price.gpu_model, "price": float(price.price_per_hour),
            "kind": price.price_kind, "vram": price.vram_gb, "url": with_affiliate(gp.pricing_url, gp.slug),
            "min_lease": float(price.min_lease_hours) if price.min_lease_hours else None,
            "observed": price.observed_at,
        })
        entry["kinds"].add(price.price_kind)
        # Varsayilan karsilastirma ON-DEMAND fiyatidir: aninda acilir ve karsilastirilabilir.
        # Spot/topluluk fiyatlari ayri gosterilir; tek bir ucuz aykiri deger tabloyu ele gecirmesin.
        if price.price_kind == "on_demand":
            if entry["best"] is None or float(price.price_per_hour) < entry["best"]["price"]:
                entry["best"] = entry["offers"][-1]
        if price.vram_gb and not entry["vram"]:
            entry["vram"] = price.vram_gb

        pe = prov_map.setdefault(gp.slug, {
            "name": gp.name, "slug": gp.slug, "url": with_affiliate(gp.pricing_url, gp.slug),
            "kind": gp.kind, "count": 0, "min": None, "max": None,
        })
        pe["count"] += 1
        value = float(price.price_per_hour)
        pe["min"] = value if pe["min"] is None else min(pe["min"], value)
        pe["max"] = value if pe["max"] is None else max(pe["max"], value)

    families = []
    for entry in fam_map.values():
        offers = sorted(entry["offers"], key=lambda o: o["price"])
        on_demand = [o for o in offers if o["kind"] == "on_demand"]
        best = entry["best"] or (on_demand[0] if on_demand else offers[0])
        shown = offers[:6]
        # Inceleme raporu madde 1: aralik GOSTERILEN satirlardan hesaplanir.
        # Once 13,260 gibi listede olmayan bir ust deger gorunuyordu (tutarsizlik).
        shown_prices = [o["price"] for o in shown] + [best["price"]]
        families.append({
            "family": entry["family"],
            "vram": entry["vram"],
            "best": best,
            "offers": shown,
            "count": len(offers),
            "max": max(shown_prices),
            "cheapest_any": offers[0],
            "has_discount": bool(on_demand) and offers[0]["kind"] != "on_demand",
        })
    # VRAM buyukten kucuge, sonra fiyat
    # Siralama: vram (buyuk->kucuk), price (ucuz->pahali), gb (TL/GB VRAM)
    if sort == "price":
        families.sort(key=lambda f: f["best"]["price"])
    elif sort == "vram":
        families.sort(key=lambda f: (-(f["vram"] or 0), f["best"]["price"]))
    else:
        families.sort(key=lambda f: (-(f["vram"] or 0), f["best"]["price"]))

    # $/GB VRAM: karsilastirilabilir birim maliyet
    for f in families:
        vram = f["vram"] or 0
        f["per_gb"] = round(f["best"]["price"] / vram, 4) if vram else None

    providers = sorted(prov_map.values(), key=lambda p: p["name"])
    total = sum(p["count"] for p in providers)
    ctx = base_context(
        db, request, nav="gpu",
        families=families,
        providers=providers,
        gpu_count=total,
        has_gpu=bool(families),
        f={"provider": provider, "kind": kind, "sort": sort},
        provider_options=sorted({p["slug"]: p["name"] for p in providers}.items()),
    )
    ctx["canonical"] = canonical_url("/gpu-maliyetleri")
    # SEO: yalnizca KULLANICININ actigi filtre/siralama noindex yapar.
    ctx["noindex"] = bool(provider or kind or family or sort != "vram")
    if os.getenv("SEO_DEBUG"):
        print(f"[seo] provider={provider!r} kind={kind!r} family={family!r} sort={sort!r} -> noindex={ctx['noindex']}")
    return TEMPLATES.TemplateResponse(request, "gpu.html", ctx)




# Inceleme raporu (11.11.2026): yayimlanmis duzeltmeler kamuya acik olsun.
CORRECTIONS: list[dict] = [
    {
        "date": "12.11.2026",
        "item": "gemini-embedding-2 (Gemini)",
        "old": "girdi 0,200 USD/1M (tek kayıt)",
        "new": "0,200 metin · 0,450 görsel · 6,50 ses · 12,00 video",
        "reason": (
            "Metin/görsel/ses/video girdi fiyatları aynı 'input' kalemine yazılıyordu; "
            "artık ayrı boyutlarda. Aynı kalemde birden fazla fiyat yayınlanamaz kuralı eklendi."
        ),
    },
    {
        "date": "12.11.2026",
        "item": "Anthropic bağlam dilimleri",
        "old": "aynı kalemde 0,125 ve 0,625 (ikisi de 'standart')",
        "new": "≤100K: 0,125 · >100K: 0,625",
        "reason": "Bağlam dilimi etiketsiz kaldığı için iki fiyat tek kalemde görünüyordu.",
    },
    {
        "date": "11.11.2026",
        "item": "z-ai/glm-5.2, deepseek-v4.1-flash, kimi-k3 (OpenRouter)",
        "old": "girdi 0,007 USD/1M",
        "new": "yayından kaldırıldı",
        "reason": "Çıktı/girdi oranı 971× — kaynakta birim hatası; doğrulanana kadar yayınlanmıyor.",
    },
    {
        "date": "11.11.2026",
        "item": "Tüm fiyat tablosu",
        "old": "13,860 USD",
        "new": "13,86 USD",
        "reason": "Üç ondalık yazım on üç bin diye okunuyordu; basamak sayısı değere göre uyarlandı.",
    },
]


def _legal(db, request, template: str, title: str, desc: str, **extra):
    ctx = base_context(db, request, nav="legal", page_title=title, page_desc=desc,
                       contact_email=CONTACT_EMAIL, **extra)
    ctx["canonical"] = canonical_url(request.url.path)
    return TEMPLATES.TemplateResponse(request, template, ctx)


@router.get("/gizlilik", response_class=HTMLResponse, include_in_schema=False)
def privacy_page(request: Request, db: Session = Depends(get_session)):
    return _legal(db, request, "legal_privacy.html", "Gizlilik ve KVKK aydınlatma",
                  "Hangi veriler işleniyor, çerez kullanımı, KVKK kapsamındaki haklarınız ve sorumluluk reddi.")


@router.get("/api-dokumantasyon", response_class=HTMLResponse, include_in_schema=False)
def api_docs_page(request: Request, db: Session = Depends(get_session)):
    """Ucretsiz JSON API dokumantasyonu.

    Neden eklendi: alt bilgi ve hakkinda sayfasi /docs adresine baglanti veriyordu
    ama statik sitede sunucu olmadigi icin /docs 404 donuyordu. Artik gercek,
    icerikli bir sayfa var; sundugumuz JSON uclarini belgeliyor.
    """
    ctx = base_context(db, request, nav="api")
    ctx["canonical"] = canonical_url("/api-dokumantasyon")
    return TEMPLATES.TemplateResponse(request, "api_docs.html", ctx)


@router.get("/docs", include_in_schema=False)
def docs_redirect():
    """Eski /docs baglantilari kirilmasin (FastAPI'nin varsayilan /docs'u kapali)."""
    return RedirectResponse("/api-dokumantasyon", status_code=301)


@router.get("/kullanim-kosullari", response_class=HTMLResponse, include_in_schema=False)
def terms_page(request: Request, db: Session = Depends(get_session)):
    """Kullanim kosullari - AdSense ve genel yayin icin zorunlu yasal sayfa."""
    return _legal(db, request, "legal_terms.html", "Kullanım koşulları",
                  "Verinin kullanım izni, garanti reddi, sorumluluk sınırı ve fikri mülkiyet koşulları.")


CHANNEL_LABELS_EN = {"direct": "Direct API", "marketplace": "Marketplace"}

CONTACT_TOPICS = [
    ("danismanlik", "AI Maliyet Denetimi / Danışmanlık"),
    ("duzeltme", "Veri düzeltmesi / hatalı fiyat"),
    ("isbirligi", "İş birliği / sponsorluk"),
    ("basin", "Basın"),
    ("teknik", "Teknik sorun"),
    ("diger", "Diğer"),
]


def _contact_ctx(db, request, form=None, errors=None):
    ctx = base_context(db, request, nav="iletisim")
    ctx.update({
        "canonical": canonical_url("/iletisim"),
        "topics": CONTACT_TOPICS,
        "form": form or {"name": "", "email": "", "topic": "duzeltme", "message": ""},
        "errors": errors or {},
    })
    return ctx


@router.get("/iletisim", response_class=HTMLResponse, include_in_schema=False)
def contact_page(request: Request, db: Session = Depends(get_session)):
    """Site ici iletisim formu.

    Asil gonderim /api/iletisim (Cloudflare Function -> D1 + Resend).
    Buradaki POST yalnizca JS kapaliysa devreye giren yedektir.
    """
    topic = (request.query_params.get("topic") or "").strip()
    valid = dict(CONTACT_TOPICS)
    form = {"name": "", "email": "", "topic": topic if topic in valid else "duzeltme", "message": ""}
    return TEMPLATES.TemplateResponse(request, "iletisim.html", _contact_ctx(db, request, form=form))


@router.post("/iletisim", response_class=HTMLResponse, include_in_schema=False)
async def contact_post(request: Request, db: Session = Depends(get_session)):
    """JS kapali senaryosu: formu dogrula ve kullaniciya durum bildir."""
    data = await request.form()
    form = {
        "name": str(data.get("name") or "").strip()[:80],
        "email": str(data.get("email") or "").strip()[:160],
        "topic": str(data.get("topic") or "diger"),
        "message": str(data.get("message") or "").strip()[:4000],
    }
    errors: dict[str, str] = {}
    if len(form["name"]) < 2:
        errors["name"] = "Adınızı yazın."
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", form["email"]):
        errors["email"] = "Geçerli bir e-posta adresi girin."
    if form["topic"] not in dict(CONTACT_TOPICS):
        errors["topic"] = "Konu seçin."
    if len(form["message"]) < 10:
        errors["message"] = "Mesaj en az 10 karakter olmalı."

    ctx = _contact_ctx(db, request, form=form, errors=errors)
    if not errors:
        ctx["sent_fallback"] = True
    return TEMPLATES.TemplateResponse(
        request, "iletisim.html", ctx, status_code=400 if errors else 200
    )


@router.get("/duzeltmeler", response_class=HTMLResponse, include_in_schema=False)
def corrections_page(request: Request, db: Session = Depends(get_session)):
    return _legal(db, request, "legal_corrections.html", "Düzeltmeler",
                  "Yayımlanmış fiyat düzeltmelerinin kamuya açık kaydı: eski değer, yeni değer ve gerekçe.",
                  corrections=CORRECTIONS)




def _turkce_data() -> dict:
    """Turkce/Ingilizce token olcum verisi (gercek tokenizer ile uretildi)."""
    import json
    from pathlib import Path

    path = Path(__file__).parent / "data" / "turkce_token.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"encoding": "-", "samples": [],
                "totals": {"tr_tokens": 0, "en_tokens": 0, "ratio": 1, "extra_pct": 0},
                "efficiency": {"tr_chars_per_token": 0, "en_chars_per_token": 0}}


@router.get("/turkce-token-maliyeti", response_class=HTMLResponse, include_in_schema=False)
def turkce_token_page(request: Request, db: Session = Depends(get_session)):
    rows = queries.price_rows(db)
    options = _model_options(rows, direct_only=True)
    ctx = base_context(db, request, nav="token", data=_turkce_data(), options=options)
    ctx["canonical"] = canonical_url("/turkce-token-maliyeti")
    return TEMPLATES.TemplateResponse(request, "turkce_token.html", ctx)




@router.get("/degisiklikler", response_class=HTMLResponse, include_in_schema=False)
def changes_page(request: Request, days: int = 30, db: Session = Depends(get_session)):
    """Son N gunde fiyati degisen modeller + yayimlanmis duzeltmeler."""
    from sqlalchemy import func as sqlfunc, select as sselect
    from ..models import Model, PriceObservation, Provider

    days = max(1, min(365, days))
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)

    rows = db.execute(
        sselect(PriceObservation, Model, Provider)
        .join(Model, Model.id == PriceObservation.model_id)
        .join(Provider, Provider.id == Model.provider_id)
        .where(PriceObservation.status == "approved", PriceObservation.observed_at >= cutoff)
        .order_by(PriceObservation.observed_at.desc())
    ).all()

    # Model + kalem + donem bazinda en eski ve en yeni gozlemi karsilastir.
    # Rapor 3. tur bulgu 5: degerler 1M token birimine cevrilmeli (ham per-token degil).
    # Rapor 3. tur bulgu 6: yuvarlanmis sifir farkindan yuzde uretilmemeli.
    per_million = {"USD/1M_tokens": 1.0, "USD/1K_tokens": 1000.0, "USD/token": 1_000_000.0}
    grouped: dict[tuple, list] = {}
    for obs, model, prov in rows:
        k = (model.id, obs.price_dimension, obs.peak_period, obs.tier_label)
        grouped.setdefault(k, []).append((obs, model, prov))

    changes = []
    for k, items in grouped.items():
        items.sort(key=lambda x: x[0].observed_at)
        first, last = items[0], items[-1]
        factor = per_million.get(last[0].billing_unit, 1.0)
        old = float(first[0].amount) * factor
        new = float(last[0].amount) * factor
        if old <= 0:
            continue
        # Anlamli basamak: gosterilen degerler esitse satir gizlenir.
        if round(old, 4) == round(new, 4):
            continue
        pct = (new - old) / old * 100
        if abs(pct) < 0.05:
            continue
        model = last[1]
        from .queries import split_variant, to_slug
        base, _variant = split_variant(model.canonical_id)
        changes.append({
            "model": base,
            "slug": to_slug(base),
            "provider": last[2].slug,
            "dimension": DIMENSION_TR.get(last[0].price_dimension, last[0].price_dimension),
            "old": old,
            "new": new,
            "pct": pct,
            "date": last[0].observed_at,
            "needs_review": abs(pct) > 30,
        })
    changes.sort(key=lambda c: abs(c["pct"]), reverse=True)

    ctx = base_context(db, request, nav="degisiklikler",
                       changes=changes[:60], corrections=CORRECTIONS, days=days)
    ctx["canonical"] = canonical_url("/degisiklikler")
    return TEMPLATES.TemplateResponse(request, "degisiklikler.html", ctx)




CONSENT_VERSION = "2026-11-12"


def _valid_email(value: str) -> bool:
    import re

    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", (value or "").strip()))


@router.post("/uyari", response_class=HTMLResponse, include_in_schema=False)
def subscribe_alert(
    request: Request,
    email: str = Form(""),
    target: str = Form(""),
    target_label: str = Form(""),
    direction: str = Form("any"),
    threshold_pct: str = Form("10"),
    consent: str = Form(""),
    db: Session = Depends(get_session),
):
    """Fiyat uyarisi kaydi. Cift onay: onaylanmadan e-posta gonderilmez."""
    import secrets

    from ..models import PriceAlert

    errors: dict[str, str] = {}
    email = (email or "").strip().lower()
    if not _valid_email(email):
        errors["email"] = "Gecerli bir e-posta adresi girin."
    if consent not in ("on", "1", "true", "yes"):
        errors["consent"] = "Devam etmek icin aydinlatma metnini onaylamaniz gerekir."
    try:
        threshold = float(threshold_pct or 10)
    except ValueError:
        threshold = 10.0
    threshold = max(1.0, min(90.0, threshold))

    created = None
    duplicate = False
    if not errors:
        existing = db.scalars(
            sselect(PriceAlert).where(
                PriceAlert.email == email,
                PriceAlert.target == target,
                PriceAlert.unsubscribed_at.is_(None),
            )
        ).first()
        if existing is not None:
            duplicate = True
        else:
            created = PriceAlert(
                email=email,
                target=(target or "all")[:200],
                target_label=(target_label or "Tum modeller")[:200],
                direction=direction if direction in ("up", "down", "any") else "any",
                threshold_pct=Decimal(str(threshold)),
                confirmed=False,
                confirm_token=secrets.token_urlsafe(32),
                consent_at=dt.datetime.now(dt.timezone.utc),
                consent_text_version=CONSENT_VERSION,
            )
            db.add(created)
            db.commit()

    ctx = base_context(
        db, request,
        page_title="Fiyat uyarisi",
        page_desc="Bir modelin veya GPU ailesinin fiyati degistiginde e-posta ile haber veriyoruz.",
        contact_email=CONTACT_EMAIL,
        errors=errors,
        submitted=not errors,
        duplicate=duplicate,
        form={"email": email, "target": target, "target_label": target_label,
              "direction": direction, "threshold_pct": threshold_pct},
    )
    ctx["canonical"] = canonical_url("/uyari")
    ctx["noindex"] = True
    return TEMPLATES.TemplateResponse(request, "uyari.html", ctx)


@router.get("/uyari", response_class=HTMLResponse, include_in_schema=False)
def alert_page(request: Request, target: str = "", label: str = "", db: Session = Depends(get_session)):
    ctx = base_context(
        db, request,
        page_title="Fiyat uyarisi",
        page_desc="Bir modelin veya GPU ailesinin fiyati degistiginde e-posta ile haber veriyoruz. Ucretsiz.",
        contact_email=CONTACT_EMAIL,
        errors={},
        submitted=False,
        duplicate=False,
        form={"email": "", "target": target, "target_label": label,
              "direction": "down", "threshold_pct": "10"},
    )
    ctx["canonical"] = canonical_url("/uyari")
    ctx["noindex"] = True
    return TEMPLATES.TemplateResponse(request, "uyari.html", ctx)




@router.get("/rehber", response_class=HTMLResponse, include_in_schema=False)
def guide_index(request: Request, db: Session = Depends(get_session)):
    from .content.guides import GUIDES

    ctx = base_context(db, request, nav="rehber", guides=GUIDES)
    ctx["canonical"] = canonical_url("/rehber")
    return TEMPLATES.TemplateResponse(request, "guide_index.html", ctx)


@router.get("/rehber/{slug}", response_class=HTMLResponse, include_in_schema=False)
def guide_page(slug: str, request: Request, db: Session = Depends(get_session)):
    from .content.guides import GUIDES, by_slug

    guide = by_slug(slug)
    if guide is None:
        return TEMPLATES.TemplateResponse(
            request, "404.html",
            base_context(db, request, nav="rehber", noindex=True,
                         message="Bu rehber yazisi bulunamadi."),
            status_code=404,
        )
    others = [g for g in GUIDES if g.slug != slug][:3]

    # Ornek tablolar gercek veriden uretilir; elle yazilmis fiyat yok.
    rows = queries.price_rows(db)
    examples = []
    for needle in ("claude-sonnet-4.5", "deepseek-v4-pro", "gpt-6-luna"):
        row = next((r for r in rows if r.name == needle and r.has_tokens), None)
        if row:
            examples.append({
                "name": row.name,
                "input": price_value(row.dim("input"))[0],
                "output": price_value(row.dim("output"))[0],
            })

    peak_examples = []
    for r in rows:
        if r.name.startswith("deepseek") and "input" in r.dims:
            d = r.dims["input"]
            if d.get("peak_period") in ("peak", "off_peak"):
                peak_examples.append({
                    "model": r.name,
                    "dimension": "Girdi (input)",
                    "period": "Yogun saat" if d["peak_period"] == "peak" else "Yogun olmayan saat",
                    "price": price_value(d)[0],
                })
    peak_examples.sort(key=lambda x: (x["model"], x["period"]))

    gpu_samples: list[dict] = []
    api_equivalent = 0.0
    cheapest = {"name": "-", "input": 0.0, "output": 0.0}
    if slug == "api-mi-kendi-gpu-mu":
        from ..models import GpuPrice, GpuProvider
        gpu_rows = db.execute(
            sselect(GpuPrice, GpuProvider)
            .join(GpuProvider, GpuProvider.id == GpuPrice.provider_id)
            .where(GpuPrice.status == "approved", GpuPrice.price_kind == "on_demand")
            .order_by(GpuPrice.price_per_hour)
        ).all()
        seen_fam: set[str] = set()
        for price, prov in gpu_rows:
            if price.gpu_family in seen_fam:
                continue
            seen_fam.add(price.gpu_family)
            gpu_samples.append({
                "family": price.gpu_family,
                "vram": price.vram_gb,
                "price": float(price.price_per_hour),
            })
            if len(gpu_samples) >= 6:
                break
        direct = [r for r in rows if r.channel == "direct" and r.has_tokens]
        if direct:
            cheapest_row = sorted(direct, key=lambda r: (price_value(r.dim("input"))[0] or 0))[0]
            ci = price_value(cheapest_row.dim("input"))[0] or 0
            co = price_value(cheapest_row.dim("output"))[0] or 0
            cheapest = {"name": cheapest_row.name, "input": ci, "output": co}
            if gpu_samples and ci > 0:
                monthly_gpu = gpu_samples[0]["price"] * 730
                blended = ci * 0.75 + co * 0.25
                api_equivalent = round(monthly_gpu / blended, 1) if blended else 0.0

    ctx = base_context(db, request, nav="rehber", guide=guide, other_guides=others,
                       examples=examples, peak_examples=peak_examples,
                       gpu_samples=gpu_samples, api_equivalent=api_equivalent,
                       api_samples=[r for r in rows if r.channel == "direct"][:10],
                       cheapest=cheapest)
    ctx["canonical"] = canonical_url(f"/rehber/{slug}")
    ctx["noindex"] = False
    return TEMPLATES.TemplateResponse(request, "rehber/" + slug + ".html", ctx)


@router.get("/hakkinda", response_class=HTMLResponse, include_in_schema=False)
def about_page(request: Request, db: Session = Depends(get_session)):
    from sqlalchemy import func as sqlfunc
    from ..models import DataSource, GpuPrice, PriceObservation, Provider

    _is_en = (base_context(db, request).get("lang") == "en")
    method_labels = (
        {"http_json": "Official JSON API", "http_html": "Official pricing page (HTML)"}
        if _is_en
        else {"http_json": "Resmî JSON API", "http_html": "Resmî fiyat sayfası (HTML)"}
    )
    src_rows = db.execute(
        sselect(DataSource).where(DataSource.is_official.is_(True)).order_by(DataSource.provider_id)
    ).scalars().all()
    by_provider = {p.id: p for p in queries.providers(db)}
    used_urls = {cls.source_url.rstrip("/") for cls in COLLECTORS.values()}
    grouped: dict[int, dict] = {}
    for s in src_rows:
        prov = by_provider.get(s.provider_id)
        if prov is None:
            continue
        entry = grouped.setdefault(prov.id, {"name": prov.name, "primary": None, "extra": []})
        item = {"url": s.source_url, "method": method_labels.get(s.retrieval_method, s.retrieval_method)}
        is_used = s.source_url.rstrip("/") in used_urls
        if entry["primary"] is None or (is_used and entry["primary"]["url"] not in used_urls):
            if entry["primary"] is not None:
                entry["extra"].append(entry["primary"])
            entry["primary"] = item
        else:
            entry["extra"].append(item)
    sources = [
        {"name": e["name"], "pricing_url": e["primary"]["url"], "method": e["primary"]["method"],
         "extra": e["extra"]}
        for e in grouped.values()
    ]
    observation_count = db.scalar(
        sselect(sqlfunc.count(PriceObservation.id)).where(PriceObservation.status == queries.APPROVED)
    ) or 0
    gpu_count = db.scalar(
        sselect(sqlfunc.count(GpuPrice.id)).where(GpuPrice.status == "approved")
    ) or 0
    ctx = base_context(db, request, nav="hakkinda", sources=sources,
                       observation_count=observation_count, gpu_count=gpu_count,
                       contact_email=CONTACT_EMAIL, stale_days=queries.STALE_DAYS)
    ctx["canonical"] = canonical_url("/hakkinda")
    return TEMPLATES.TemplateResponse(request, "about.html", ctx)


# ---------------------------------------------------------------------------
# Dil / para birimi varyantlari: /en/... ve /try/...
#
# Neden: statik export bu adresleri uretiyor (VARIANTS) ama dinamik sunucuda
# karsiligi yoktu -> /en/fiyatlar 404 donuyordu (6. tur denetimi, gercek hata).
# render.base_context dil ve para birimini YOL UZERINDEN cozer (_parse_path),
# bu yuzden ayni handler'a baglamak yeterli.
# ---------------------------------------------------------------------------
_VARIANT_PAGES = [
    ("hesaplayici/ses-maliyeti", media_cost_page, "media-cost"),
    ("fiyatlar", prices_page, "prices"),
    ("hesaplayici", calculator_page, "calculator"),
    ("karsilastir", compare_page, "compare"),
    ("token-sayaci", token_counter, "token-sayaci"),
    ("gpu-maliyetleri", gpu_page, "gpu"),
    ("hakkinda", about_page, "about"),
    ("uyari", None, "uyari"),
]


def _register_variants() -> None:
    """/en/<sayfa>, /try/<sayfa>, /en/try/<sayfa> rotalarini baglar."""
    from .render import _parse_path  # noqa: F401  (dokumantasyon amacli import)

    for slug, handler, _kind in _VARIANT_PAGES:
        if handler is None:
            continue
        for prefix in ("/en", "/try", "/en/try"):
            path = f"{prefix}/{slug}"
            # Ayni fonksiyonu farkli yola baglamak FastAPI'de destekli;
            # endpoint adi cakismasin diye bitisik isim veriyoruz.
            router.add_api_route(
                path,
                handler,
                methods=["GET"],
                response_class=HTMLResponse,
                include_in_schema=False,
                name=f"variant_{prefix.strip('/').replace('/', '_')}_{slug}",
            )


_register_variants()


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots():
    """robots.txt

    NOT: /api/ ARTIK ENGELLENMIYOR. Neden degisti:
      - Site "ucretsiz JSON API" vaat ediyor ve API sayfasi buna baglanti veriyor;
        robots ile engellemek bu vaatle celisiyordu.
      - Fiyat verisi kamuya acik ve ticari deger tasiyan bir kaynak; arama
        motorlarinin JSON uclarina erisebilmesi trafik getirir.
      - Gizli/admin alanlar zaten /admin altinda ve orasi kapali kaliyor.
    Yalnizca GERCEKTEN gizli ve form/oturum iceren yollar engellenir.
    """
    return ("User-agent: *\n"
            "Allow: /\n"
            "Allow: /api/v1/\n"
            "Disallow: /admin\n"
            # Form POST uclari: indekslenecek icerik yok, yalnizca yazma islemi.
            "Disallow: /api/uyari\n"
            "Disallow: /api/iletisim\n"
            "Disallow: /api/bildir\n"
            "Disallow: /api/bulten\n"
            "Disallow: /api/bulten-onay\n"
            "Disallow: /api/bulten-iptal\n"
            "Disallow: /api/bulten-gonder\n"
            "Disallow: /api/onayla\n"
            "Disallow: /api/iptal\n"
            # --- Parametreli URL'ler: AYNI SAYFANIN SONSUZ VARYANTI ---
            # Neden (28.11.2026, Search Console): "Yonlendirmeli sayfa 265" ve
            # "Alternatif sayfa 263" uyarilarinin buyuk kismi su desenlerdi:
            #   /hesaplayici?from=openai|gpt-6-1-terra
            #   /karsilastir?models=openrouter|tencent/hy-mt2-1.8b
            #   /en/try/fiyatlar?sort=popular&page=5
            # Hepsi ayni sayfanin farkli secimle acilmis hali; canonical zaten
            # ana sayfayi gosteriyor. robots ile taramayi durdurmak tarama
            # butcesini kurtarir ve bu uyarilari kaynagindan keser.
            #
            # DIKKAT: "*" joker karakter yalnizca sonda desteklenir; bu yuzden
            # "?" ile baslayan sorgu desenleri ayri ayri yazilir.
            "Disallow: /fiyatlar?*\n"
            "Disallow: /hesaplayici?*\n"
            "Disallow: /karsilastir?*\n"
            "Disallow: /*?page=\n"
            "Disallow: /*?sort=\n"
            "Disallow: /*?provider=\n"
            "Disallow: /*?models=\n"
            "Disallow: /*?from=\n"
            "Disallow: /*?topic=\n"
            "\n"
            f"Sitemap: {SITE_URL}/sitemap.xml\n"
            f"# RSS: fiyat hareketleri akisi\n"
            f"# {SITE_URL}/rss.xml\n")


@router.get("/rss.xml", include_in_schema=False)
def rss(db: Session = Depends(get_session)) -> Response:
    """RSS 2.0: fiyat hareketleri + guncel sayfalar.

    Neden: sitede dagitim kanali yoktu. RSS, okuyucu uygulamalari ve Google
    Discover/News icin gercek bir besleme; ayrica tarayicilara "site canli"
    sinyali verir.
    """
    import datetime as _dt
    from xml.sax.saxutils import escape as _esc

    rows = queries.price_rows(db)
    last_obs = queries.last_checked(db)
    now = _dt.datetime.now(_dt.timezone.utc)
    stamp = (last_obs or now).strftime("%a, %d %b %Y %H:%M:%S +0000")

    items: list[str] = []

    def add(title: str, link: str, desc: str, pub: str) -> None:
        items.append(
            "<item>"
            f"<title>{_esc(title)}</title>"
            f"<link>{_esc(link)}</link>"
            f"<guid isPermaLink=\"true\">{_esc(link)}</guid>"
            f"<description>{_esc(desc)}</description>"
            f"<pubDate>{pub}</pubDate>"
            "</item>"
        )

    # 1) Bu hafta guncellenen en pahali/populer modeller
    for r in sorted(rows, key=_popular_key)[:12]:
        pin = price_value(r.dim("input"))[0]
        pout = price_value(r.dim("output"))[0]
        if pin is None or pout is None:
            continue
        add(
            f"{r.name} fiyatı: {pin:g} USD girdi / {pout:g} USD çıktı (1M token)",
            canonical_url(f"/modeller/{r.provider_slug}/{r.slug}"),
            f"{r.provider_name} · girdi {pin:g} USD/1M, çıktı {pout:g} USD/1M. "
            f"Kaynak: {r.source_url} · doğrulama {r.observed_at.strftime('%d.%m.%Y')}",
            stamp,
        )

    # 2) Karsilastirma sayfalari
    from .compare_pairs import comparison_pairs

    for a, b in comparison_pairs(rows)[:10]:
        slug = f"{a.slug}-vs-{b.slug}".replace("/", "-").lower()[:120]
        add(
            f"{a.name} vs {b.name} — aylık maliyet karşılaştırması",
            canonical_url(f"/karsilastir/{slug}"),
            f"100M girdi + 25M çıktı token varsayımıyla iki modelin aylık maliyeti.",
            stamp,
        )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">'
        "<channel>"
        f"<title>{_esc(SITE_NAME)} — AI API fiyat hareketleri</title>"
        f"<link>{_esc(SITE_URL)}/fiyatlar/</link>"
        "<description>AI API ve GPU fiyatları: değişimler, karşılaştırmalar ve maliyet hesaplama.</description>"
        "<language>tr</language>"
        f"<lastBuildDate>{stamp}</lastBuildDate>"
        f'<atom:link href="{_esc(SITE_URL)}/rss.xml" rel="self" type="application/rss+xml"/>'
        + "".join(items)
        + "</channel></rss>"
    )
    return Response(xml, media_type="application/rss+xml; charset=utf-8")


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap(db: Session = Depends(get_session)) -> Response:
    """sitemap.xml — yalnizca indekslenmesini istedigimiz adresler.

    Rapor 6. tur HATA-2/HATA-3/SEO-5 duzeltmeleri:
      - /hesaplayici listede eksikti (ana sayfa buraya yonlendigi icin kritik)
      - <lastmod> etiketi hic basilmiyordu
      - /en/ varyantlari sitemap'te yoktu (hreflang olsa da kendileri listelenmeli)
    """
    import datetime as _dt

    from .content.guides import GUIDES

    # Verinin son gozlem zamani: lastmod icin gercek tarih (uydurma yok).
    from ..models import GpuPrice, PriceObservation

    last_obs = db.scalar(
        sselect(sqlfunc.max(PriceObservation.observed_at)).where(
            PriceObservation.status == "approved"
        )
    )
    lastmod = (last_obs.date().isoformat() if last_obs else _dt.date.today().isoformat())

    # DIKKAT: kok adres "/" sitemap'e GIRMEZ. Cloudflare Pages'te "/" 301 ile
    # /hesaplayici/ adresine gidiyor; sitemap'te yonlendiren adres bulunmamali.
    urls: list[str] = [
        "/hesaplayici", "/hesaplayici/ses-maliyeti", "/fiyatlar", "/karsilastir", "/token-sayaci",
        "/danismanlik", "/gpu-maliyetleri", "/rehber", "/hakkinda",
        "/api-dokumantasyon", "/gizlilik", "/kullanim-kosullari", "/iletisim", "/duzeltmeler",
        "/turkce-token-maliyeti", "/degisiklikler",
    ]
    urls += [f"/rehber/{g.slug}" for g in GUIDES]

    # Ingilizce varyantlar (statik export /en/ altina uretiyor)
    # Yalnizca GERCEKTEN var olan ve indekslenebilir Ingilizce sayfalar.
    # /en/uyari bilincli olarak noindex (form sayfasi) -> sitemap'e girmez.
    urls += [
        "/en/fiyatlar", "/en/hesaplayici", "/en/hesaplayici/ses-maliyeti", "/en/karsilastir",
        "/en/token-sayaci", "/en/gpu-maliyetleri", "/en/hakkinda",
        "/try/fiyatlar", "/try/gpu-maliyetleri", "/en/try/fiyatlar", "/en/try/gpu-maliyetleri",
    ]
    _all_price_rows = queries.price_rows(db)
    _priced_providers = {
        r.provider_slug for r in _all_price_rows
        if r.has_tokens and not r.is_alias
    }
    for _p in queries.providers(db):
        if _p.slug in _priced_providers:
            urls.append(f"/saglayici/{_p.slug}")
            urls.append(f"/en/saglayici/{_p.slug}")

    # MODEL SAYFALARI — 28.11.2026'da genisletildi.
    #
    # ONCE: yalnizca is_indexable() ~60 sayfa. Digerleri hem sitemap disi hem noindex.
    # Search Console "noindex etiketi tarafindan haric tutuldu - 100 sayfa" dedi.
    # Bu sayfalar artik bos degil: aylik maliyet tablosu, fiyat siralamasi,
    # onbellek tasarrufu iceriyorlar (~520 kelime).
    #
    # YENI: token fiyati olan her model (alias haric) sitemap'e girer.
    # Ust sinir 500: tek sitemap dosyasi siniri 50.000 ama tarama butcesi icin
    # makul bir tavana oturtuyoruz.
    # Yalnizca AKTIF ve GERCEK saglayicilar. Test/sentetik kayitlar
    # (or. "testprov") sitemap'e girmemeli: model sayfalari 404 donuyor ve
    # Google "sitemap'teki URL 404" diye isaretliyor.
    active_slugs = {p.slug for p in queries.providers(db)}

    # SLUG BAZINDA fiyat kontrolu: ayni modelin fiyatsiz + fiyatli varyanti olabilir
    # (kimi-k3 fiyatsiz, kimi-k3 batch fiyatli). Sayfa tek; indekslenebilirligi
    # SLUG'un herhangi bir varyantinda fiyat olmasina bagli (routes.model_page ile ayni).
    slug_has_price: dict[str, bool] = {}
    for row in _all_price_rows:
        if row.is_alias or row.provider_slug not in active_slugs:
            continue
        key = f"/modeller/{row.provider_slug}/{row.slug}"
        priced = row.dim("input") is not None and row.dim("output") is not None
        slug_has_price[key] = slug_has_price.get(key, False) or priced

    for path, priced in slug_has_price.items():
        if not priced:
            continue          # fiyati yok -> indekslenecek icerik yok
        urls.append(path)
        if len([u for u in urls if u.startswith("/modeller/")]) >= 500:
            break

    body = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for path in urls:
        body.append(
            f"<url><loc>{canonical_url(path)}</loc>"
            f"<lastmod>{lastmod}</lastmod><changefreq>daily</changefreq></url>"
        )

    # GPU ailesi sayfalari (rapor 4. tur bolum 4)
    fams = sorted({p.gpu_family for p in db.query(GpuPrice).filter(GpuPrice.status == "approved").all()})
    # Tum GPU aileleri: her biri ozgun baslikli, indekslenebilir sayfa.
    for fam in fams:
        slug = fam.lower().replace(" ", "-")
        body.append(
            f"<url><loc>{canonical_url(f'/gpu/{slug}')}</loc>"
            f"<lastmod>{lastmod}</lastmod><changefreq>daily</changefreq></url>"
        )

    # Programatik karsilastirma sayfalari — export_static.py ile AYNI kaynak.
    # ONEMLI: burada ayri bir "ilk 8 modelin kombinasyonu" mantigi vardi; export
    # 60 cift uretirken sitemap 21 gosteriyordu. Artik tek kaynak kullanilir.
    from .compare_pairs import comparison_pairs as _cmp_pairs

    for _a, _b in _cmp_pairs(queries.price_rows(db)):
        _slug = f"{_a.slug}-vs-{_b.slug}".replace("/", "-").lower()[:120]
        body.append(
            f"<url><loc>{canonical_url(f'/karsilastir/{_slug}')}</loc>"
            f"<lastmod>{lastmod}</lastmod><changefreq>weekly</changefreq></url>"
        )
        # Ingilizce karsiligi da gercekten uretiliyor (export_static.py) -> listelenmeli.
        body.append(
            f"<url><loc>{canonical_url(f'/en/karsilastir/{_slug}')}</loc>"
            f"<lastmod>{lastmod}</lastmod><changefreq>weekly</changefreq></url>"
        )

    body.append("</urlset>")
    return Response("\n".join(body), media_type="application/xml")


@router.get("/danismanlik", response_class=HTMLResponse, include_in_schema=False)
def consulting_page(request: Request, db: Session = Depends(get_session)):
    """B2B maliyet denetimi hizmet sayfasi (rapor 5. tur P2-1)."""
    ctx = base_context(db, request, nav="danismanlik")
    ctx["canonical"] = canonical_url("/danismanlik")
    return TEMPLATES.TemplateResponse(request, "danismanlik.html", ctx)


@router.get("/api/v1/model-options", include_in_schema=False)
def model_options_json(db: Session = Depends(get_session)) -> list[dict]:
    """Tam model listesi (kucuk JSON, onbelleklenebilir). Tarayici secimleri icin."""
    return _model_options(queries.price_rows(db))
