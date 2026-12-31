import asyncio, io, json, os, re, uuid
from PIL import Image
from datetime import date, datetime, timedelta
from html import escape, unescape
from urllib.parse import unquote, urljoin, urlparse
import aiohttp
from aiohttp import web
import notify
import search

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
KEYS = "/data/keys.json"
NAMES = {"tmdb_key": "TMDB API-Schlüssel", "rawg_key": "RAWG API-Schlüssel"}
config_keys = {k: opt.get(k, "") for k in NAMES}
ui_keys = load(KEYS, {})
opt.update(ui_keys)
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
        elif src.startswith(("https://m.media-amazon.com/",) + search.IMAGE_HOSTS):
            async with search.session() as s:
                async with s.get(src) as r:
                    r.raise_for_status()
                    data = await r.read()
        else:
            return None
    except Exception as e:
        print("Bild nicht ladbar:", e)
        return None
    kind = "png" if data.startswith(b"\x89PNG") else "gif" if data.startswith(b"GIF8") else "webp" if data.startswith(b"RIFF") else "jpeg"
    if len(data) <= 2_500_000 and kind in ("jpeg", "png"):
        return data, "image/" + kind
    try:
        picture = Image.open(io.BytesIO(data)).convert("RGB")
        picture.thumbnail((1280, 1280))
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception as e:
        print("Bild nicht umwandelbar:", e)
        return None

CATS = ["Film / Blu-ray", "Kinostart", "Serie", "Streaming", "Videospiel", "Brettspiel", "Sonstiges"]

async def run_action(prefix):
    entity = opt.get(prefix + "_entity", "").strip()
    if not entity:
        return
    data, domain = {"entity_id": entity}, "homeassistant"
    if entity.startswith("light."):
        domain, color = "light", opt.get(prefix + "_color", "")
        if color:
            data["rgb_color"] = [int(color[n:n + 2], 16) for n in (1, 3, 5)]
    await ha(f"/services/{domain}/turn_on", data)

async def deliver(item, done, o=None, event="release_reminder", action="reminder"):
    o = o or opt
    """Sendet an alle noch offenen Kanäle; erfolgreiche stehen in done."""
    image = await picture_data(item) if o.get("send_image", True) else None
    errors = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        for c in notify.channels(o) + ["event", "action"]:
            if c in done:
                continue
            try:
                if c == "event":
                    await ha("/events/" + event, {k: item.get(k, "") for k in ("title", "date", "url", "note")})
                elif c == "action":
                    await run_action(action)
                else:
                    await notify.send(c, s, item, o, image, ha)
                done.append(c)
            except Exception as e:
                # Adresse mit Token nicht in Meldungen ausgeben
                errors.append(f"{c}: {type(e).__name__ if isinstance(e, aiohttp.ClientError) else e}")
    if errors:
        raise RuntimeError("; ".join(errors))

async def publish():
    today, soon = date.today(), int(opt.get("soon_days", 30))
    films = sorted(({"titel": i["title"], "datum": i["date"], "tage": (date.fromisoformat(i["date"]) - today).days,
                     "notiz": i.get("note", ""), "kategorie": i.get("cat", CATS[0]), "link": i["url"]} for i in items if i["date"]), key=lambda x: x["datum"])
    ahead = [f for f in films if f["tage"] >= 0]
    groups = {"zukunft": (ahead, "Kommende Releases"), "bald": ([f for f in ahead if f["tage"] <= soon], "Bald erscheinende Releases"),
              "erschienen": ([f for f in films if f["tage"] < 0][::-1], "Erschienene Releases")}
    try:
        for key, (found, name) in groups.items():
            await ha(f"/states/sensor.release_wecker_{key}", {"state": len(found), "attributes": {"friendly_name": name, "icon": "mdi:calendar-check", "eintraege": found}})
        first = ahead[0] if ahead else {}
        await ha("/states/sensor.release_wecker_naechster", {"state": first.get("titel", "keiner")[:255], "attributes": {"friendly_name": "Nächster Release", "icon": "mdi:calendar-star", **first}})
        await ha("/states/binary_sensor.release_wecker_heute", {"state": "on" if any(f["tage"] == 0 for f in ahead) else "off", "attributes": {"friendly_name": "Heute erscheint etwas"}})
    except Exception as e:
        print("Entitäten nicht aktualisiert:", e)

