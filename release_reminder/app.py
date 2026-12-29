import asyncio, json, os, re, uuid
from datetime import date, datetime, timedelta
from html import escape, unescape
from urllib.parse import unquote, urljoin, urlparse
import aiohttp
from aiohttp import web

DB = "/data/items.json"
HOSTS = re.compile(r"(^|\.)(amazon\.(de|com|co\.uk|fr|it|es|nl)|amzn\.(eu|to))$")
MONTHS = "januar februar märz april mai juni juli august september oktober november dezember".split()
API = "http://supervisor/core/api"

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default

items = load(DB, [])
service = load("/data/options.json", {}).get("notify_service", "").strip()
status = ""

def save():
    with open(DB + ".tmp", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)
    os.replace(DB + ".tmp", DB)

def allowed(url):
    p = urlparse(url)
    return p.scheme == "https" and bool(HOSTS.search(p.hostname or ""))

def find_date(page):
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", page)))
    m = re.search(r"(?:erscheint am|Erscheinungstermin)\W{0,5}(\d{1,2})\.\s?(\w+|\d{1,2}\.)\s?(\d{4})", text, re.I)
    if not m:
        return ""
    d, mon, y = m.groups()
    try:
        mon = mon.rstrip(".")
        n = int(mon) if mon.isdigit() else MONTHS.index(mon.lower()) + 1
        return date(int(y), n, int(d)).isoformat()
    except ValueError:
        return ""

async def lookup(url):
    """Titel und Datum, so gut Amazon es zulässt."""
    title, day = "", ""
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0", "Accept-Language": "de-DE,de;q=0.9"}
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as s:
            for _ in range(5):
                if not allowed(url):
                    break
                async with s.get(url, allow_redirects=False) as r:
                    if r.status in (301, 302, 303, 307, 308):
                        url = urljoin(url, r.headers["Location"])
                        continue
                    page = await r.text(errors="ignore")
                    m = re.search(r'id="productTitle"[^>]*>(.*?)</span>', page, re.S)
                    title = unescape(m.group(1)).strip() if m else ""
                    day = find_date(page)
                    break
    except Exception as e:
        print("Abruf fehlgeschlagen:", e)
    if not title:
        m = re.search(r"/([^/]+)/dp/", unquote(urlparse(url).path))
        title = m.group(1).replace("-", " ") if m else "Unbenannter Film"
    return title, day

async def ha(path, data):
    headers = {"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}"}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as s:
        async with s.post(API + path, json=data) as r:
            r.raise_for_status()

async def notify(item):
    d = date.fromisoformat(item["date"]).strftime("%d.%m.%Y")
    if service:
        msg = {"title": "Release-Wecker", "message": f"{item['title']} erscheint am {d}"}
        if item["url"]:
            msg["data"] = {"url": item["url"], "url_title": "Bei Amazon ansehen"}
        await ha("/services/" + service.replace(".", "/", 1), msg)
    await ha("/events/release_reminder", {k: item[k] for k in ("title", "date", "url")})

async def scheduler():
    global status
    while True:
        for item in list(items):
            if item["sent"] or not item["date"]:
                continue
            due = datetime.fromisoformat(f"{item['date']}T{item['time']}") - timedelta(days=item["before"])
            if datetime.now() >= due:
                try:
                    await notify(item)
                    item["sent"] = True
                    save()
                except Exception as e:
                    status = f"Senden fehlgeschlagen: {e}. Neuer Versuch in 1 Minute."
                    print(status)
        await asyncio.sleep(60)

CSS = """:root{color-scheme:light dark;--bg:#eef1f6;--card:#fff;--ink:#17213a;--blue:#1859c9;--line:#c8d0de}
@media(prefers-color-scheme:dark){:root{--bg:#10172a;--card:#1a2440;--ink:#e8edf8;--blue:#6ea2ff;--line:#35436a}}
body{font:16px system-ui,sans-serif;background:var(--bg);color:var(--ink);max-width:40rem;margin:auto;padding:1rem}
input,button{font:inherit;padding:.5rem;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);box-sizing:border-box}
input{width:100%;margin:.2rem 0 .6rem}button{background:var(--blue);color:var(--card);border:0;margin-right:.4rem}
article{display:flex;background:var(--card);border-radius:10px;margin:1rem 0}
.days{width:6rem;flex:none;text-align:center;padding:1rem .3rem;border-right:2px dashed var(--line);color:var(--blue)}
.days b{display:block;font-size:2rem}.body{flex:1;padding:1rem;min-width:0}a{color:var(--blue)}"""

