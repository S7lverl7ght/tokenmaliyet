/**
 * Pages middleware — tek giris noktasi.
 *
 * GOREV 1: www -> non-www kalici yonlendirme (301).
 *
 * NEDEN (28.11.2026, Search Console):
 *   www.tokenmaliyet.com Pages projesine AYRI bir custom domain olarak eklenmis;
 *   yonlendirme tanimli olmadigi icin ayni icerik IKI host'ta 200 donuyordu.
 *   Sonuc: "Yonlendirmeli sayfa" 265 + "Alternatif sayfa" 263 uyarisi ve
 *   tarama butcesinin yarisi www kopyalarina gitmesi.
 *   _redirects host bazli kural DESTEKLEMEZ; bu yuzden middleware kullanilir.
 *
 * GOREV 2: onizleme dagitimlarini noindex'le (arama motoruna kapali).
 *
 * Maliyet: yalnizca www isteklerinde ek is yapilir; dogru host'ta
 * (tokenmaliyet.com) fonksiyon hemen next() cagirir.
 */

const CANONICAL_HOST = "tokenmaliyet.com";

export async function onRequest(context) {
  const { request, next } = context;
  const url = new URL(request.url);

  // 1) www -> apex, yolu ve sorguyu KORUYARAK (kok yol tek adimda /hesaplayici/'ya gider)
  if (url.hostname === "www." + CANONICAL_HOST) {
    url.hostname = CANONICAL_HOST;
    url.protocol = "https:";
    url.port = "";
    if (url.pathname === "/") {
      url.pathname = "/hesaplayici/";
    }
    return Response.redirect(url.toString(), 301);
  }

  const response = await next();

  // 2) onizleme (*.pages.dev) dagitimlari indekslenmesin
  if (url.hostname.endsWith(".pages.dev")) {
    const r = new Response(response.body, response);
    r.headers.set("X-Robots-Tag", "noindex, nofollow");
    return r;
  }

  return response;
}