def remove(item):
    items.remove(item)
    if item.get("image", "").startswith("img/"):
        try:
            os.remove(f"{IMG}/{os.path.basename(item['image'])}")
        except OSError:
            pass

async def check_date(item):
    item["checked"] = datetime.now().isoformat()
    if item.get("source"):
        kind, ident = item["source"].split(":")
        async with search.session() as s:
            day = await search.details(s, kind, ident, item.get("cat"), opt)
    else:
        day = (await lookup(item["url"]))[1]
    old, seen = item["date"], item.get("seen") or item["date"]
    if day and day != seen:
        item["seen"] = day
        if day != old:
            item.update(date=day, sent=False, done=[], released=False)
            if old:
                o = {**opt, "push_title": "Termin verschoben", "push_text": "{titel}: neuer Termin {datum}. {notiz}"}
                await deliver(item, [], o, "release_moved", "moved")

async def scheduler():
    global status
    while True:
        now, today = datetime.now(), date.today()
        checked = False
        for item in list(items):
            try:
                age = (today - date.fromisoformat(item["date"])).days if item["date"] else None
                if opt.get("auto_delete", True) and not item.get("keep") and age is not None and age >= int(opt.get("delete_after_days", 10)):
                    remove(item)
                    save()
                    continue
                # höchstens ein Abruf pro Minute, damit Amazon nicht blockiert
                last = item.get("checked")
                if (not checked and opt.get("check_dates", True) and not item.get("nocheck") and (item.get("source") or allowed(item["url"]))
                        and (age is None or age < 0)
                        and (not last or now - datetime.fromisoformat(last) >= timedelta(hours=int(opt.get("check_hours", 24))))):
                    checked = True
                    await check_date(item)
                    save()
                if not item["date"]:
                    continue
                release = datetime.fromisoformat(f"{item['date']}T{opt.get('reminder_time', '09:00')}")
                if not item["sent"] and now >= release - timedelta(days=item["before"]):
                    await deliver(item, item.setdefault("done", []))
                    item["sent"] = True
                    save()
                if not item.get("released") and now >= release and (today - release.date()).days <= 1:
                    await run_action("release")
                    item["released"] = True
                    save()
            except Exception as e:
                status = f"{item['title']}: {e}"
                print(status)
                save()
        await publish()
        await asyncio.sleep(60)

