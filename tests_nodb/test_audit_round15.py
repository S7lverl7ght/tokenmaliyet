"""15. tur: 09.12.2026 canli Search Console & UI/UX denetim regresyon testleri.

Kapatilan kok nedenler:
  1. Kalici veri geri yukleme (hydrate_supabase + push_supabase GPU): 29 canli 404.
  2. Parametreli robots engelleri (#from=, #models=, #topic= + /saglayici/<slug>/).
  3. Trailing slash JS & HTML link tutarliligi (prices.html JS).
  4. Dataset 'license' eksigi + GPU alt sayfalarinin kendi JSON-LD verisini almasi.
  5. Rehber Article ISO-8601 tarihleri + derinlestirilmis icerik.
  6. /token-sayaci/ ReferenceError (var L kapsam disi hatasi).
  7. /hesaplayici/ses-maliyeti/ form yenileme, cift ₺, ham &rsquo; ve query/hash okuma.
  8. 1123px baslikta 'Maliyet denetimi' / 'USD / TRY' cakismasi (1200px kirilim).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

TPL = ROOT / "backend" / "app" / "web" / "templates"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# 1) Kalici Supabase geri yukleme & GPU push
def test_hydrate_supabase_script_and_workflow():
    s = read(ROOT / "scripts" / "hydrate_supabase.py")
    assert "price_observations" in s
    assert "gpu_prices" in s
    wf = read(ROOT / ".github" / "workflows" / "refresh.yml")
    assert "hydrate_supabase.py" in wf
    assert wf.index("hydrate_supabase.py") < wf.index("export_static.py")
    push = read(ROOT / "scripts" / "push_supabase.py")
    assert "gpu_prices" in push


# 2) Parametreli robots engelleri ve saglayici hub sayfalari
def test_provider_hub_routes_and_template_exist():
    assert (TPL / "provider.html").exists()
    routes = read(ROOT / "backend" / "app" / "web" / "routes.py")
    assert '@router.get("/saglayici/{provider_slug}"' in routes
    assert '"/saglayici/{_p.slug}"' in routes
    export = read(ROOT / "scripts" / "export_static.py")
    assert '"/saglayici/' in export


def test_internal_links_avoid_robots_disallowed_params():
    model = read(TPL / "model.html")
    assert 'href="/fiyatlar?provider=' not in model
    assert 'href="/hesaplayici?from=' not in model
    assert 'href="/karsilastir?models=' not in model
    assert '/saglayici/{{ primary.provider_slug }}/' in model
    assert '/hesaplayici/#from=' in model

    dan = read(TPL / "danismanlik.html")
    assert 'href="/iletisim?topic=' not in dan
    assert '/iletisim/#topic=danismanlik' in dan

    calc = read(TPL / "calculator.html")
    assert 'href="/hesaplayici?in=' not in calc


# 3) prices.html JS trailing slash
def test_prices_js_links_have_trailing_slash():
    p = read(TPL / "prices.html")
    assert '"/modeller/" + m.p + "/" + m.s + "/"' in p


# 4) GPU Dataset license & JSON-LD
def test_gpu_dataset_has_license_and_breadcrumb():
    gpu = read(TPL / "gpu.html")
    assert '"license":"https://creativecommons.org/licenses/by/4.0/"' in gpu
    assert '"@type":"BreadcrumbList"' in gpu
    export = read(ROOT / "scripts" / "export_static.py")
    assert "https://tokenmaliyet.com/gpu/{slug}/" in export


# 5) Article ISO-8601 dates in Guide
def test_guides_use_iso_dates_in_article_schema():
    from app.web.content.guides import GUIDES

    for g in GUIDES:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", g.published_iso)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", g.updated_iso)
    gb = read(TPL / "guide_base.html")
    assert "guide.published_iso|tojson" in gb
    assert "guide.updated_iso|tojson" in gb
    assert '"@type":"BreadcrumbList"' in gb


# 6) token_sayaci.html ReferenceError: L is not defined
def test_token_counter_L_defined_at_iife_scope():
    tc = read(TPL / "token_sayaci.html")
    i_l = tc.index("var L = {")
    i_est = tc.index("function estimateTokens(")
    assert i_l < i_est, "var L estimateTokens disina (ust kapsama) tasinmali"
    assert '"@type":"FAQPage"' in tc


# 7) ses_maliyeti.html & base.html form bugs
def test_media_cost_fixes_client_handling_currency_and_entity():
    m = read(TPL / "ses_maliyeti.html")
    assert 'data-client-handled="true"' in m
    assert "&rsquo;" not in m, "Jinja icinde ham &rsquo; kacisi kalmamali"
    assert "</span>{% if fx_rate %} ₺" not in m, "cift ₺ hatasi geri gelmemeli"
    assert "initMediaFromUrl" in m
    b = read(TPL / "base.html")
    assert 'data-client-handled' in b
    assert '"topic","grup","miktar"' in b


# 8) Header overlap & select arrow CSS fixes
def test_header_breakpoint_prevents_overlap():
    css = read(ROOT / "backend" / "app" / "web" / "static" / "app.css")
    assert "@media (max-width:1200px)" in css
    assert "-webkit-appearance:none" in css


# 9) RSS noindex header (while keeping /api/v1/* index-allowed per round 11)
def test_rss_has_noindex_header():
    export = read(ROOT / "scripts" / "export_static.py")
    i = export.index('"/rss.xml"')
    assert "noindex" in export[i:i + 120].lower()
