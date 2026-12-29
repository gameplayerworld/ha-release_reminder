import asyncio, json, os, re, uuid
from datetime import date, datetime, timedelta
from html import escape, unescape
from urllib.parse import unquote, urljoin, urlparse
import aiohttp
from aiohttp import web
import notify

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
opt = load("/data/options.json", {})
service = opt.get("notify_service", "").strip()
IMG = "/data/img"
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
    title, day, image = "", "", ""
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
                    m = re.search(r'(?:data-old-hires="|"hiRes":"|"large":")(https://m\.media-amazon\.com/[^"]+)', page)
                    image = m.group(1) if m else ""
                    break
    except Exception as e:
        print("Abruf fehlgeschlagen:", e)
    if not title:
        m = re.search(r"/([^/]+)/dp/", unquote(urlparse(url).path))
        title = m.group(1).replace("-", " ") if m else "Unbenannter Film"
    return title, day, image

async def ha(path, data):
    headers = {"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}"}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as s:
        async with s.post(API + path, json=data) as r:
            r.raise_for_status()

async def picture_data(item):
    src = item.get("image", "")
    try:
        if src.startswith("img/"):
            with open(f"{IMG}/{os.path.basename(src)}", "rb") as f:
                data = f.read()
        elif src.startswith("https://m.media-amazon.com/"):
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
                async with s.get(src) as r:
                    r.raise_for_status()
                    data = await r.read()
        else:
            return None
    except Exception as e:
        print("Bild nicht ladbar:", e)
        return None
    kind = "png" if data.startswith(b"\x89PNG") else "gif" if data.startswith(b"GIF8") else "webp" if data.startswith(b"RIFF") else "jpeg"
    return data, "image/" + kind

async def deliver(item, done):
    """Sendet an alle noch offenen Kanäle; erfolgreiche stehen in done."""
    image = await picture_data(item) if opt.get("send_image", True) else None
    errors = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        for c in notify.channels(opt) + ["event"]:
            if c in done:
                continue
            try:
                if c == "event":
                    await ha("/events/release_reminder", {k: item.get(k, "") for k in ("title", "date", "url", "note")})
                else:
                    await notify.send(c, s, item, opt, image, ha)
                done.append(c)
            except Exception as e:
                # Adresse mit Token nicht in Meldungen ausgeben
                errors.append(f"{c}: {type(e).__name__ if isinstance(e, aiohttp.ClientError) else e}")
    if errors:
        raise RuntimeError("; ".join(errors))

async def publish():
    today, soon = date.today(), int(opt.get("soon_days", 30))
    films = sorted(({"titel": i["title"], "datum": i["date"], "tage": (date.fromisoformat(i["date"]) - today).days,
                     "notiz": i.get("note", ""), "link": i["url"]} for i in items if i["date"]), key=lambda x: x["datum"])
    ahead = [f for f in films if f["tage"] >= 0]
    groups = {"zukunft": (ahead, "Kommende Filme"), "bald": ([f for f in ahead if f["tage"] <= soon], "Bald erscheinende Filme"),
              "erschienen": ([f for f in films if f["tage"] < 0][::-1], "Erschienene Filme")}
    try:
        for key, (found, name) in groups.items():
            await ha(f"/states/sensor.release_wecker_{key}", {"state": len(found), "attributes": {"friendly_name": name, "icon": "mdi:movie-open", "filme": found}})
        first = ahead[0] if ahead else {}
        await ha("/states/sensor.release_wecker_naechster", {"state": first.get("titel", "keiner")[:255], "attributes": {"friendly_name": "Nächster Film", "icon": "mdi:movie-star", **first}})
        await ha("/states/binary_sensor.release_wecker_heute", {"state": "on" if any(f["tage"] == 0 for f in ahead) else "off", "attributes": {"friendly_name": "Film erscheint heute"}})
    except Exception as e:
        print("Entitäten nicht aktualisiert:", e)