SIZE = {"klein": 4, "mittel": 7, "gross": 10}.get(opt.get("image_size"), 7)
GRID = "display:grid;grid-template-columns:repeat(auto-fill,minmax(15rem,1fr));gap:1rem" if opt.get("layout") == "kacheln" else ""
CSS = """:root{color-scheme:light dark;--bg:#f4f5f9;--card:#fff;--ink:#161a2b;--mute:#667085;--line:#e3e6ee;--field:#f7f8fb;--acc:ACC}
@media(prefers-color-scheme:dark){:root{--bg:#0e1017;--card:#181b25;--ink:#eef0f6;--mute:#9aa2b6;--line:#2a2f3f;--field:#11141d}}
*{box-sizing:border-box}body{font:FONTpx/1.5 system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--ink);max-width:WIDTH;margin:auto;padding:1.25rem}
h1{font-size:1.9em;letter-spacing:-.03em;margin:.5rem 0 1rem}h2{margin:0 0 .2rem;font-size:1.15em;line-height:1.3}h3{margin:1.5rem 0 .5rem;font-size:1.05em}
a{color:var(--acc);text-decoration:none;font-weight:600}small{color:var(--mute)}p[role=status]:not(:empty){background:var(--card);border-left:4px solid var(--acc);border-radius:10px;padding:.7rem 1rem}
body>form,body>details{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:1rem;margin:.75rem 0;box-shadow:0 6px 24px #0000000d}
label{display:block;color:var(--mute);font-size:.9em}summary{cursor:pointer;font-weight:600;padding:.3rem 0}
input,select,button{font:inherit;color:var(--ink);background:var(--field);border:1px solid var(--line);border-radius:12px;padding:.6rem .8rem}
input:not([type=checkbox]),select{width:100%;margin:.25rem 0 .8rem}input[type=color]{height:2.8rem;padding:.3rem}input[type=checkbox]{accent-color:var(--acc)}
button{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600;border-radius:999px;padding:.55rem 1.1rem;margin:.2rem .3rem .2rem 0;cursor:pointer}
button[name=cat]{background:transparent;color:var(--ink);border-color:var(--line)}button[name=cat]:hover{border-color:var(--acc);color:var(--acc)}
button[name=delete],button[name=clear]{background:transparent;color:#d92d20;border-color:currentColor}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
main{MAINGRID}article{display:flex;flex-wrap:wrap;align-content:flex-start;background:var(--card);border:1px solid var(--line);border-radius:18px;margin:.75rem 0;overflow:hidden;box-shadow:0 6px 24px #00000012}
.days{width:100%;display:flex;align-items:baseline;gap:.4rem;padding:.6rem 1rem;color:var(--acc);border-bottom:1px solid var(--line);font-weight:600}.days b{font-size:1.7em;line-height:1}
article img{width:SIZErem;margin:1rem 0 1rem 1rem;border-radius:10px;align-self:flex-start;object-fit:contain}.body{flex:1;min-width:10rem;padding:1rem}details form{margin-top:.6rem}"""
for key, value in (("ACC", opt.get("accent_color", "#1859c9")), ("FONT", str(opt.get("font_size", 16))),
                   ("WIDTH", "72rem" if GRID else "42rem"), ("MAINGRID", GRID), ("SIZE", str(SIZE))):
    CSS = CSS.replace(key, value)

def fields(i):
    cats = "".join(f"<option{' selected' if c == i.get('cat') else ''}>{c}</option>" for c in CATS)
    return f"""<label>Kategorie<select name=cat>{cats}</select></label>
<label><input type=checkbox name=nocheck value=1 {'checked' if i.get('nocheck') else ''}> Termin nicht auf Verschiebung prüfen</label><br>
<label><input type=checkbox name=keep value=1 {'checked' if i.get('keep') else ''}> Nie automatisch löschen</label><br>
<label>Titel<input name=title value="{escape(i.get('title', ''))}"></label>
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
        link = f'<a href="{escape(i["url"])}" target=_blank rel=noreferrer>Link öffnen</a>' if i["url"] else ""
        cards += f"""<article><div class=days>{big}</div>{picture(i)}<div class=body><h2 style="color:{i.get('color') or opt.get('title_color', '#17213a') if i.get('color') or opt.get('title_color') else 'inherit'}">{escape(i['title'])}</h2><small>{escape(i.get('cat', CATS[0]))}</small><br>
{'Erinnerung gesendet' if i['sent'] else escape(i['date'] or 'Bitte Datum eintragen')} {link}
<details{'' if i['date'] else ' open'}><summary>Bearbeiten</summary><form method=post action=edit enctype=multipart/form-data>
<input type=hidden name=id value={i['id']}>{fields(i)}<button>Speichern</button><button name=delete value=1>Löschen</button></form></details></div></article>"""
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang=de><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Release-Wecker</title><style>{CSS}</style>
<h1>Release-Wecker</h1><p role=status>{escape(status)}</p>
<h3>Titel suchen</h3><form method=post action=search><input name=q aria-label=Titel placeholder="Titel eingeben" required>
{"".join(f'<button name=cat value="{c}" style="margin-bottom:.4rem">{c}</button>' for c in CATS)}</form>
<details><summary>Selbst eintragen oder Link einfügen</summary><form method=post action=add enctype=multipart/form-data><label>Link (optional)<input type=url name=url placeholder="https://"></label>
<p>Bei Amazon-Links dürfen Titel, Datum und Bild leer bleiben. Sonst bitte Titel eintragen.</p>{fields({})}<button>Hinzufügen</button></form></details>
<main>{cards or '<p>Noch nichts vorgemerkt. Trage oben den ersten Release ein.</p>'}</main>
<details><summary>API-Schlüssel</summary><form method=post action=keys>
{"".join(f'<label>{n} ({"hinterlegt" if opt.get(k) else "fehlt"})<input type=password name={k} autocomplete=off placeholder="leer lassen = unverändert"></label>' for k, n in NAMES.items())}
<button>Schlüssel speichern</button><button name=clear value=1>Hier gespeicherte löschen</button></form></details>
<form method=post action=test><button>Test senden</button></form></html>""")