def fields(i):
    return f"""<label>Filmtitel<input name=title value="{escape(i.get('title', ''))}"></label>
<label>Erscheinungsdatum<input type=date name=date value="{i.get('date', '')}"></label>
<label>Uhrzeit<input type=time name=time value="{i.get('time', '09:00')}" required></label>
<label>Tage vorher erinnern<input type=number name=before min=0 max=365 value="{i.get('before', 0)}" required></label>"""

async def index(_):
    cards = ""
    for i in sorted(items, key=lambda x: x["date"] or "9999"):
        n = (date.fromisoformat(i["date"]) - date.today()).days if i["date"] else None
        big = "<b>?</b>Datum fehlt" if n is None else f"<b>{n}</b>Tage" if n >= 0 else "<b>✓</b>erschienen"
        link = f'<a href="{escape(i["url"])}" target=_blank rel=noreferrer>Amazon öffnen</a>' if i["url"] else ""
        cards += f"""<article><div class=days>{big}</div><div class=body><strong>{escape(i['title'])}</strong><br>
{'Erinnerung gesendet' if i['sent'] else escape(i['date'] or 'Bitte Datum eintragen')} {link}
<details{'' if i['date'] else ' open'}><summary>Bearbeiten</summary><form method=post action=edit>
<input type=hidden name=id value={i['id']}>{fields(i)}<button>Speichern</button><button name=delete value=1>Löschen</button></form></details></div></article>"""
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang=de><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Release-Wecker</title><style>{CSS}</style>
<h1>Release-Wecker</h1><p role=status>{escape(status)}</p>
<form method=post action=add><label>Amazon-Link<input type=url name=url required></label>
<p>Titel und Datum dürfen leer bleiben, dann wird bei Amazon nachgesehen.</p>{fields({})}<button>Film hinzufügen</button></form>
{cards or '<p>Noch keine Filme. Füge oben den ersten Link ein.</p>'}
<form method=post action=test><button>Test senden</button></form></html>""")

def values(f):
    day = f.get("date", "")
    if day:
        date.fromisoformat(day)
    datetime.strptime(f["time"][:5], "%H:%M")
    return {"title": f.get("title", "").strip(), "date": day, "time": f["time"][:5], "before": max(0, min(365, int(f["before"])))}

async def add(req):
    global status
    f = await req.post()
    url, v = f["url"].strip(), values(f)
    if not allowed(url):
        status = "Bitte einen https-Link von Amazon einfügen."
    else:
        if not v["title"] or not v["date"]:
            title, day = await lookup(url)
            v["title"], v["date"] = v["title"] or title, v["date"] or day
        items.append({"id": uuid.uuid4().hex, "url": url, "sent": False, **v})
        save()
        status = "Film hinzugefügt. Bitte Titel und Datum prüfen."
    raise web.HTTPSeeOther("./")

async def edit(req):
    global status
    f = await req.post()
    for i in list(items):
        if i["id"] == f["id"]:
            if f.get("delete"):
                items.remove(i)
            else:
                v = values(f)
                if any(v[k] != i[k] for k in ("date", "time", "before")):
                    i["sent"] = False
                i.update(v)
            save()
    status = ""
    raise web.HTTPSeeOther("./")

async def test(_):
    global status
    try:
        await notify({"title": "Testfilm", "date": date.today().isoformat(), "url": ""})
        status = "Test gesendet."
    except Exception as e:
        status = f"Test fehlgeschlagen: {e}. Prüfe notify_service."
    raise web.HTTPSeeOther("./")

@web.middleware
async def ingress_only(req, handler):
    if req.remote != "172.30.32.2":
        raise web.HTTPForbidden()
    return await handler(req)

async def start(app):
    app["task"] = asyncio.create_task(scheduler())

app = web.Application(middlewares=[ingress_only])
app.add_routes([web.get("/", index), web.post("/add", add), web.post("/edit", edit), web.post("/test", test)])
app.on_startup.append(start)
web.run_app(app, port=8099)
