import os, re, json, hmac, time, hashlib, logging
from urllib.parse import parse_qsl
import asyncpg, aiohttp
from aiohttp import web

TOKEN = os.environ["BOT_TOKEN"]
ADMINS = [int(x) for x in os.environ["ADMIN_IDS"].split(",")]
CHAT = int(os.getenv("CHAT_ID", "-1005899300254"))
HOST = (os.getenv("WEBHOOK_HOST") or os.environ["RENDER_EXTERNAL_URL"]).rstrip("/")
if not HOST.startswith("http"): HOST = "https://" + HOST
SECRET = os.environ["WEBHOOK_SECRET"]  # только A-Z a-z 0-9 _ -
BOT = "BloodMoonDomain_bot"
LINK = re.compile(r"mangabuff\.ru/users/(\d+)")

RANKS = """0 Свежая могила;100 Сквозняк в Склепе;200 Могильный Ветер;350 Чёрная Порча;500 Блуждающий Огонёк;700 Случайная Жертва;900 Забытая Тень;1200 Неупокоенный Полтергейст;1500 Воющая Банши;1800 Злобный Фантом;2100 Проклятый Дух;2500 Призрак-Мститель;3000 Костяная Пыль;3500 Кривой Череп;4000 Груда Костей;4600 Скелет-Раб;5200 Умертвия;6000 Упырь;6800 Скелет-Мечник в ржавых латах;7600 Дампир;8500 Костяной Полководец;9500 Болотная кикимора;10500 Полулич;12000 Лич;13500 Архилич;15000 Высший повелитель нежити;16500 Некролорд Гробницы;18000 Лорд Гробницы;20000 Гниющий Труп;22000 Ходячий Мертвец;24000 Франкенштейн;26500 Кадавр;29000 Мумия;31500 Жрец Гробницы;34000 Тварь Наглая;37000 Тварь Упёртая и Хитрая;40000 Мясной голем;43000 Бешеный Гуль;46000 Гуль-Мутант;50000 Всадник без головы;55000 Дикий Упырь;62000 Вурдалак-Кровопийца;67000 Обращённый;72000 Ночной Нетопырь;78000 Носферату;84000 Вампир полукровка;90000 Барон Крови;96000 Старший вампир;100000 Рыцарь смерти;115000 Первородный;130000 Носферату-Прародитель;150000 Алукард: Владыка Ночи;175000 Каин: Первый Проклятый;200000 К’Тан: Пожиратель Звёзд;250000 Абсолютный Бог Смерти и Крови"""
RANKS = [(int(a), b) for a, b in (r.split(" ", 1) for r in RANKS.split(";"))]
KINDS = {"A": "Старшая карта A", "S": "Старшая карта S", "X": "Старшая карта X", "L": "Лимитка (X)", "M": "Анимка или осколок", "E": "Ивентовая"}

db = http = None

async def tg(method, **data):
    async with http.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=data) as r:
        res = await r.json()
    if not res.get("ok"): logging.warning("%s: %s", method, res.get("description"))
    return res.get("result")

def kb(*rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}

async def say(chat, text, markup=None):
    extra = {"reply_markup": markup} if markup else {}
    await tg("sendMessage", chat_id=chat, text=text, **extra)

async def member(uid):
    if uid in ADMINS: return True
    m = await tg("getChatMember", chat_id=CHAT, user_id=uid) or {}
    s = m.get("status")
    return s in ("creator", "administrator", "member") or (s == "restricted" and m.get("is_member"))

async def user(uid):
    return await db.fetchrow("select * from users where id=$1", uid)

async def state(uid, value=None):
    await db.execute("insert into states values($1,$2) on conflict(id) do update set v=$2", uid, json.dumps(value))

async def stats(uid):
    rows = await db.fetch("select total, at from log where uid=$1 order by n", uid)
    if not rows: return None
    u = await user(uid)
    first, last = rows[0]["total"], rows[-1]["total"]
    old = [r["total"] for r in rows if r["at"].timestamp() <= time.time() - 86400]
    i = max(k for k, (need, _) in enumerate(RANKS) if last >= need)
    nxt = RANKS[i + 1] if i + 1 < len(RANKS) else None
    return dict(total=last, gained=last - first, day=last - (old[-1] if old else first),
                crystals=(last - first) // 10 - u["spent"], rank=RANKS[i][1],
                next=nxt and nxt[1], left=nxt[0] - last if nxt else 0,
                progress=(last - RANKS[i][0]) / (nxt[0] - RANKS[i][0]) if nxt else 1)

