import asyncio, io, json, os, re
from urllib.parse import quote
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from openai import AsyncOpenAI
from PIL import Image, ImageDraw

BOT_TOKEN = os.environ.get("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_ОТ_BOTFATHER")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "ВСТАВЬ_КЛЮЧ_GROQ")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://groq.com")
LLM_MODEL = os.environ.get("LLM_MODEL", "llama-3.3-70b-versatile")
MINI_APP_URL = os.environ.get("MINI_APP_URL", "https://ТВОЙ_НИК.github.io/poke-champions-bot/")
SERVER_API_URL = os.environ.get("SERVER_API_URL", "https://ТВОЙ_https://onrender.com")
PORT = int(os.environ.get("PORT", 8080))

SYSTEM_PROMPT = """Ты — боевой движок и судья PvP-битв Pokémon Champions по правилам Pokémon Showdown (Gen 9 / Champions).
Формат: Single Battle 3v3, Lv.50, макс IV, сбалансированные EV. Учитывай STAB, криты, разброс урона, типы, способности, предметы, приоритет и Speed. У каждого игрока есть кольцо Omni Ring (1 Мега-эволюция за бой).
На старте выдай игрокам сбалансированные команды (минимум по 1 покемону с Мега-эволюцией) и выведи первых покемонов с 4 атаками.
После получения ходов обоих игроков рассчитай фазы хода и урон в %.

СТРОГИЙ ФОРМАТ ОТВЕТА:
⚔️ **ХОД №[X] — ЛОГ**
• [События хода с уроном в %]

📊 **ПОЛЕ БОЯ**
🔵 **[Игрок 1]**: [Покемон] ([HP]% | Статус) | Запас: [X/3] | 💍 Omni Ring: [Доступно/Использовано]
🔴 **[Игрок 2]**: [Покемон] ([HP]% | Статус) | Запас: [X/3] | 💍 Omni Ring: [Доступно/Использовано]

---UI_DATA---
{"p1_poke": "Charizard", "p1_hp": 100, "p1_moves": ["Flamethrower", "Air Slash", "Dragon Pulse", "Protect"], "p1_types": ["Fire", "Flying", "Dragon", "Normal"], "p2_poke": "Garchomp", "p2_hp": 78, "p2_moves": ["Earthquake", "Dragon Claw", "Rock Slide", "Swords Dance"], "p2_types": ["Ground", "Dragon", "Rock", "Normal"], "winner": null}
---END_UI_DATA---"""

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
llm = AsyncOpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)
battles, sprite_cache = {}, {}

def clean_name(name: str) -> str:
    n = name.lower().strip()
    if n.startswith("mega "):
        n = "".join(n.replace("mega ", "").split()) + "mega"
    return re.sub(r'[^a-z0-9]', '', n)

async def get_sprite(poke: str, back: bool = False) -> Image.Image:
    cn = clean_name(poke)
    if (cn, back) in sprite_cache:
        return sprite_cache[(cn, back)].copy()
    folder = "gen5-back" if back else "gen5"
    url = f"https://pokemonshowdown.com{folder}/{cn}.png"
    async with aiohttp.ClientSession() as s:
        async with s.get(url) as r:
            if r.status == 200:
                img = Image.open(io.BytesIO(await r.read())).convert("RGBA").resize((220, 220), Image.Resampling.NEAREST)
                sprite_cache[(cn, back)] = img
                return img.copy()
    ph = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    ImageDraw.Draw(ph).ellipse([10, 10, 110, 110], fill=(220, 40, 40), outline=(255, 255, 255), width=4)
    return ph

def draw_hp(draw, x, y, name, hp):
    draw.rounded_rectangle([x, y, x + 270, y + 66], radius=10, fill=(248, 248, 240), outline=(40, 40, 40), width=3)
    draw.text((x + 14, y + 10), f"{name}   Lv.50", fill=(30, 30, 30))
    draw.rectangle([x + 14, y + 36, x + 254, y + 50], fill=(70, 70, 70), outline=(30, 30, 30), width=2)
    col = (72, 216, 72) if hp > 50 else (248, 200, 0) if hp > 20 else (232, 40, 56)
    w = int(236 * (max(0, min(100, hp)) / 100))
    if w > 0:
        draw.rectangle([x + 16, y + 38, x + 16 + w, y + 48], fill=col)

