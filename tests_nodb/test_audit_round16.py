"""16. tur: 26.12.2026 Search Console CSV derin denetim regresyon testleri.

Kapatilan kok nedenler:
  1. compare_pairs.py: Anthropic 16 modele cikinca chats[:12] tamami Anthropic
     olup otomatik capraz-saglayici ciftlerin tamami dusuyordu (24 canli 404).
  2. base.html: <form method="get" action="{{ path }}"> 579 sayfada egik cizgisiz
     action uretiyordu; href="/fiyatlar#filtreler" ve brand href="/" 301/308
     yonlendirme zinciri uretiyordu.
  3. gpu.html: form action egik cizgisizdi.
  4. hreflang: /gpu/<slug>/, /karsilastir/<slug>/, /en/karsilastir/<slug>/ ve
     /try/ varyantlari yanlis/eksik hreflang tasiyordu; /en/ sayfalari TR
     menuye baglaniyor ve WebSite JSON-LD inLanguage='tr-TR' sabit kaliyordu.
  5. sitemap.xml: tum URL'lere ayni gunluk <lastmod> basiliyordu.
  6. _redirects: emekli /modeller/, deepseek-flash-latest ve 18 eski Claude
     karsilastirma adresi 404 yerine 301 dondurmeli.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

DIST = ROOT / "dist"
TPL = ROOT / "backend" / "app" / "web" / "templates"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_comparison_pairs_balances_providers():
    """Tek saglayici 12+ modele ulassa da capraz-saglayici cift uretilmeli."""
    from app.web.compare_pairs import PREFERRED_PAIRS, comparison_pairs

    rows = []
    for i in range(15):
        rows.append(SimpleNamespace(provider_slug="anthropic", slug=f"claude-test-{i:02d}", name=f"claude-test-{i:02d}"))
    for i in range(4):
        rows.append(SimpleNamespace(provider_slug="openai", slug=f"gpt-test-{i:02d}", name=f"gpt-test-{i:02d}"))
    for i in range(3):
        rows.append(SimpleNamespace(provider_slug="gemini", slug=f"gemini-test-{i:02d}", name=f"gemini-test-{i:02d}"))
    for i in range(2):
        rows.append(SimpleNamespace(provider_slug="deepseek", slug=f"deepseek-test-{i:02d}", name=f"deepseek-test-{i:02d}"))

    pairs = comparison_pairs(rows, is_indexable=lambda r: True)
    assert len(pairs) > 20, f"capraz saglayici cift uretilmedi: {len(pairs)}"
    assert all(a.provider_slug != b.provider_slug for a, b in pairs)
    # Bilinen 5 Dec 21-22 EN cifti korunmali
    pref_set = set(PREFERRED_PAIRS)
    for pair in (
        ("gpt-6-2-sol", "claude-sonnet-4.6"),
        ("gpt-6-luna", "claude-opus-5"),
        ("gpt-6-1-terra", "claude-opus-4.8"),
        ("gpt-6-2-astra", "claude-opus-4.7"),
        ("gpt-6-2-astra", "claude-fable-5"),
    ):
        assert pair in pref_set


def test_base_template_no_dead_pref_form_or_noslash_links():
    src = _read(TPL / "base.html")
    assert 'action="{{ path }}"' not in src
    assert 'href="/fiyatlar#filtreler"' not in src
    assert 'href="{{ ep }}/fiyatlar/#filtreler"' in src
    assert 'class="brand" href="{{ ep }}/hesaplayici/"' in src
    assert "'en-US' if lang == 'en' else 'tr-TR'" in src


def test_gpu_template_form_action_trailing_slash():
    src = _read(TPL / "gpu.html")
    assert 'action="/gpu-maliyetleri/"' in src


def test_hreflang_pairs_respect_currency():
    from app.web.render import _hreflang_pairs

    pairs = _hreflang_pairs("/fiyatlar", "tr", "TRY")
    by_lang = {p["lang"]: p["url"] for p in pairs}
    assert by_lang["tr"].endswith("/try/fiyatlar/")
    assert by_lang["en"].endswith("/en/try/fiyatlar/")
    assert by_lang["x-default"].endswith("/try/fiyatlar/")


@pytest.mark.skipif(not DIST.exists(), reason="dist/ yok")
def test_dist_no_noslash_form_actions_or_hash_links():
    bad_forms = []
    bad_hashes = []
    for p in DIST.rglob("*.html"):
        txt = _read(p)
        for m in re.finditer(r'<form[^>]*method="get"[^>]*action="(/[^"]+)"|<form[^>]*action="(/[^"]+)"[^>]*method="get"', txt, re.I):
            act = m.group(1) or m.group(2)
            if not act.endswith("/") and not act.startswith("/api/"):
                bad_forms.append((p.relative_to(DIST).as_posix(), act))
        for m in re.finditer(r'href="(/[^"#?]+)#[^"]*"', txt):
            path = m.group(1)
            if path != "/" and not path.endswith("/") and not path.startswith(("/static/", "/api/")):
                bad_hashes.append((p.relative_to(DIST).as_posix(), m.group(0)))
    assert not bad_forms, f"egik cizgisiz form action: {bad_forms[:5]}"
    assert not bad_hashes, f"egik cizgisiz # link: {bad_hashes[:5]}"


@pytest.mark.skipif(not DIST.exists(), reason="dist/ yok")
def test_dist_hreflang_and_h1_integrity():
    gpu = DIST / "gpu" / "h200" / "index.html"
    if gpu.exists():
        assert 'rel="alternate" hreflang=' not in _read(gpu)

    cmp_dir = DIST / "karsilastir"
    cmp_slugs = [d.name for d in cmp_dir.iterdir() if d.is_dir() and (d / "index.html").exists()]
    assert len(cmp_slugs) > 0
    sample = cmp_slugs[0]
    tr_html = _read(cmp_dir / sample / "index.html")
    en_html = _read(DIST / "en" / "karsilastir" / sample / "index.html")
    assert f'hreflang="tr" href="https://tokenmaliyet.com/karsilastir/{sample}/"' in tr_html
    assert f'hreflang="en" href="https://tokenmaliyet.com/en/karsilastir/{sample}/"' in tr_html
    assert f'hreflang="en" href="https://tokenmaliyet.com/en/karsilastir/{sample}/"' in en_html
    assert " vs " in re.search(r"<h1[^>]*>(.*?)</h1>", tr_html, re.S).group(1)
    assert " vs " in re.search(r"<h1[^>]*>(.*?)</h1>", en_html, re.S).group(1)

    try_f = DIST / "try" / "fiyatlar" / "index.html"
    en_try_f = DIST / "en" / "try" / "fiyatlar" / "index.html"
    if try_f.exists() and en_try_f.exists():
        assert 'hreflang="tr" href="https://tokenmaliyet.com/try/fiyatlar/"' in _read(try_f)
        assert 'hreflang="en" href="https://tokenmaliyet.com/en/try/fiyatlar/"' in _read(en_try_f)


@pytest.mark.skipif(not DIST.exists(), reason="dist/ yok")
def test_dist_en_hub_language_and_sitemap_lastmod():
    en_gem = DIST / "en" / "saglayici" / "gemini" / "index.html"
    if en_gem.exists():
        txt = _read(en_gem)
        assert '"inLanguage":"en-US"' in txt
        assert 'href="/en/fiyatlar/"' in txt
        assert 'href="/en/hesaplayici/"' in txt

    sm = _read(DIST / "sitemap.xml")
    lastmods = set(re.findall(r"<lastmod>([^<]+)</lastmod>", sm))
    assert len(lastmods) > 1, f"sitemap tum URL'lerde tek lastmod: {lastmods}"

    redir = _read(DIST / "_redirects")
    assert "/modeller/       /fiyatlar/    301" in redir
    assert "deepseek-flash-latest" in redir