async def start(uid, arg):
    u = await user(uid)
    if not u or u["status"] == "rejected":
        await state(uid, {"step": "link"})
        return await say(uid, "Добро пожаловать! Пришли ссылку на свой профиль, например https://mangabuff.ru/users/181443")
    if u["status"] == "pending":
        return await say(uid, "Заявка ещё ждёт одобрения.")
    if arg == "offer":
        return await say(uid, "Что предлагаешь?", kb(
            [("Карта A", "k:A"), ("Карта S", "k:S"), ("Карта X", "k:X")],
            [("Лимитка (X)", "k:L")], [("Анимка / осколок", "k:M")], [("Ивентовая", "k:E")]))
    s = await stats(uid)
    await say(uid, f"Ранг: {s['rank']}\nКристаллы крови: {s['crystals']} 🩸" if s else "Ты одобрен. Глава ещё не внёс твои вклады.",
              {"inline_keyboard": [[{"text": "Открыть клуб", "web_app": {"url": HOST}}]]})

async def message(m):
    uid, text = m["from"]["id"], m.get("text", "")
    if m["chat"]["type"] != "private" or not await member(uid): return
    if text.startswith("/start"):
        await state(uid)
        return await start(uid, text[7:])
    row = await db.fetchrow("select v from states where id=$1", uid)
    st = (json.loads(row["v"]) if row else None) or {}
    link = LINK.search(text)
    if uid in ADMINS:
        if link:
            u = await db.fetchrow("select * from users where mb=$1 and status='ok'", int(link[1]))
            if u:
                await state(uid, {"step": "total", "uid": u["id"]})
                return await say(uid, f"{u['name']}. Теперь пришли вклад за всё время (только число).")
        elif st.get("step") == "total":
            num = re.sub(r"\s", "", text)
            if not num.isdecimal() or len(num) > 9: return await say(uid, "Нужно целое число.")
            s = await stats(st["uid"])
            if s and int(num) < s["total"]:
                return await say(uid, f"Это меньше прошлого значения ({s['total']}). Если там опечатка, отмени последнее изменение.",
                                 kb([("Отменить последнее", f"undo:{st['uid']}")]))
            was = s["total"] if s else "первое значение, отсчёт с 0"
            return await say(uid, f"Было: {was}\nСтанет: {num}\nСохранить?", kb([("Сохранить", f"save:{st['uid']}:{num}")]))
    if st.get("step") == "link":
        if not link: return await say(uid, "Это не ссылка на профиль Mangabuff. Пример: https://mangabuff.ru/users/181443")
        mb = int(link[1])
        if await db.fetchval("select 1 from users where mb=$1 and id<>$2 and status<>'rejected'", mb, uid):
            return await say(uid, "Этот профиль уже занят. Напиши страже.")
        f = m["from"]
        name = f.get("first_name", "") + (f" (@{f['username']})" if f.get("username") else "")
        await db.execute("insert into users(id,name,mb,status) values($1,$2,$3,'pending') on conflict(id) do update set name=$2,mb=$3,status='pending'", uid, name, mb)
        await state(uid)
        for a in ADMINS:
            await say(a, f"Заявка: {name}\nhttps://mangabuff.ru/users/{mb}", kb([("Одобрить", f"ok:{uid}"), ("Отклонить", f"no:{uid}")]))
        return await say(uid, "Заявка отправлена главе клуба.")
    if st.get("step") == "offer":
        if "photo" not in m or not m.get("caption"):
            return await say(uid, "Пришли фото карты с подписью: название, цена в каплях, описание.")
        u = await user(uid)
        for a in ADMINS:
            await tg("copyMessage", chat_id=a, from_chat_id=uid, message_id=m["message_id"])
            await say(a, f"Товар от {u['name']}: {KINDS[st['kind']]}", kb([("Принять", f"yes:{uid}"), ("Отклонить", f"nope:{uid}")]))
        await state(uid)
        return await say(uid, "Заявка на товар отправлена главе клуба.")

