"""14. tur: Search Console dogrulama hatalari (28.11.2026).

Kullanici dort hata raporu gonderdi (265 + 263 + 263 + 100 sayfa).
Kok nedenler:

  1. "Yonlendirmeli sayfa" (265): www.tokenmaliyet.com Pages'e AYRI custom domain
     olarak eklenmis, yonlendirme yok -> ayni icerik iki host'ta 200.
     Ayrica /hesaplayici?from=... gibi parametreli URL'ler indeksleniyordu.
  2. "Alternatif sayfa" (263): parametreli URL'ler + www kopyalari.
  3. "noindex" (100): model sayfalari fiyatli oldugu halde noindex kaliyordu
     (is_indexable() kurali cok dardi).
  4. 404 (7): sitemap'te test/sentetik saglayicilarin modelleri vardi.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

DIST = ROOT / "dist"
FUNCS = ROOT / "functions"
ROUTES = ROOT / "backend" / "app" / "web" / "routes.py"
EXPORT = ROOT / "scripts" / "export_static.py"


# ------------------------------------------------------------------ www
def test_middleware_redirects_www():
    """www -> apex 301 olmali; yoksa 265 'yonlendirmeli sayfa' uyarisi surer."""
    p = FUNCS / "_middleware.js"
    assert p.exists(), "functions/_middleware.js yok"
    src = p.read_text(encoding="utf-8")
    assert "www." in src
    assert "301" in src, "kalici yonlendirme degil"
    # yol ve sorgu korunmali
    assert "url.hostname" in src


def test_middleware_keeps_path_and_query():
    src = (FUNCS / "_middleware.js").read_text(encoding="utf-8")
    # URL nesnesi uzerinden yonlendirme -> path/query otomatik korunur
    assert "new URL(request.url)" in src
    assert "Response.redirect" in src


def test_preview_deploys_are_noindex():
    """*.pages.dev onizlemeleri indekslenmemeli."""
    src = (FUNCS / "_middleware.js").read_text(encoding="utf-8")
    assert "pages.dev" in src
    assert "X-Robots-Tag" in src


# ------------------------------------------------------------------ parametreli URL
def test_robots_blocks_parameterized_urls():
    """Parametreli URL'ler robots ile kapatilmali (sonsuz varyant)."""
    src = ROUTES.read_text(encoding="utf-8")
    for pat in ("/hesaplayici?*", "/karsilastir?*", "/fiyatlar?*"):
        assert f"Disallow: {pat}" in src, f"{pat} kapatilmamis"


def test_robots_blocks_page_sort_provider():
    src = ROUTES.read_text(encoding="utf-8")
    for pat in ("?page=", "?sort=", "?provider=", "?models="):
        assert f"Disallow: /*{pat}" in src, f"*{pat} kapatilmamis"


# ------------------------------------------------------------------ noindex
def test_model_page_indexes_when_priced():
    """Fiyati olan model sayfasi indekslenmeli (icerik dolu)."""
    src = ROUTES.read_text(encoding="utf-8")
    assert "has_prices = any(" in src, "varyant bazli fiyat kontrolu yok"
    assert 'ctx["noindex"] = bool(primary.is_alias) or not has_prices' in src


def test_calculator_is_always_indexable():
    """Hesaplayici her zaman indekslenebilir (parametre noindex'i kaldirildi)."""
    src = ROUTES.read_text(encoding="utf-8")
    assert "user_selected = False" in src


# ------------------------------------------------------------------ sitemap tutarliligi
def test_sitemap_filters_active_providers():
    src = ROUTES.read_text(encoding="utf-8")
    assert "active_slugs" in src, "aktif saglayici filtresi yok"


def test_sitemap_and_export_merge_by_slug():
    """Ayni slug'in fiyatsiz+fiyatli varyanti olabilir; karar slug bazinda."""
    routes = ROUTES.read_text(encoding="utf-8")
    export = EXPORT.read_text(encoding="utf-8")
    assert "slug_has_price" in routes, "sitemap slug bazinda degil"
    assert "by_slug" in export, "export slug bazinda degil"


@pytest.mark.skipif(not DIST.exists(), reason="dist/ yok")
def test_no_noindex_page_in_sitemap():
    """sitemap'teki hicbir sayfa noindex olmamali."""
    sm = (DIST / "sitemap.xml").read_text(encoding="utf-8")
    locs = re.findall(r"<loc>([^<]+)</loc>", sm)
    assert len(locs) > 400, f"sitemap cok kucuk: {len(locs)}"
    bad = []
    for u in locs:
        rel = u.replace("https://tokenmaliyet.com", "").strip("/")
        p = DIST / rel / "index.html"
        if not p.exists():
            bad.append(("yok", rel))
        elif re.search(r'content="noindex', p.read_text(encoding="utf-8", errors="ignore")):
            bad.append(("noindex", rel))
    assert not bad, f"sitemap tutarsiz: {bad[:5]}"


@pytest.mark.skipif(not DIST.exists(), reason="dist/ yok")
def test_most_model_pages_are_indexable():
    """Model sayfalarinin buyuk cogunlugu indekslenebilir olmali."""
    total = noindex = 0
    for p in (DIST / "modeller").rglob("index.html"):
        total += 1
        if re.search(r'content="noindex', p.read_text(encoding="utf-8", errors="ignore")):
            noindex += 1
    assert total > 100, f"model sayfasi az: {total}"
    ratio = (total - noindex) / total
    assert ratio > 0.9, f"indekslenebilir oran dusuk: {ratio:.0%} ({noindex}/{total} noindex)"


def test_robots_does_not_block_latest_models_in_sitemap():
    """Gercek -latest modelleri sitemap'teyken robots ile engellenmemeli."""
    src = ROUTES.read_text(encoding="utf-8")
    assert "Disallow: /modeller/*latest" not in src


def test_try_variants_in_sitemap():
    """Indekslenebilir /try/ sayfalari sitemap'te olmali."""
    src = ROUTES.read_text(encoding="utf-8")
    for p in ("/try/fiyatlar", "/try/gpu-maliyetleri", "/en/try/fiyatlar", "/en/try/gpu-maliyetleri"):
        assert f'"{p}"' in src


def test_middleware_www_root_single_hop():
    src = (FUNCS / "_middleware.js").read_text(encoding="utf-8")
    assert 'url.pathname === "/"' in src
    assert '"/hesaplayici/"' in src

