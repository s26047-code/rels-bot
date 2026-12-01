"""백엔드에서 받은 이벤트를 디스코드 메시지로 바꿔 보내는 곳."""
import json
import os

import discord

from reflection_ui import reflection_view

COLOR = 0xF5C542
FOOTER = "GSM 릴스 봇"

# 백엔드가 보내는 이벤트 종류
LECTURE_SUBMITTED = "LECTURE_SUBMITTED"    # 강의 개설(접수)       → 학생회 채널
LECTURE_APPROVED = "LECTURE_APPROVED"      # 학생회 승인           → 공개 채널 + 학년 역할
APPLICATION_OPENED = "APPLICATION_OPENED"  # 신청 시작 시각 도달   → 공개 채널 + 학년 역할
LECTURE_CONFIRMED = "LECTURE_CONFIRMED"    # 10명 도달(개설 확정)  → 공개 채널
APPLICATION_CLOSED = "APPLICATION_CLOSED"  # 신청 최종 마감        → 담당 선생님 DM(명단)
LECTURE_REMINDER = "LECTURE_REMINDER"      # 강의 시작 N분 전      → 공개 채널 + 신청자 태그
NOTICE_CREATED = "NOTICE_CREATED"          # 공지 등록             → 공개 채널 + 학년 역할
LECTURE_ENDED = "LECTURE_ENDED"            # 강의 종료             → 연사 DM(소감 요청), 답장은 선생님께 전달

# 소감 답장을 기다리는 연사 목록을 저장하는 파일 (봇을 재시작해도 유지되게)
REFLECTION_STORE = os.getenv("REFLECTION_STORE", "pending_reflections.json")


def _env_int(name):
    value = os.getenv(name)
    return int(value) if value else None


def _date(value):
    """'2026-10-27' → '10-27'"""
    return value[5:10] if value else "-"


def _time(value):
    """'19:30:00' → '19:30'"""
    return value[:5] if value else "-"


def _datetime(value):
    """'2026-10-26T23:55:00' → '10-26 23:55'"""
    return f"{value[5:10]} {value[11:16]}" if value else "-"


