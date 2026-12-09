"""Supabase'den eksik/dusmus modelleri ve GPU fiyatlarini gecici Postgres'e geri yukler.

Neden gerekli (09.12.2026 Search Console 404 cozumu):
  GitHub Actions her 6 saatte bir bos gecici Postgres baslatir. Bir saglayici
  veya pazaryeri tek bir taramada model ya da GPU ilanini dondurmezse o URL
  statik ciktidan silinir ve Googlebot'a 404 doner (29 canli 404 hatasi).

  Bu betik bot.py'den hemen sonra calisir: o gunku taramada bulunmayan ancak
  Supabase'de onayli gecmisi olan kayitlari ORIJINAL observed_at tarihiyle
  geri yukler. Boylece hem uydurma veri eklenmez hem URL'ler 404'e dusmez.
"""
from __future__ import annotations

import hashlib
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    DataSource,
    GpuPrice,
    GpuProvider,
    Model,
    PriceObservation,
    Provider,
)

# Yalnizca aktif saglayicilar geri yuklenir; test/sentetik kayitlar dislanir.
ALLOWED_PROVIDERS = {"openai", "anthropic", "gemini", "deepseek", "openrouter"}
GPU_SITE_MAP = {
    "runpod": ("https://www.runpod.io", "cloud"),
    "hyperstack": ("https://www.hyperstack.cloud", "cloud"),
    "datacrunch": ("https://datacrunch.io", "cloud"),
    "lambda": ("https://lambda.ai", "cloud"),
    "vastai": ("https://vast.ai", "marketplace"),
}