async def make_arena(p1, hp1, p2, hp2) -> bytes:
    bg = Image.new("RGBA", (800, 450), (112, 200, 248, 255))
    d = ImageDraw.Draw(bg)
    d.rectangle([0, 215, 800, 450], fill=(120, 216, 96))
    d.ellipse([70, 325, 370, 415], fill=(88, 168, 72), outline=(56, 120, 40), width=4)
    d.ellipse([450, 175, 730, 250], fill=(88, 168, 72), outline=(56, 120, 40), width=4)
    s1, s2 = await get_sprite(p1, True), await get_sprite(p2, False)
    bg.paste(s2, (480, 25), s2)
    bg.paste(s1, (110, 180), s1)
    draw_hp(d, 35, 35, p2, hp2)
    draw_hp(d, 495, 340, p1, hp1)
    buf = io.BytesIO()
    bg.convert("RGB").save(buf, format="JPEG", quality=90)
    return buf.getvalue()

def parse_reply(txt: str):
    if "---UI_DATA---" in txt:
        a, b = txt.split("---UI_DATA---")
        try:
            return a.strip(), json.loads(b.replace("---END_UI_DATA---", "").strip())
        except Exception:
            pass
    return txt, None
def get_kb(cid: int, b: dict) -> InlineKeyboardMarkup:
    u = b.get("ui") or {}
    q = (f"chat_id={cid}&api={quote(SERVER_API_URL)}&p1={quote(u.get('p1_poke','Charizard'))}&p1_hp={u.get('p1_hp',100)}"
         f"&p2={quote(u.get('p2_poke','Garchomp'))}&p2_hp={u.get('p2_hp',100)}"
         f"&p1_moves={quote(','.join(u.get('p1_moves',['Move 1','Move 2','Move 3','Move 4'])))}"
         f"&p1_types={quote(','.join(u.get('p1_types',['Normal']*4)))}"
         f"&p2_moves={quote(','.join(u.get('p2_moves',['Move 1','Move 2','Move 3','Move 4'])))}"
         f"&p2_types={quote(','.join(u.get('p2_types',['Normal']*4)))}&p1_id={b['p1_id']}&p2_id={b['p2_id']}")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎮 Экран боя (Nintendo DS)", web_app=types.WebAppInfo(url=f"{MINI_APP_URL}?{q}"))],
        [InlineKeyboardButton(text="⚔️ Атака 1", callback_data="m1"), InlineKeyboardButton(text="⚔️ Атака 2", callback_data="m2")],
        [InlineKeyboardButton(text="⚔️ Атака 3", callback_data="m3"), InlineKeyboardButton(text="⚔️ Атака 4", callback_data="m4")],
        [InlineKeyboardButton(text="🔄 Смена", callback_data="sw"), InlineKeyboardButton(text="💍 Мега + Атака 1", callback_data="mg")]
    ])

async def run_turn(cid: int):
    b = battles.get(cid)
    if not b:
        return
    msg = f"Ход {b['turn']}. {b['p1_name']}: {b['act'][b['p1_id']]}. {b['p2_name']}: {b['act'][b['p2_id']]}. Рассчитай ход."
    b["hist"].append({"role": "user", "content": msg})
    r = await llm.chat.completions.create(model=LLM_MODEL, messages=b["hist"], temperature=0.35)
    raw = r.choices[0].message.content
    b["hist"].append({"role": "assistant", "content": raw})
    txt, ui = parse_reply(raw)
    if ui:
        b["ui"] = ui
    b["act"].clear()
    b["turn"] += 1
    if ui and ui.get("winner"):
        await bot.send_message(cid, f"{txt}\n\n🏆 **Битва завершена!**", parse_mode="Markdown")
        del battles[cid]
        return
    cap = f"{txt[:850]}\n\n⏳ **Ход №{b['turn']}:**\n🔵 {b['p1_name']}: ⏳ Думает...\n🔴 {b['p2_name']}: ⏳ Думает..."
    b["cap"] = txt[:850]
    if ui:
        ph = BufferedInputFile(await make_arena(ui["p1_poke"], ui["p1_hp"], ui["p2_poke"], ui["p2_hp"]), filename="a.jpg")
        m = await bot.send_photo(cid, photo=ph, caption=cap, reply_markup=get_kb(cid, b), parse_mode="Markdown")
    else:
        m = await bot.send_message(cid, cap, reply_markup=get_kb(cid, b), parse_mode="Markdown")
    b["mid"] = m.message_id