class Notifier:
    def __init__(self, bot):
        self.bot = bot
        self.council_channel_id = _env_int("COUNCIL_CHANNEL_ID")
        self.public_channel_id = _env_int("PUBLIC_CHANNEL_ID")
        self.teacher_user_id = _env_int("TEACHER_DISCORD_ID")
        self.front_url = os.getenv("FRONT_URL", "").rstrip("/")
        role_ids = [r.strip() for r in os.getenv("GRADE_ROLE_IDS", "").split(",") if r.strip()]
        self.grade_role_ids = {grade: int(role_id) for grade, role_id in enumerate(role_ids, start=1)}

        self.handlers = {
            LECTURE_SUBMITTED: self.lecture_submitted,
            LECTURE_APPROVED: self.lecture_approved,
            APPLICATION_OPENED: self.application_opened,
            LECTURE_CONFIRMED: self.lecture_confirmed,
            APPLICATION_CLOSED: self.application_closed,
            LECTURE_REMINDER: self.lecture_reminder,
            NOTICE_CREATED: self.notice_created,
            LECTURE_ENDED: self.lecture_ended,
        }

    async def handle(self, event):
        handler = self.handlers.get(event.get("type"))
        if handler is None:
            raise ValueError(f"알 수 없는 이벤트입니다: {event.get('type')}")
        await handler(event)

    # ---------- 이벤트별 메시지 ----------

    async def lecture_submitted(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(lecture, "📝새 강연 신청서가 접수됐어요!", link_label="신청서 확인하러 가기")
        await self._send(self.council_channel_id, embed=embed)

    async def lecture_approved(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(lecture, "✨새 릴레이 스터디가 등록됐어요!")
        await self._send(self.public_channel_id, content=self._grade_mentions(lecture), embed=embed)

    async def application_opened(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(
            lecture, "🔔신청이 시작됐어요!",
            description=f"**{lecture['title']}** 강연 신청이 시작됐습니다!",
        )
        await self._send(self.public_channel_id, content=self._grade_mentions(lecture), embed=embed)

    async def lecture_confirmed(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(
            lecture, "✅릴레이 스터디 개설 확정!",
            description=f"**{lecture['title']}** 강연이 10명 이상 모여 개설 확정됐습니다!",
        )
        await self._send(self.public_channel_id, content="릴레이 스터디 개설이 확정됐어요!", embed=embed)

    async def application_closed(self, event):
        lecture = event["lecture"]
        roster = event.get("roster", [])
        text = (
            f"📋 **{lecture['title']}** 최종 명단 ({len(roster)}명)\n"
            f"{_date(lecture.get('lectureDate'))} {_time(lecture.get('lectureTime'))} · "
            f"{lecture.get('location') or '-'}\n"
            f"{self._roster_block(roster)}"
        )
        await self._send_teacher(text)

    async def lecture_reminder(self, event):
        lecture = event["lecture"]
        roster = event.get("roster", [])
        channel = await self._channel(self.public_channel_id)

        mentions = self._member_mentions(channel.guild, roster)
        speaker = (lecture.get("speakers") or [{}])[0]
        header = (
            "# 릴레이스터디 안내\n"
            f"{' '.join(mentions)}\n\n"
            f"{speaker.get('studentNumber', '')} {speaker.get('name', '')} - {lecture['title']}이\n"
            f"{_time(lecture.get('lectureTime'))}분에 시작됩니다\n\n"
            f"신청한 청취자들은 {lecture.get('location') or '-'}으로 와주시길 바랍니다."
        )
        body = self._roster_block(roster)

        # 디스코드 메시지는 2000자 제한이라, 넘으면 명단을 따로 보낸다.
        if len(header) + len(body) + 2 <= 2000:
            await channel.send(f"{header}\n\n{body}", allowed_mentions=self._allowed())
        else:
            await channel.send(header, allowed_mentions=self._allowed())
            await channel.send(body)

    async def notice_created(self, event):
        notice = event["notice"]
        embed = discord.Embed(
            title=f"📢 {notice['title']}",
            description=notice.get("content", ""),
            color=COLOR,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text=FOOTER)
        content = " ".join(f"<@&{role_id}>" for role_id in self.grade_role_ids.values())
        await self._send(self.public_channel_id, content=content or None, embed=embed)

    # ---------- 소감 자동화 ----------

    async def lecture_ended(self, event):
        """강의가 끝나면 연사에게 소감 요청 DM을 보내고, 답장을 기다리는 목록에 올린다."""
        lecture = event["lecture"]
        channel = await self._channel(self.public_channel_id)
        members = self._members_by_student_number(channel.guild)

        pending = self._load_pending()
        not_found = []
        for speaker in lecture.get("speakers", []):
            member = members.get(speaker.get("studentNumber"))
            if member is None:
                not_found.append(f"{speaker.get('studentNumber', '')} {speaker.get('name', '')}")
                continue

            await member.send(
                f"🎤 **{lecture['title']}** 수고하셨습니다!\n"
                "아래 버튼을 눌러 강연 소감을 남겨 주시면 담당 선생님께 전달됩니다.",
                view=reflection_view(lecture["id"]),
            )
            pending.setdefault(str(member.id), []).append({
                "lectureId": lecture.get("id"),
                "title": lecture["title"],
                "speaker": f"{speaker.get('studentNumber', '')} {speaker.get('name', '')}",
            })
        self._save_pending(pending)

        if not_found:
            # 서버 닉네임이 '학번 이름'이 아니라 못 찾은 연사는 선생님께 알려서 직접 받도록 한다.
            await self._send_teacher(
                f"⚠️ **{lecture['title']}** 연사 중 디스코드에서 찾지 못해 소감 요청에 실패했습니다. "
                + ", ".join(not_found)
            )

    def find_pending(self, user_id, lecture_id):
        """이 연사가 이 강의의 소감을 아직 안 냈으면 요청 정보를, 아니면 None."""
        for request in self._load_pending().get(str(user_id), []):
            if request.get("lectureId") == lecture_id:
                return request
        return None

    async def submit_reflection(self, user_id, lecture_id, content):
        """입력 창에서 제출한 소감을 선생님께 전달하고 대기 목록에서 지운다."""
        pending = self._load_pending()
        waiting = pending.get(str(user_id), [])
        request = next((r for r in waiting if r.get("lectureId") == lecture_id), None)
        if request is None:
            return False

        await self._send_teacher(f"📝 **{request['title']}** 연사 소감 ({request['speaker']})\n{content}")

        waiting.remove(request)
        if not waiting:
            pending.pop(str(user_id))
        self._save_pending(pending)
        return True

    @staticmethod
    def _load_pending():
        try:
            with open(REFLECTION_STORE, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    @staticmethod
    def _save_pending(pending):
        with open(REFLECTION_STORE, "w", encoding="utf-8") as f:
            json.dump(pending, f, ensure_ascii=False, indent=2)

    async def _send_teacher(self, text):
        if not self.teacher_user_id:
            raise ValueError("TEACHER_DISCORD_ID가 설정되지 않았습니다.")
        teacher = await self.bot.fetch_user(self.teacher_user_id)
        await teacher.send(text)

    # ---------- 공통 ----------

    def _lecture_embed(self, lecture, title, description=None, link_label="강연 신청하러 가기"):
        embed = discord.Embed(title=title, description=description, color=COLOR,
                              timestamp=discord.utils.utcnow())
        speakers = ", ".join(s["name"] for s in lecture.get("speakers", [])) or "-"
        target_grades = lecture.get("targetGrades") or []
        target = f"{', '.join(map(str, target_grades))}학년" if target_grades else "전체"

        embed.add_field(name="강연 제목", value=lecture["title"], inline=False)
        embed.add_field(name="연사자", value=speakers)
        embed.add_field(name="대상자", value=target)
        embed.add_field(name="장소", value=lecture.get("location") or "-")
        embed.add_field(name="강연 일시", value=_date(lecture.get("lectureDate")))
        embed.add_field(name="신청 마감", value=_datetime(lecture.get("applicationDeadline")))
        if self.front_url and lecture.get("id"):
            label = "신청서 링크" if link_label.startswith("신청서") else "신청 링크"
            embed.add_field(name=label, value=f"👉[{link_label}]({self.front_url}/lectures/{lecture['id']})",
                            inline=False)
        embed.set_footer(text=FOOTER)
        return embed

    def _grade_mentions(self, lecture):
        grades = lecture.get("targetGrades") or list(self.grade_role_ids.keys())
        mentions = [f"<@&{self.grade_role_ids[g]}>" for g in grades if g in self.grade_role_ids]
        return " ".join(mentions) or None

    @staticmethod
    def _members_by_student_number(guild):
        """서버 닉네임 '1111 000'에서 학번을 떼어 {학번: 멤버}로 만든다."""
        by_student_number = {}
        for member in guild.members:
            parts = member.display_name.split()
            if parts:
                by_student_number[parts[0]] = member
        return by_student_number

    def _member_mentions(self, guild, roster):
        """학번으로 신청자를 찾아 멘션한다. 못 찾은 사람은 명단에만 남는다."""
        members = self._members_by_student_number(guild)
        return [members[s["studentNumber"]].mention for s in roster if s.get("studentNumber") in members]

    @staticmethod
    def _roster_block(roster):
        if not roster:
            return "```\n(신청자 없음)\n```"
        lines = [f"{i}. {s.get('studentNumber', '')} {s.get('name', '')}" for i, s in enumerate(roster, start=1)]
        return "```\n" + "\n".join(lines) + "\n```"

    @staticmethod
    def _allowed():
        return discord.AllowedMentions(everyone=False, roles=True, users=True)

    async def _channel(self, channel_id):
        if not channel_id:
            raise ValueError("채널 ID가 설정되지 않았습니다.")
        return self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)

    async def _send(self, channel_id, content=None, embed=None):
        channel = await self._channel(channel_id)
        await channel.send(content=content, embed=embed, allowed_mentions=self._allowed())