async def scheduler():
    global status
    while True:
        for item in list(items):
            if item["sent"] or not item["date"]:
                continue
            due = datetime.fromisoformat(f"{item['date']}T{opt.get('reminder_time', '09:00')}") - timedelta(days=item["before"])
            if datetime.now() >= due:
                try:
                    await deliver(item, item.setdefault("done", []))
                    item["sent"] = True
                    save()
                except Exception as e:
                    status = f"Senden fehlgeschlagen: {e}. Neuer Versuch in 1 Minute."
                    print(status)
                    save()
        await publish()
        await asyncio.sleep(60)

SIZE = {"klein": 4, "mittel": 7, "gross": 10}.get(opt.get("image_size"), 7)
GRID = "display:grid;grid-template-columns:repeat(auto-fill,minmax(15rem,1fr));gap:1rem" if opt.get("layout") == "kacheln" else ""
CSS = f""":root{{color-scheme:light dark;--bg:#eef1f6;--card:#fff;--ink:#17213a;--blue:{opt.get('accent_color', '#1859c9')};--line:#c8d0de}}
@media(prefers-color-scheme:dark){{:root{{--bg:#10172a;--card:#1a2440;--ink:#e8edf8;--line:#35436a}}}}
body{{font:{opt.get('font_size', 16)}px system-ui,sans-serif;background:var(--bg);color:var(--ink);max-width:{'70rem' if GRID else '40rem'};margin:auto;padding:1rem}}
input,button{{font:inherit;padding:.5rem;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);box-sizing:border-box}}
input:not([type=checkbox]){{width:100%;margin:.2rem 0 .6rem}}input[type=color]{{height:2.6rem}}button{{background:var(--blue);color:#fff;border:0;margin-right:.4rem}}
main{{{GRID}}}article{{display:flex;flex-wrap:wrap;background:var(--card);border-radius:10px;margin:1rem 0;overflow:hidden}}
article img{{width:{SIZE}rem;object-fit:contain;align-self:flex-start}}h2{{margin:0;font-size:1.25em}}
.days{{width:5rem;flex:none;text-align:center;padding:1rem .3rem;border-right:2px dashed var(--line);color:var(--blue)}}
.days b{{display:block;font-size:2rem}}.body{{flex:1;padding:1rem;min-width:9rem}}a{{color:var(--blue)}}"""

def fields(i):
    return f"""<label>Filmtitel<input name=title value="{escape(i.get('title', ''))}"></label>
<label>Bemerkung (wird mitgesendet)<input name=note maxlength=500 value="{escape(i.get('note', ''))}"></label>
<label>Erscheinungsdatum<input type=date name=date value="{i.get('date', '')}"></label>
<label>Tage vorher erinnern<input type=number name=before min=0 max=365 value="{i.get('before', 0)}" required></label>
<label><input type=checkbox name=own value=1 {'checked' if i.get('color') else ''}> Eigene Titelfarbe</label>
<input type=color name=color aria-label=Titelfarbe value="{i.get('color') or '#d00000'}">
<label>Eigenes Bild (ersetzt das vorhandene)<input type=file name=image accept="image/*"></label>"""

def picture(i):
    src = i.get("image", "")
    return f'<img src="{escape(src)}" alt="" referrerpolicy=no-referrer>' if src else ""

def upload(f):
    field = f.get("image")
    if not hasattr(field, "file"):
        return ""
    data = field.file.read()
    for magic, ext in ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG", "png"), (b"GIF8", "gif"), (b"RIFF", "webp")):
        if data.startswith(magic):
            os.makedirs(IMG, exist_ok=True)
            name = f"{uuid.uuid4().hex}.{ext}"
            with open(f"{IMG}/{name}", "wb") as out:
                out.write(data)
            return "img/" + name
    return ""

async def img(req):
    path = f"{IMG}/{os.path.basename(req.match_info['name'])}"
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    return web.FileResponse(path)

