from html import escape
from datetime import date
import aiohttp

def fill(tpl, values):
    for key, val in values.items():
        tpl = tpl.replace("{" + key + "}", val)
    return tpl

def texts(item, opt):
    d = date.fromisoformat(item["date"])
    v = {"film": item["title"], "titel": item["title"], "kategorie": item.get("cat", ""), "datum": d.strftime("%d.%m.%Y"), "tage": str(max(0, (d - date.today()).days)), "notiz": item.get("note", "")}
    title = fill(opt.get("push_title") or "Release-Wecker", v)[:250]
    tpl = (opt.get("push_text") or "{titel} erscheint am {datum}. {notiz}").replace("\\n", "\n")
    plain = fill(tpl, v).strip()[:1000]
    color = item.get("color") or opt.get("push_color", "#d00000")
    hv = {k: escape(x) for k, x in v.items()}
    for key in ("film", "titel"):
        hv[key] = f'<b><font color="{color}">{hv[key]}</font></b>'
    rich = fill(escape(tpl), hv).strip()
    if len(rich) > 1024:
        rich = escape(plain[:800])
    return title, plain, rich

async def call(s, url, **kw):
    async with s.post(url, **kw) as r:
        if r.status >= 300:
            raise RuntimeError(f"{r.status}: {(await r.text())[:120]}")

def channels(opt):
    found = []
    if opt.get("pushover_user") and opt.get("pushover_token"):
        found.append("pushover")
    if opt.get("ntfy_url"):
        found.append("ntfy")
    if opt.get("telegram_token") and opt.get("telegram_chat"):
        found.append("telegram")
    if opt.get("pushbullet_token"):
        found.append("pushbullet")
    service = opt.get("notify_service", "").strip()
    # Pushover nicht doppelt senden
    if service and not ("pushover" in service and "pushover" in found):
        found.append("homeassistant")
    return found

async def send(channel, s, item, opt, image, ha):
    title, plain, rich = texts(item, opt)
    link = item.get("url", "")
    src = item.get("image", "")
    web_image = src if src.startswith("https://") else ""
    if channel == "pushover":
        form = aiohttp.FormData()
        data = {"token": opt["pushover_token"], "user": opt["pushover_user"], "title": title, "message": rich,
                "html": "1", "priority": str(opt.get("pushover_priority", 0)), "sound": opt.get("pushover_sound", "")}
        if link and len(link) <= 512:
            data.update(url=link, url_title="Link öffnen")
        for k, val in data.items():
            if val:
                form.add_field(k, val)
        if image and len(image[0]) <= 2621440:
            form.add_field("attachment", image[0], filename="cover." + image[1].split("/")[1], content_type=image[1])
        await call(s, "https://api.pushover.net/1/messages.json", data=form)
    elif channel == "ntfy":
        base, topic = opt["ntfy_url"].rstrip("/").rsplit("/", 1)
        body = {"topic": topic, "title": title, "message": plain}
        if link:
            body["click"] = link
        if web_image:
            body["attach"] = web_image
        auth = {"Authorization": "Bearer " + opt["ntfy_token"]} if opt.get("ntfy_token") else {}
        await call(s, base, json=body, headers=auth)
    elif channel == "telegram":
        form = aiohttp.FormData({"chat_id": str(opt["telegram_chat"])})
        text = f"{title}\n{plain}\n{link}"[:1024]
        method = "sendPhoto" if image else "sendMessage"
        form.add_field("caption" if image else "text", text)
        if image:
            form.add_field("photo", image[0], filename="cover", content_type=image[1])
        await call(s, f"https://api.telegram.org/bot{opt['telegram_token']}/{method}", data=form)
    elif channel == "pushbullet":
        body = {"type": "link" if link else "note", "title": title, "body": plain}
        if link:
            body["url"] = link
        if web_image:
            body.update(type="file", file_url=web_image, file_type=image[1] if image else "image/jpeg",
                        file_name="cover.jpg", body=f"{plain}\n{link}")
        await call(s, "https://api.pushbullet.com/v2/pushes", json=body, headers={"Access-Token": opt["pushbullet_token"]})
    else:
        msg = {"title": title, "message": plain}
        data = {}
        if link:
            data.update(url=link, url_title="Link öffnen")
        if web_image:
            data["image"] = web_image
        if data:
            msg["data"] = data
        await ha("/services/" + opt["notify_service"].strip().replace(".", "/", 1), msg)
