"""Titelsuche: TMDB (Filme, Serien), RAWG (Spiele), Wikidata (Rest)."""
import asyncio
from datetime import date
from urllib.parse import quote
import aiohttp

TMDB, RAWG, WIKI = "https://api.themoviedb.org/3", "https://api.rawg.io/api", "https://www.wikidata.org/w/api.php"
# TMDB-Release-Typen
TYPES = {"Kinostart": (3, 2), "Streaming": (4,), "Film / Blu-ray": (5,)}
IMAGE_HOSTS = ("https://image.tmdb.org/", "https://media.rawg.io/", "https://commons.wikimedia.org/")

def session():
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), headers={"User-Agent": "ReleaseWecker/1.4 (Home Assistant)"})

async def get(s, url, **params):
    async with s.get(url, params=params) as r:
        if r.status != 200:
            raise RuntimeError(f"Suchdienst antwortet mit {r.status}")
        return await r.json()

async def details(s, kind, ident, cat, opt):
    """Aktueller Termin einer Quelle, leer wenn unbekannt."""
    if kind == "movie":
        data = await get(s, f"{TMDB}/movie/{ident}/release_dates", api_key=opt["tmdb_key"])
        found = sorted(d["release_date"][:10] for c in data["results"] if c["iso_3166_1"] == "DE"
                       for d in c["release_dates"] if d["type"] in TYPES.get(cat, (3,)))
        upcoming = [d for d in found if d >= date.today().isoformat()]
        return (upcoming or found[-1:] or [""])[0]
    if kind == "tv":
        data = await get(s, f"{TMDB}/tv/{ident}", api_key=opt["tmdb_key"], language="de-DE")
        return (data.get("next_episode_to_air") or {}).get("air_date") or data.get("first_air_date") or ""
    if kind == "game":
        data = await get(s, f"{RAWG}/games/{ident}", key=opt["rawg_key"])
        return "" if data.get("tba") else data.get("released") or ""
    data = await get(s, WIKI, action="wbgetentities", ids=ident, props="claims", format="json")
    return wiki_date(data["entities"][ident].get("claims", {}))

def wiki_date(claims):
    found = []
    for c in claims.get("P577", []):
        v = c["mainsnak"].get("datavalue", {}).get("value", {})
        if v.get("precision", 0) >= 11:
            found.append(v["time"][1:11])
    return max(found, default="")

async def search(query, cat, opt):
    async with session() as s:
        movie = cat in TYPES
        if (movie or cat == "Serie") and opt.get("tmdb_key"):
            kind = "movie" if movie else "tv"
            data = await get(s, f"{TMDB}/search/{kind}", api_key=opt["tmdb_key"], query=query, language="de-DE", region="DE")
            hits = data["results"][:6]
            days = await asyncio.gather(*(details(s, kind, h["id"], cat, opt) for h in hits))
            return [{"title": h.get("title") or h.get("name"), "date": d, "source": f"{kind}:{h['id']}",
                     "image": "https://image.tmdb.org/t/p/w500" + h["poster_path"] if h.get("poster_path") else "",
                     "url": f"https://www.themoviedb.org/{kind}/{h['id']}",
                     "info": (h.get("release_date") or h.get("first_air_date") or "")[:4]} for h, d in zip(hits, days)]
        if cat == "Videospiel" and opt.get("rawg_key"):
            data = await get(s, f"{RAWG}/games", key=opt["rawg_key"], search=query, page_size=6)
            return [{"title": h["name"], "date": "" if h.get("tba") else h.get("released") or "", "source": f"game:{h['id']}",
                     "image": h.get("background_image") or "", "url": f"https://rawg.io/games/{h['slug']}",
                     "info": ", ".join(p["platform"]["name"] for p in h.get("platforms") or [])} for h in data["results"]]
        data = await get(s, WIKI, action="wbsearchentities", search=query, language="de", uselang="de", limit=6, format="json")
        hits = data["search"]
        if not hits:
            return []
        full = await get(s, WIKI, action="wbgetentities", ids="|".join(h["id"] for h in hits), props="claims", format="json")
        result = []
        for h in hits:
            claims = full["entities"][h["id"]].get("claims", {})
            pic = claims.get("P18", [{}])[0].get("mainsnak", {}).get("datavalue", {}).get("value", "")
            result.append({"title": h.get("label", query), "date": wiki_date(claims), "source": f"wiki:{h['id']}",
                           "image": f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(pic)}?width=500" if pic else "",
                           "url": f"https://www.wikidata.org/wiki/{h['id']}", "info": h.get("description", "")})
        return result