async def index(_):
    cards = ""
    for i in sorted(items, key=lambda x: x["date"] or "9999"):
        n = (date.fromisoformat(i["date"]) - date.today()).days if i["date"] else None
        big = "<b>?</b>Datum fehlt" if n is None else f"<b>{n}</b>Tage" if n >= 0 else "<b>✓</b>erschienen"
        link = f'<a href="{escape(i["url"])}" target=_blank rel=noreferrer>Amazon öffnen</a>' if i["url"] else ""
        cards += f"""<article><div class=days>{big}</div>{picture(i)}<div class=body><h2 style="color:{i.get('color') or opt.get('title_color', '#17213a') if i.get('color') or opt.get('title_color') else 'inherit'}">{escape(i['title'])}</h2>
{'Erinnerung gesendet' if i['sent'] else escape(i['date'] or 'Bitte Datum eintragen')} {link}
<details{'' if i['date'] else ' open'}><summary>Bearbeiten</summary><form method=post action=edit enctype=multipart/form-data>
<input type=hidden name=id value={i['id']}>{fields(i)}<button>Speichern</button><button name=delete value=1>Löschen</button></form></details></div></article>"""
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang=de><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Release-Wecker</title><style>{CSS}</style>
<h1>Release-Wecker</h1><p role=status>{escape(status)}</p>
<form method=post action=add enctype=multipart/form-data><label>Amazon-Link<input type=url name=url required></label>
<p>Titel, Datum und Bild dürfen leer bleiben, dann wird bei Amazon nachgesehen.</p>{fields({})}<button>Film hinzufügen</button></form>
<main>{cards or '<p>Noch keine Filme. Füge oben den ersten Link ein.</p>'}</main>
<form method=post action=test><button>Test senden</button></form></html>""")

def values(f):
    day = f.get("date", "")
    if day:
        date.fromisoformat(day)
    return {"note": f.get("note", "").strip()[:500], "title": f.get("title", "").strip(), "date": day, "color": f.get("color", "") if f.get("own") and re.fullmatch(r"#[0-9a-fA-F]{6}", f.get("color", "")) else "", "before": max(0, min(365, int(f["before"])))}

async def add(req):
    global status
    f = await req.post()
    url, v = f["url"].strip(), values(f)
    if not allowed(url):
        status = "Bitte einen https-Link von Amazon einfügen."
    else:
        image = upload(f)
        if not (v["title"] and v["date"] and image):
            title, day, found = await lookup(url)
            v["title"], v["date"], image = v["title"] or title, v["date"] or day, image or found
        v["image"] = image
        items.append({"id": uuid.uuid4().hex, "url": url, "sent": False, **v})
        save()
        await publish()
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
                if any(v[k] != i[k] for k in ("date", "before")):
                    i["sent"], i["done"] = False, []
                i.update(v)
                i["image"] = upload(f) or i.get("image", "")
            save()
            await publish()
    status = ""
    raise web.HTTPSeeOther("./")

async def test(_):
    global status
    try:
        film = next((i for i in items if i["date"]), {"title": "Testfilm", "date": date.today().isoformat(), "url": ""})
        done = []
        await deliver(film, done)
        status = "Test gesendet an: " + (", ".join(c for c in done if c != "event") or "keinen Kanal (bitte konfigurieren)")
    except Exception as e:
        status = f"Test fehlgeschlagen: {e}. Prüfe die App-Konfiguration."
    raise web.HTTPSeeOther("./")

@web.middleware
async def ingress_only(req, handler):
    if req.remote != "172.30.32.2":
        raise web.HTTPForbidden()
    return await handler(req)

async def start(app):
    app["task"] = asyncio.create_task(scheduler())

app = web.Application(middlewares=[ingress_only], client_max_size=10 * 1024**2)
app.add_routes([web.get("/", index), web.post("/add", add), web.post("/edit", edit), web.post("/test", test), web.get("/img/{name}", img)])
app.on_startup.append(start)
web.run_app(app, port=8099)