async def reg_act(cid: int, uid: int, act: str):
    b = battles.get(cid)
    if not b or uid not in (b["p1_id"], b["p2_id"]):
        return False
    b["act"][uid] = act
    if len(b["act"]) < 2:
        s1 = "✅ Готов" if b["p1_id"] in b["act"] else "⏳ Думает..."
        s2 = "✅ Готов" if b["p2_id"] in b["act"] else "⏳ Думает..."
        cap = f"{b.get('cap','')}\n\n⏳ **Ход №{b['turn']}:**\n🔵 {b['p1_name']}: {s1}\n🔴 {b['p2_name']}: {s2}"
        try:
            await bot.edit_message_caption(chat_id=cid, message_id=b["mid"], caption=cap, reply_markup=get_kb(cid, b), parse_mode="Markdown")
        except Exception:
            pass
    else:
        await run_turn(cid)
    return True

@dp.message(Command("start"))
async def start_cmd(m: types.Message):
    await m.answer("🏟 Добавь меня в групповой чат, выдай права админа и напиши `/duel`!", parse_mode="Markdown")

@dp.message(Command("duel"))
async def duel_cmd(m: types.Message):
    battles[m.chat.id] = {"p1_id": m.from_user.id, "p1_name": m.from_user.first_name, "p2_id": None, "p2_name": None, "turn": 1, "act": {}, "ui": None, "hist": [{"role": "system", "content": SYSTEM_PROMPT}]}
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔥 Принять вызов!", callback_data="join")]])
    await m.answer(f"🏟 **Арена открыта!** Тренер **{m.from_user.first_name}** ждет соперника!", reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data == "join")
async def join_cb(c: types.CallbackQuery):
    b = battles.get(c.message.chat.id)
    if not b or c.from_user.id == b["p1_id"] or b["p2_id"]:
        return await c.answer("Недоступно!", show_alert=True)
    b["p2_id"], b["p2_name"] = c.from_user.id, c.from_user.first_name
    await c.message.edit_text("⏳ *Готовим команды...*", parse_mode="Markdown")
    b["hist"].append({"role": "user", "content": f"Старт 3v3! {b['p1_name']} vs {b['p2_name']}. Выдай команды, выведи первых покемонов и UI_DATA."})
    r = await llm.chat.completions.create(model=LLM_MODEL, messages=b["hist"], temperature=0.5)
    raw = r.choices[0].message.content
    b["hist"].append({"role": "assistant", "content": raw})
    txt, ui = parse_reply(raw)
    b["ui"], b["cap"] = ui, txt[:850]
    cap = f"{txt[:850]}\n\n⏳ **Ход №1:**\n🔵 {b['p1_name']}: ⏳ Думает...\n🔴 {b['p2_name']}: ⏳ Думает..."
    await c.message.delete()
    if ui:
        ph = BufferedInputFile(await make_arena(ui["p1_poke"], ui["p1_hp"], ui["p2_poke"], ui["p2_hp"]), filename="a.jpg")
        m = await bot.send_photo(c.message.chat.id, photo=ph, caption=cap, reply_markup=get_kb(c.message.chat.id, b), parse_mode="Markdown")
    else:
        m = await bot.send_message(c.message.chat.id, cap, reply_markup=get_kb(c.message.chat.id, b), parse_mode="Markdown")
    b["mid"] = m.message_id

@dp.callback_query(F.data.in_({"m1", "m2", "m3", "m4", "sw", "mg"}))
async def act_cb(c: types.CallbackQuery):
    mp = {"m1": "Атака 1", "m2": "Атака 2", "m3": "Атака 3", "m4": "Атака 4", "sw": "Смена покемона", "mg": "Мега-эволюция + Атака 1"}
    if await reg_act(c.message.chat.id, c.from_user.id, mp[c.data]):
        await c.answer(f"✅ Принято: {mp[c.data]}")
    else:
        await c.answer("Ты не в бою!", show_alert=True)

async def api_move(req):
    if req.method == "OPTIONS":
        return web.Response(headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type"})
    d = await req.json()
    ok = await reg_act(int(d["chat_id"]), int(d["user_id"]), d["action"])
    return web.json_response({"ok": ok}, headers={"Access-Control-Allow-Origin": "*"})

async def main():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="OK"))
    app.router.add_route("*", "/submit_move", api_move)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