def values(f):
    day = f.get("date", "")
    if day:
        date.fromisoformat(day)
    return {"cat": f.get("cat") if f.get("cat") in CATS else CATS[-1], "nocheck": bool(f.get("nocheck")), "keep": bool(f.get("keep")), "note": f.get("note", "").strip()[:500], "title": f.get("title", "").strip(), "date": day, "color": f.get("color", "") if f.get("own") and re.fullmatch(r"#[0-9a-fA-F]{6}", f.get("color", "")) else "", "before": max(0, min(365, int(f["before"])))}

async def find(req):
    f = await req.post()
    q, cat = f.get("q", "").strip(), f.get("cat", CATS[-1])
    note, found = "", []
    try:
        found = await search.search(q, cat, opt)
    except Exception as e:
        # keine Adresse mit Schlüssel anzeigen
        note = str(e) if isinstance(e, RuntimeError) else "Suche fehlgeschlagen: " + type(e).__name__
    if (cat in search.TYPES or cat == "Serie") and not opt.get("tmdb_key") or cat == "Videospiel" and not opt.get("rawg_key"):
        note += " Ohne API-Schlüssel wird nur Wikidata durchsucht."
    cards = ""
    for h in found:
        hidden = "".join(f'<input type=hidden name={k} value="{escape(str(v))}">' for k, v in {**h, "cat": cat}.items() if k not in ("date", "info"))
        cards += f"""<article>{picture(h)}<div class=body><h2>{escape(h['title'])}</h2><small>{escape(h['info'])}</small>
<form method=post action=pick>{hidden}<label>Termin<input type=date name=date value="{h['date']}"></label><button>Übernehmen und bearbeiten</button></form>
<a href="{escape(h['url'])}" target=_blank rel=noreferrer>Quelle ansehen</a></div></article>"""
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang=de><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><style>{CSS}</style><p><a href="./">← Zurück</a></p>
<h1>Vorschläge</h1><p>{escape(note)}</p><main>{cards or 'Nichts gefunden.'}</main>
<p><small>Daten: TMDB, RAWG.io, Wikidata. This product uses the TMDB API but is not endorsed or certified by TMDB.</small></p></html>""")

async def pick(req):
    """Füllt nur das Formular aus, gespeichert wird erst in add()."""
    f = await req.post()
    day = f.get("date", "")
    if day:
        date.fromisoformat(day)
    i = {"title": f.get("title", "")[:200], "date": day, "cat": f.get("cat", ""), "image": f.get("image", "")}
    if not i["image"].startswith(search.IMAGE_HOSTS):
        i["image"] = ""
    hidden = "".join(f'<input type=hidden name={k} value="{escape(v)}">' for k, v in
                     (("source", f.get("source", "")), ("image_url", i["image"]), ("seen", day)))
    preview = f'<img src="{escape(i["image"])}" alt="" style="max-width:10rem" referrerpolicy=no-referrer>' if i["image"] else ""
    return web.Response(content_type="text/html", text=f"""<!doctype html><html lang=de><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><style>{CSS}</style><p><a href="./">← Abbrechen</a></p>