async def callback(c):
    uid, (cmd, *args) = c["from"]["id"], c["data"].split(":")
    await tg("answerCallbackQuery", callback_query_id=c["id"])
    if not await member(uid): return
    if cmd == "k":
        u = await user(uid)
        if u and u["status"] == "ok":
            await state(uid, {"step": "offer", "kind": args[0]})
            await say(uid, "Пришли фото карты с подписью: название, цена в каплях, описание.")
        return
    if uid not in ADMINS: return
    target = int(args[0])
    if cmd in ("ok", "no"):
        status = "ok" if cmd == "ok" else "rejected"
        done = await db.fetchrow("update users set status=$2 where id=$1 and status='pending' returning mb", target, status)
        if not done: return await say(uid, "Эту заявку уже обработали.")
        await say(target, "Регистрация одобрена! Нажми /start" if cmd == "ok" else "Заявка отклонена.")
        if cmd == "ok":
            await state(uid, {"step": "total", "uid": target})
            await say(uid, "Одобрено. Пришли его вклад за всё время (только число).")
        else:
            await say(uid, "Отклонено.")
    elif cmd == "save":
        new = int(args[1])
        s = await stats(target)
        if not s or new > s["total"]:
            await db.execute("insert into log(uid,total) values($1,$2)", target, new)
        s = await stats(target)
        await state(uid)
        await say(uid, f"Сохранено: {s['total']}. С регистрации +{s['gained']}, кристаллов {s['crystals']}.", kb([("Отменить", f"undo:{target}")]))
    elif cmd == "undo":
        await db.execute("delete from log where n=(select max(n) from log where uid=$1)", target)
        await say(uid, "Последнее значение отменено. Чтобы внести заново, пришли ссылку профиля.")
    elif cmd in ("yes", "nope"):
        await say(target, "Твой товар принят." if cmd == "yes" else "Твой товар отклонён.")
        await say(uid, "Ответ отправлен участнику.")

async def hook(req):
    if not hmac.compare_digest(req.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode(), SECRET.encode()):
        return web.Response(status=403)
    up = await req.json()
    try:
        if "message" in up: await message(up["message"])
        elif "callback_query" in up: await callback(up["callback_query"])
    except Exception:
        logging.exception("update failed")
    return web.Response()

async def me(req):
    try:
        data = dict(parse_qsl(req.headers.get("X-Init-Data", "")))
        sign = data.pop("hash")
        key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        assert hmac.compare_digest(sign, hmac.new(key, check.encode(), hashlib.sha256).hexdigest())
        assert time.time() - int(data["auth_date"]) < 86400
        tu = json.loads(data["user"])
    except Exception:
        return web.json_response({"error": "Открой приложение через Telegram заново."}, status=401)
    if not await member(tu["id"]):
        return web.json_response({"error": "Доступ только для участников чата клуба."}, status=403)
    u = await user(tu["id"])
    ok = bool(u and u["status"] == "ok")
    return web.json_response({"name": tu.get("first_name", ""), "registered": ok, "stats": await stats(tu["id"]) if ok else None, "bot": BOT})

async def boot(app):
    global db, http
    http = aiohttp.ClientSession()
    db = await asyncpg.create_pool(os.environ["DATABASE_URL"].split("?")[0], ssl="require", statement_cache_size=0, max_size=5)
    await db.execute("""
    create table if not exists users(id bigint primary key, name text, mb bigint, status text, spent int not null default 0);
    create table if not exists states(id bigint primary key, v text);
    create table if not exists log(n serial primary key, uid bigint, total int, at timestamptz default now());""")
    await tg("setWebhook", url=HOST + "/hook", secret_token=SECRET, allowed_updates=["message", "callback_query"])
    await tg("setChatMenuButton", menu_button={"type": "web_app", "text": "Клуб", "web_app": {"url": HOST}})
    yield
    await db.close(); await http.close()

def page(name):
    async def h(req): return web.FileResponse(name)
    return h

logging.basicConfig(level=logging.INFO)
async def ok(req): return web.Response(text="ok")

app = web.Application()
app.cleanup_ctx.append(boot)
app.add_routes([web.post("/hook", hook), web.get("/api/me", me), web.get("/", page("index.html")),
                web.get("/welcome.jpg", page("welcome.jpg")), web.get("/schedule.jpg", page("schedule.jpg")),
                web.get("/health", ok)])
web.run_app(app, port=int(os.getenv("PORT", 10000)))
