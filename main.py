import json
import os

import aiohttp
import discord
from aiohttp import web
from discord.ext import commands
from dotenv import load_dotenv

from notifier import Notifier
from reflection_ui import WriteReflectionButton

# .env 파일 불러오기
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:3000")
BOT_API_TOKEN = os.getenv("BOT_API_TOKEN")          # 백엔드가 이벤트를 보낼 때 함께 보내는 비밀값
BOT_HTTP_PORT = int(os.getenv("BOT_HTTP_PORT", "8081"))
CONTROL_CHANNEL_ID = int(os.getenv("CONTROL_CHANNEL_ID") or 0)   # 명령어를 받는 유일한 채널
BOT_STATE_STORE = os.getenv("BOT_STATE_STORE", "bot_state.json")  # 중지 상태 저장 파일


def load_paused() -> bool:
    try:
        with open(BOT_STATE_STORE, encoding="utf-8") as f:
            return json.load(f).get("paused", False)
    except FileNotFoundError:
        return False


def save_paused(paused: bool):
    with open(BOT_STATE_STORE, "w", encoding="utf-8") as f:
        json.dump({"paused": paused}, f)

# 봇 권한 설정
intents = discord.Intents.default()
intents.message_content = True
intents.members = True  # 학번 닉네임으로 신청자를 찾을 때 필요


class RelsBot(commands.Bot):
    async def setup_hook(self):
        """봇이 켜질 때 백엔드 이벤트를 받는 HTTP 서버도 같이 연다."""
        self.notifier = Notifier(self)
        self.paused = load_paused()
        # 봇을 재시작해도 예전에 보낸 '소감 작성하기' 버튼이 눌리게 등록
        self.add_dynamic_items(WriteReflectionButton)

        app = web.Application()
        app.router.add_post("/events", self.handle_event)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", BOT_HTTP_PORT).start()
        print(f"이벤트 수신 서버가 {BOT_HTTP_PORT}번 포트에서 열렸습니다")

    async def handle_event(self, request):
        if not BOT_API_TOKEN or request.headers.get("X-Bot-Token") != BOT_API_TOKEN:
            return web.json_response({"error": "unauthorized"}, status=401)

        try:
            event = await request.json()
        except Exception:
            return web.json_response({"error": "JSON 형식이 아닙니다."}, status=400)

        # !중지 상태면 알림을 보내지 않고 버린다. (재개해도 나중에 몰아서 보내지 않는다)
        if self.paused:
            print(f"중지 상태라 알림을 보내지 않았습니다: {event.get('type')}")
            return web.json_response({"ok": True, "skipped": "paused"})

        await self.wait_until_ready()
        try:
            await self.notifier.handle(event)
        except (ValueError, KeyError) as e:
            return web.json_response({"error": f"잘못된 이벤트: {e}"}, status=400)
        except Exception as e:
            print(f"이벤트 처리 실패 ({event.get('type')}): {e!r}")
            return web.json_response({"error": str(e)}, status=500)

        return web.json_response({"ok": True})


bot = RelsBot(command_prefix="!", intents=intents)


async def fetch_lectures(size: int = 10) -> list[dict]:
    """백엔드에서 강의 목록을 가져온다. (/api/lectures/discord 는 인증 없이 열려 있음)"""
    url = f"{BACKEND_URL}/api/lectures/discord"
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params={"size": size}) as resp:
            resp.raise_for_status()
            data = await resp.json()
            return data.get("content", [])


@bot.event
async def on_ready():
    print(f"{bot.user} 온라인 상태입니다 (백엔드: {BACKEND_URL}, 중지 상태: {bot.paused})")


@bot.check
async def only_in_control_channel(ctx):
    """모든 명령어는 CONTROL_CHANNEL_ID 채널에서만 받는다. 설정이 비어 있으면 어디서도 받지 않는다."""
    return CONTROL_CHANNEL_ID != 0 and ctx.channel.id == CONTROL_CHANNEL_ID


@bot.event
async def on_command_error(ctx, error):
    # 다른 채널에서 친 명령어나 없는 명령어는 아무 반응 없이 무시한다.
    if isinstance(error, (commands.CheckFailure, commands.CommandNotFound)):
        return
    raise error


@bot.command()
async def 중지(ctx):
    bot.paused = True
    save_paused(True)
    await ctx.send("⏸️ 자동 알림을 중지했어요. 그동안 들어온 알림은 보내지 않아요. 다시 켜려면 `!재개`")


@bot.command()
async def 재개(ctx):
    bot.paused = False
    save_paused(False)
    await ctx.send("▶️ 자동 알림을 다시 시작했어요.")


@bot.command()
async def 상태(ctx):
    await ctx.send("⏸️ 지금은 자동 알림이 중지돼 있어요." if bot.paused else "▶️ 자동 알림이 동작 중이에요.")


@bot.command()
async def 안녕(ctx):
    await ctx.send("안녕하세요! 저는 Rels Bot입니다.")


@bot.command()
async def 릴스(ctx):
    """백엔드 연결 테스트: 최근 강의 목록을 보여준다."""
    try:
        lectures = await fetch_lectures()
    except Exception as e:
        await ctx.send(f"백엔드에서 강의 목록을 가져오지 못했어요: `{e}`")
        return

    if not lectures:
        await ctx.send("등록된 강의가 없어요.")
        return

    embed = discord.Embed(title="📚 최근 릴레이 스터디", color=0xF5C542)
    for lecture in lectures:
        speakers = ", ".join(s["name"] for s in lecture.get("speakers", [])) or lecture.get("creatorName", "-")
        embed.add_field(
            name=lecture["title"],
            value=(
                f"연사자 {speakers} · 장소 {lecture.get('lectureLocation') or '-'}\n"
                f"일시 {lecture.get('lectureDate')} {str(lecture.get('lectureTime') or '')[:5]} · "
                f"신청 {lecture.get('enrolledCount', 0)}명 · {lecture.get('lectureStatus')}"
            ),
            inline=False,
        )
    await ctx.send(embed=embed)


bot.run(TOKEN)