<h1>Prüfen und hinzufügen</h1>{preview}<form method=post action=add enctype=multipart/form-data>{hidden}
<label>Link<input type=url name=url value="{escape(f.get('url', ''))}"></label>{fields(i)}<button>Hinzufügen</button></form></html>""")

async def keys(req):
    global status
    f = await req.post()
    if f.get("clear"):
        ui_keys.clear()
    else:
        ui_keys.update({k: f[k].strip() for k in NAMES if f.get(k, "").strip()})
    with open(os.open(KEYS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        json.dump(ui_keys, out)
    opt.update({**config_keys, **ui_keys})
    status = "Schlüssel aktualisiert."
    raise web.HTTPSeeOther("./")

async def add(req):
    global status
    f = await req.post()
    url, v = f.get("url", "").strip(), values(f)
    if url and urlparse(url).scheme != "https":
        status = "Bitte einen https-Link einfügen oder das Feld leer lassen."
    elif not v["title"] and not allowed(url):
        status = "Ohne Amazon-Link bitte einen Titel eintragen."
    else:
        source, image, day = f.get("source", ""), upload(f), ""
        if not re.fullmatch(r"(movie|tv|game|wiki):Q?\d+", source):
            source = ""
        suggested = f.get("image_url", "")
        if not image and suggested.startswith(search.IMAGE_HOSTS):
            image = suggested
        if allowed(url):
            title, day, found = await lookup(url)
            v["title"], v["date"], image = v["title"] or title, v["date"] or day, image or found
        items.append({"id": uuid.uuid4().hex, "url": url, "sent": False, "image": image, "seen": f.get("seen", "") if source else day,
                      "source": source, "checked": datetime.now().isoformat(), **v})
        save()
        await publish()
        status = "Hinzugefügt. Bitte Titel und Datum prüfen."
    raise web.HTTPSeeOther("./")

async def edit(req):
    global status
    f = await req.post()
    for i in list(items):
        if i["id"] == f["id"]:
            if f.get("delete"):
                remove(i)
            else:
                v = values(f)
                if any(v[k] != i[k] for k in ("date", "before")):
                    i["sent"], i["done"], i["released"] = False, [], False
                i.update(v)
                i["image"] = upload(f) or i.get("image", "")
            save()
            await publish()
    status = ""
    raise web.HTTPSeeOther("./")

async def test(_):
    global status
    try:
        film = next((i for i in sorted(items, key=lambda x: not x.get("image")) if i["date"]), {"title": "Test-Release", "date": date.today().isoformat(), "url": ""})
        done = []
        await deliver(film, done)
        status = "Test gesendet an: " + (", ".join(c for c in done if c != "event") or "keinen Kanal (bitte konfigurieren)")
        if not opt.get("send_image", True):
            status += ". Ohne Bild: send_image ist ausgeschaltet."
        elif not film.get("image"):
            status += f". Ohne Bild: '{film['title']}' hat keines."
        elif not await picture_data(film):
            status += ". Ohne Bild: Es konnte nicht geladen werden (siehe Protokoll)."
        else:
            status += f". Bild von '{film['title']}' ist bereit."
            if "homeassistant" in done:
                status += " Über notify_service wird aber kein Anhang gesendet."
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
app.add_routes([web.get("/", index), web.post("/add", add), web.post("/keys", keys), web.post("/search", find), web.post("/pick", pick), web.post("/edit", edit), web.post("/test", test), web.get("/img/{name}", img)])
app.on_startup.append(start)
web.run_app(app, port=8099)