def dsn_from_env() -> str:
    url = os.getenv("SUPABASE_DB_URL", "").strip()
    if url:
        return url
    pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
    ref = os.getenv("SUPABASE_PROJECT_REF", "").strip()
    if not pw or not ref:
        return ""
    return (
        f"postgresql://postgres.{ref}:{pw}"
        f"@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )


def main() -> int:
    dsn = dsn_from_env()
    if not dsn:
        print("Supabase yapilandirilmamis, geri yukleme atlandi")
        return 0
    try:
        import psycopg
    except ImportError:
        print("psycopg yok")
        return 1

    with psycopg.connect(dsn, connect_timeout=30) as sconn, sconn.cursor() as scur:
        scur.execute(
            """
            select distinct on (pr.slug, m.canonical_id, po.price_dimension,
                                coalesce(po.peak_period, ''), coalesce(po.tier_label, ''))
              pr.slug, pr.name, pr.website, pr.pricing_url,
              m.canonical_id, m.display_name,
              po.price_dimension, po.amount, po.currency, po.billing_unit,
              po.tier_label, po.peak_period, po.observed_at
            from price_observations po
            join models m on m.id = po.model_id
            join providers pr on pr.id = m.provider_id
            where po.status = 'approved'
              and po.observed_at > now() - interval '60 days'
            order by pr.slug, m.canonical_id, po.price_dimension,
                     coalesce(po.peak_period, ''), coalesce(po.tier_label, ''),
                     po.observed_at desc
            """
        )
        token_hist = scur.fetchall()

        scur.execute(
            """
            select distinct on (gp.slug, g.gpu_model, g.price_kind)
              gp.slug, gp.name, gp.pricing_url,
              g.gpu_model, g.gpu_family, g.vram_gb,
              g.price_per_hour, g.price_kind, g.min_lease_hours, g.observed_at
            from gpu_prices g
            join gpu_providers gp on gp.id = g.provider_id
            where g.status = 'approved'
              and g.observed_at > now() - interval '60 days'
            order by gp.slug, g.gpu_model, g.price_kind, g.observed_at desc
            """
        )
        gpu_hist = scur.fetchall()

    restored_tokens = 0
    restored_gpus = 0
    with SessionLocal() as db:
        prov_by_slug = {p.slug: p for p in db.scalars(select(Provider)).all()}
        src_by_prov = {
            s.provider_id: s
            for s in db.scalars(select(DataSource).order_by(DataSource.id)).all()
        }
        existing_models = {
            (prov.slug, m.canonical_id): m
            for m, prov in db.execute(select(Model, Provider).join(Provider)).all()
        }
        existing_obs = {
            (obs.model_id, obs.price_dimension, obs.peak_period or "", obs.tier_label or "")
            for obs in db.scalars(
                select(PriceObservation).where(PriceObservation.status == "approved")
            ).all()
        }
        existing_hashes = set(db.scalars(select(PriceObservation.content_hash)).all())

        for (
            pslug, pname, pweb, ppurl,
            cid, dname,
            dim, amt, cur_code, bunit,
            tier, peak, obs_at,
        ) in token_hist:
            if pslug not in ALLOWED_PROVIDERS:
                continue
            prov = prov_by_slug.get(pslug)
            if not prov:
                continue
            src = src_by_prov.get(prov.id)
            if not src:
                continue

            model = existing_models.get((pslug, cid))
            if model is None:
                model = Model(
                    provider_id=prov.id,
                    canonical_id=cid,
                    display_name=dname or cid,
                )
                db.add(model)
                db.flush()
                existing_models[(pslug, cid)] = model

            key = (model.id, dim, peak or "", tier or "")
            if key in existing_obs:
                continue

            raw_sig = f"hydrate|{pslug}|{cid}|{dim}|{peak or ''}|{tier or ''}|{amt}|{obs_at.isoformat()}"
            chash = hashlib.sha256(raw_sig.encode()).hexdigest()
            if chash in existing_hashes:
                continue
            existing_hashes.add(chash)
            existing_obs.add(key)

            factor = Decimal("1")
            if bunit == "USD/1K_tokens":
                factor = Decimal("1000")
            elif bunit == "USD/token":
                factor = Decimal("1000000")
            norm_1m = (Decimal(str(amt)) * factor) if cur_code == "USD" and "token" in bunit else None

            db.add(
                PriceObservation(
                    model_id=model.id,
                    source_id=src.id,
                    price_dimension=dim,
                    amount=Decimal(str(amt)),
                    currency=cur_code,
                    billing_unit=bunit,
                    normalized_usd_per_1m=norm_1m,
                    tier_label=tier,
                    peak_period=peak,
                    observed_at=obs_at,
                    status="approved",
                    content_hash=chash,
                    approved_at=obs_at,
                    approved_by="supabase-hydrate",
                )
            )
            restored_tokens += 1

        gp_by_slug = {gp.slug: gp for gp in db.scalars(select(GpuProvider)).all()}
        existing_gpus = {
            (gp.slug, g.gpu_model, g.price_kind)
            for g, gp in db.execute(select(GpuPrice, GpuProvider).join(GpuProvider)).all()
        }
        existing_gpu_hashes = set(db.scalars(select(GpuPrice.content_hash)).all())

        for (
            gslug, gname, gpurl,
            gmodel, gfam, vram,
            pph, pkind, min_lh, obs_at,
        ) in gpu_hist:
            gp = gp_by_slug.get(gslug)
            if gp is None:
                site, kind = GPU_SITE_MAP.get(gslug, ("https://tokenmaliyet.com", "cloud"))
                gp = GpuProvider(
                    slug=gslug,
                    name=gname or gslug,
                    website=site,
                    pricing_url=gpurl or site,
                    kind=kind,
                )
                db.add(gp)
                db.flush()
                gp_by_slug[gslug] = gp

            if (gslug, gmodel, pkind) in existing_gpus:
                continue
            ghash = hashlib.sha256(
                f"hydrate-gpu|{gslug}|{gmodel}|{pkind}|{pph}|{obs_at.isoformat()}".encode()
            ).hexdigest()
            if ghash in existing_gpu_hashes:
                continue
            existing_gpu_hashes.add(ghash)
            existing_gpus.add((gslug, gmodel, pkind))

            db.add(
                GpuPrice(
                    provider_id=gp.id,
                    gpu_model=gmodel,
                    gpu_family=gfam,
                    vram_gb=vram,
                    gpu_count=1,
                    price_per_hour=Decimal(str(pph)),
                    currency="USD",
                    price_kind=pkind,
                    min_lease_hours=Decimal(str(min_lh)) if min_lh is not None else None,
                    source_url=gp.pricing_url,
                    observed_at=obs_at,
                    status="approved",
                    content_hash=ghash,
                    notes="Supabase arsivinden geri yuklendi",
                )
            )
            restored_gpus += 1

        db.commit()

    print(f"Supabase geri yukleme tamam: +{restored_tokens} token, +{restored_gpus} GPU satiri")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
