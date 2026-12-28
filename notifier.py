"""백엔드에서 받은 이벤트를 디스코드 메시지로 바꿔 보내는 곳."""
import json
import os

import discord

from reflection_ui import reflection_view

COLOR = 0xF5C542
FOOTER = "GSM 릴스 봇"

# 백엔드가 보내는 이벤트 종류
# 이름은 백엔드 enum DiscordEventType과 같아야 한다. (시각은 모두 KST)
LECTURE_SUBMITTED = "LECTURE_SUBMITTED"    # 월~수 강연 개설(접수)        → 학생회 채널
APPROVAL_REMINDER = "APPROVAL_REMINDER"    # 목 12:00~16:20 매시간         → 학생회 채널(미승인 강연 목록)
LECTURE_APPROVED = "LECTURE_APPROVED"      # 학생회 승인                   → 공개 채널 + 학년 역할
PRIVATE_LECTURE_OPENED = "PRIVATE_LECTURE_OPENED"  # 사설 강연 개설(승인 없음) → 공개 채널 + 대상 학년만 (비면 태그 없음)
LECTURE_NOT_OPENED = "LECTURE_NOT_OPENED"  # 목 16:20 승인 마감, 미승인    → 연사 DM
APPLICATION_OPENED = "APPLICATION_OPENED"  # 목 16:20 1차 신청 시작        → 공개 채널 + 학년 역할 (여러 강연이 한꺼번에 옴)
LECTURE_CONFIRMED = "LECTURE_CONFIRMED"    # 10명 도달(개설 확정)          → 공개 채널
APPLICATION_CLOSED = "APPLICATION_CLOSED"  # 금 16:20 1차 마감             → 담당 선생님 DM(1차 명단)
ADDITIONAL_RECRUITMENT_OPENED = "ADDITIONAL_RECRUITMENT_OPENED"  # 월 16:20 추가 모집 오픈       → 공개 채널 + 학년 역할
ADDITIONAL_RECRUITMENT_CLOSED = "ADDITIONAL_RECRUITMENT_CLOSED"  # 화 17:30 추가 모집 마감      → 담당 선생님 DM(최종 명단)
LECTURE_REMINDER = "LECTURE_REMINDER"      # 화 19:00 장소·최종 인원 공지  → 공개 채널 + 신청자 태그
NOTICE_CREATED = "NOTICE_CREATED"          # 공지 등록                     → 공개 채널 + 학년 역할
LECTURE_ENDED = "LECTURE_ENDED"            # 강의 종료                     → 연사 DM(소감 요청), 답장은 선생님께 전달

# 주간 일정 안내 문구 (KST)
APPROVAL_DEADLINE = "목요일 16:20"
ADDITIONAL_DEADLINE = "화요일 17:30"

# 소감 답장을 기다리는 연사 목록을 저장하는 파일 (봇을 재시작해도 유지되게)
REFLECTION_STORE = os.getenv("REFLECTION_STORE", "pending_reflections.json")

# 디스코드 글자 수 제한
CONTENT_LIMIT = 2000      # 일반 메시지
TITLE_LIMIT = 256         # 카드 제목
FIELD_VALUE_LIMIT = 1024  # 카드 필드 값
ROSTER_PER_EMBED = 4000   # 카드 하나에 넣을 명단 글자 수 (카드 전체 6000자 제한에 여유를 둔 값)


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


def _lecture_datetime(lecture):
    """강연 날짜 + 시간 → '10-27 19:30' (시간이 없으면 날짜만)"""
    date = _date(lecture.get("lectureDate"))
    time = lecture.get("lectureTime")
    return f"{date} {_time(time)}" if time else date


def _location(lecture):
    """장소 칸에 쓸 값: 라이브 전용이면 '라이브', 장소가 있으면 장소, 둘 다 아니면 None(칸을 뺀다)."""
    if lecture.get("liveOnly"):
        return "라이브"
    return lecture.get("location") or None


def _add_location(embed, lecture):
    location = _location(lecture)
    if location:
        embed.add_field(name="장소", value=location)


def _person(person):
    """학번이 있으면 '학번 이름', 없으면(선생님·졸업생) '이름'만."""
    student_number = person.get("studentNumber")
    name = person.get("name", "")
    return f"{student_number} {name}" if student_number else name


ATTENDANCE_LABELS = {"SEAT": "현장", "LIVE": "라이브"}


def _by_student_number(people):
    """학번순 정렬. 학번이 없는 사람(선생님·졸업생)은 뒤에 이름순으로."""
    return sorted(people, key=lambda p: (not p.get("studentNumber"), p.get("studentNumber") or "", p.get("name", "")))


def _chunk_lines(lines, limit, sep="\n"):
    """줄 목록을 limit 글자를 넘지 않는 덩어리들로 나눈다."""
    chunks, current = [], ""
    for line in lines:
        candidate = f"{current}{sep}{line}" if current else line
        if current and len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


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
            APPROVAL_REMINDER: self.approval_reminder,
            LECTURE_APPROVED: self.lecture_approved,
            PRIVATE_LECTURE_OPENED: self.private_lecture_opened,
            LECTURE_NOT_OPENED: self.lecture_not_opened,
            APPLICATION_OPENED: self.application_opened,
            LECTURE_CONFIRMED: self.lecture_confirmed,
            APPLICATION_CLOSED: self.application_closed,
            ADDITIONAL_RECRUITMENT_OPENED: self.additional_recruitment_opened,
            ADDITIONAL_RECRUITMENT_CLOSED: self.additional_recruitment_closed,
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
        content = self._grade_mentions(lecture) or None
        await self._send(self.public_channel_id, content=content, embed=embed)

    async def application_opened(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(
            lecture, "🔔신청이 시작됐어요!",
            description=f"**{lecture['title']}** 강연 신청이 시작됐습니다!",
        )
        content = self._grade_mentions(lecture) or None
        await self._send(self.public_channel_id, content=content, embed=embed)

    async def lecture_confirmed(self, event):
        lecture = event["lecture"]
        embed = self._lecture_embed(
            lecture, "✅릴레이 스터디 개설 확정!",
            description=f"**{lecture['title']}** 강연이 10명 이상 모여 개설 확정됐습니다!",
        )
        await self._send(self.public_channel_id, embed=embed)

    async def application_closed(self, event):
        lecture = event["lecture"]
        embed = self._base_embed(
            "📋1차 명단",
            f"**{lecture['title']}** 강연 신청이 마감됐습니다. 최종 신청자는 **{self._total_count(event) or 0}명**입니다.",
        )
        self._add_lecture_summary(embed, lecture)
        embeds = self._with_roster(embed, event)

        await self._send_teacher(embed=embeds[0])
        for extra in embeds[1:]:
            await self._send_teacher(embed=extra)

    async def lecture_reminder(self, event):
        lecture = event["lecture"]
        roster = event.get("roster", [])
        channel = await self._channel(self.public_channel_id)

        location = None if lecture.get("liveOnly") else lecture.get("location")  # 라이브는 모일 장소 안내를 뺀다
        count = self._total_count(event)
        lines = [f"**{lecture['title']}** 강연이 **{_time(lecture.get('lectureTime'))}**에 시작됩니다."]
        if location:
            lines.append(f"신청한 청취자들은 **{location}**(으)로 와주시길 바랍니다.")

        embed = self._base_embed("⏰릴레이 스터디가 곧 시작돼요!", "\n".join(lines))
        self._add_lecture_summary(embed, lecture)
        if count is not None:
            embed.add_field(name="최종 인원", value=f"{count}명")
        has_roster = "roster" in event or "liveRoster" in event
        embeds = self._with_roster(embed, event) if has_roster else [embed]

        # 멘션은 카드 안에 넣으면 알림이 안 가서 카드 위(content)에 멘션만 둔다.
        # 신청자가 많아 2000자를 넘으면 멘션을 여러 메시지로 나눠 보낸다.
        mentions = self._member_mentions(channel.guild, roster + event.get("liveRoster", []))  # 현장 + 라이브 신청자
        chunks = _chunk_lines(mentions, CONTENT_LIMIT, sep=" ") or [None]
        first = chunks[0]

        await channel.send(content=first, embed=embeds[0], allowed_mentions=self._allowed())
        for extra in embeds[1:]:
            await channel.send(embed=extra)
        for chunk in chunks[1:]:
            await channel.send(content=chunk, allowed_mentions=self._allowed())

    async def notice_created(self, event):
        notice = event["notice"]
        embed = self._base_embed(f"📢 {notice['title']}", notice.get("content", ""))
        mentions = " ".join(f"<@&{role_id}>" for role_id in self.grade_role_ids.values())
        content = mentions or None
        await self._send(self.public_channel_id, content=content, embed=embed)

    async def private_lecture_opened(self, event):
        """학생이 학생회 승인 없이 사설 강연을 열면 공개 채널에 알린다."""
        lecture = event["lecture"]
        embed = self._base_embed("🎤사설 강연이 개설되었어요")
        self._add_lecture_summary(embed, lecture)
        if self.front_url and lecture.get("id"):
            embed.add_field(name="강연 링크", value=f"👉[강연 보러 가기]({self.front_url}/lectures/{lecture['id']})",
                            inline=False)
        # 다른 이벤트와 달리 targetGrades가 비어 있으면 전 학년이 아니라 태그 없이 보낸다.
        content = self._grade_mentions(lecture, all_if_empty=False) or None
        await self._send(self.public_channel_id, content=content, embed=embed)

    # ---------- 주간 일정 (승인 마감 · 추가 모집) ----------

    async def approval_reminder(self, event):
        """목 12:00~16:20 매시간: 아직 승인/거절 안 된 강연을 학생회 채널에 다시 알린다."""
        lectures = event.get("lectures") or []
        if not lectures:
            return  # 미승인 강연이 없으면 보내지 않는다.

        embed = self._base_embed(
            "⏳승인 대기 중인 강연이 있어요",
            f"**{APPROVAL_DEADLINE}**까지 승인 또는 거절해 주세요.\n"
            "그때까지 처리되지 않은 강연은 이번 주에 개설되지 않습니다.",
        )
        lines = []
        for i, lecture in enumerate(lectures, start=1):
            speakers = ", ".join(_person(s) for s in lecture.get("speakers", []))
            line = f"{i}. {self._lecture_link(lecture)}"
            if speakers:
                line += f" · {speakers}"
            lines.append(line)
        for j, chunk in enumerate(_chunk_lines(lines, FIELD_VALUE_LIMIT)):
            embed.add_field(name=f"승인 대기 강연 ({len(lectures)}개)" if j == 0 else "\u200b",
                            value=chunk, inline=False)
        await self._send(self.council_channel_id, embed=embed)

    async def lecture_not_opened(self, event):
        """목 16:20까지 승인되지 않은 강연의 연사에게 이번 주 미개설을 알린다."""
        lecture = event["lecture"]
        channel = await self._channel(self.public_channel_id)
        guild = channel.guild

        embed = self._base_embed(
            lecture["title"][:TITLE_LIMIT],
            f"{APPROVAL_DEADLINE}까지 승인되지 않아 이번 주에는 강연이 개설되지 않았어요.\n"
            "다음 주 월~수에 다시 개설 신청할 수 있어요.",
        )
        not_found = []
        for speaker in lecture.get("speakers", []):
            member = self._find_speaker(guild, speaker)
            if member is None:
                not_found.append(_person(speaker))
                continue
            await member.send(embed=embed)

        if not_found:
            # DM을 못 보낸 연사는 학생회 채널에 알려서 직접 연락하도록 한다.
            notice = self._base_embed(
                lecture["title"][:TITLE_LIMIT],
                "디스코드에서 연사를 찾지 못해 미개설 안내를 보내지 못했습니다. 직접 연락 부탁드립니다.",
            )
            notice.add_field(name="찾지 못한 연사", value=", ".join(not_found)[:FIELD_VALUE_LIMIT], inline=False)
            await self._send(self.council_channel_id, embed=notice)

    async def additional_recruitment_opened(self, event):
        """월 16:20: 추가 모집을 연다."""
        lecture = event["lecture"]
        embed = self._lecture_embed(lecture, "📣추가 모집이 시작됐어요!",
                                    description=f"추가 모집을 시작합니다! 마감은 **{ADDITIONAL_DEADLINE}**이에요.",
                                    deadline=ADDITIONAL_DEADLINE)
        content = self._grade_mentions(lecture) or None
        await self._send(self.public_channel_id, content=content, embed=embed)

    async def additional_recruitment_closed(self, event):
        """화 17:30: 추가 모집 마감, 담당 선생님께 최종 명단(+ 추가된 인원, 빠진 인원)을 보낸다."""
        lecture = event["lecture"]
        description = f"**{lecture['title']}** 강연 추가 모집이 마감됐습니다. 최종 신청자는 **{self._total_count(event) or 0}명**입니다."
        changes = []
        if "added" in event:
            changes.append(f"추가 {len(event['added'])}명")
        if "removed" in event:
            changes.append(f"빠짐 {len(event['removed'])}명")
        if changes:
            description += f"\n({' · '.join(changes)})"

        embed = self._base_embed("📋최종 명단", description)
        self._add_lecture_summary(embed, lecture)
        embeds = self._with_roster(embed, event)  # 최종 명단
        last = embeds[-1]
        if "added" in event:
            last.add_field(name=f"추가된 인원 ({len(event['added'])}명)",
                           value=self._people_value(event["added"]), inline=False)
        if "removed" in event:
            last.add_field(name=f"빠진 인원 ({len(event['removed'])}명)",
                           value=self._people_value(event["removed"]), inline=False)

        await self._send_teacher(embed=embeds[0])
        for extra in embeds[1:]:
            await self._send_teacher(embed=extra)

    # ---------- 소감 자동화 ----------

    async def lecture_ended(self, event):
        """강의가 끝나면 연사에게 소감 요청 DM을 보내고, 답장을 기다리는 목록에 올린다.

        - 학생 연사: 서버 닉네임 '학번 이름'으로 찾는다.
        - 선생님 연사: 학번이 없고, 서버 닉네임 '이름T'로 찾는다.
        - 졸업생 연사: 학번도 없고 '이름T'로도 안 잡히면 졸업생으로 보고,
          디스코드로 추적할 수 없으니 수미쌤께 직접 부탁드린다.
        """
        lecture = event["lecture"]
        channel = await self._channel(self.public_channel_id)
        guild = channel.guild

        pending = self._load_pending()
        not_found = []   # 학번은 있는데 디스코드에서 못 찾은 학생
        graduates = []   # 학번이 없고 선생님 닉네임으로도 못 찾은 연사
        for speaker in lecture.get("speakers", []):
            member = self._find_speaker(guild, speaker)
            label = _person(speaker) if speaker.get("studentNumber") else f"{speaker.get('name', '')}T"

            if member is None:
                (not_found if speaker.get("studentNumber") else graduates).append(_person(speaker))
                continue

            embed = self._base_embed(
                lecture["title"][:TITLE_LIMIT],
                "강연 소감을 남겨 주세요.\n"
                "아래 버튼을 눌러 작성해 주시면 담당 선생님께 전달됩니다.",
            )
            embed.add_field(name="강연 일시", value=_lecture_datetime(lecture))
            _add_location(embed, lecture)
            await member.send(embed=embed, view=reflection_view(lecture["id"]))

            pending.setdefault(str(member.id), []).append({
                "lectureId": lecture.get("id"),
                "title": lecture["title"],
                "speaker": label,
            })
        self._save_pending(pending)

        if not_found:
            # 서버 닉네임이 '학번 이름'이 아니라 못 찾은 연사는 선생님께 알려서 직접 받도록 한다.
            embed = self._base_embed(
                lecture["title"][:TITLE_LIMIT],
                "연사 중 디스코드에서 찾지 못한 사람이 있어 소감 요청을 보내지 못했습니다.\n"
                "번거로우시겠지만 직접 소감 전달 연락 부탁드립니다.",
            )
            embed.add_field(name="찾지 못한 연사", value=", ".join(not_found)[:FIELD_VALUE_LIMIT], inline=False)
            await self._send_teacher(embed=embed)

        if graduates:
            embed = self._base_embed(
                lecture["title"][:TITLE_LIMIT],
                "선생님·졸업생은 추적이 불가능해 소감 요청을 보내지 못했습니다. 직접 연락 부탁드립니다.",
            )
            embed.add_field(name="선생님·졸업생 연사", value=", ".join(graduates)[:FIELD_VALUE_LIMIT], inline=False)
            await self._send_teacher(embed=embed)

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

        embed = self._base_embed("📝연사 소감", content)
        embed.add_field(name="강연 제목", value=request["title"], inline=False)
        embed.add_field(name="연사", value=request["speaker"] or "-")
        await self._send_teacher(embed=embed)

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

    async def _send_teacher(self, content=None, embed=None):
        if not self.teacher_user_id:
            raise ValueError("TEACHER_DISCORD_ID가 설정되지 않았습니다.")
        teacher = await self.bot.fetch_user(self.teacher_user_id)
        await teacher.send(content=content, embed=embed)

    # ---------- 공통 ----------

    @staticmethod
    def _base_embed(title, description=None):
        """모든 카드의 공통 양식: 노란 테두리 + 푸터 + 보낸 시각."""
        embed = discord.Embed(title=title, description=description, color=COLOR,
                              timestamp=discord.utils.utcnow())
        embed.set_footer(text=FOOTER)
        return embed

    def _lecture_embed(self, lecture, title, description=None, link_label="강연 신청하러 가기",
                       deadline=None):
        """강연 안내 카드. deadline을 주면 '신청 마감' 칸을 그 문구로 바꾼다."""
        embed = self._base_embed(title, description)
        speakers = ", ".join(s["name"] for s in lecture.get("speakers", [])) or "-"
        target_grades = lecture.get("targetGrades") or []
        target = f"{', '.join(map(str, target_grades))}학년" if target_grades else "전체"

        embed.add_field(name="강연 제목", value=lecture["title"], inline=False)
        embed.add_field(name="연사자", value=speakers)
        embed.add_field(name="대상자", value=target)
        _add_location(embed, lecture)
        embed.add_field(name="강연 일시", value=_date(lecture.get("lectureDate")))
        embed.add_field(name="신청 마감", value=deadline or _datetime(lecture.get("applicationDeadline")))
        if self.front_url and lecture.get("id"):
            label = "신청서 링크" if link_label.startswith("신청서") else "신청 링크"
            embed.add_field(name=label, value=f"👉[{link_label}]({self.front_url}/lectures/{lecture['id']})",
                            inline=False)
        return embed

    @staticmethod
    def _add_lecture_summary(embed, lecture):
        """리마인더·최종 명단 카드에 들어가는 강연 정보 (연사자 / 장소 / 강연 일시)."""
        speakers = ", ".join(_person(s) for s in lecture.get("speakers", [])) or "-"
        embed.add_field(name="강연 제목", value=lecture["title"], inline=False)
        embed.add_field(name="연사자", value=speakers[:FIELD_VALUE_LIMIT])
        _add_location(embed, lecture)
        embed.add_field(name="강연 일시", value=_lecture_datetime(lecture))

    def _with_roster(self, embed, event):
        """명단을 카드 필드로 넣는다. 길면 필드를 나누고, 카드 하나에 다 안 들어가면 이어지는 카드를 만든다.

        - liveRoster가 오면 '현장 신청자 (N명)' / '라이브 신청자 (N명)' 구역으로 나눠 학번순으로 보여준다. 빈 구역은 뺀다.
        - liveRoster가 없으면 예전처럼 roster만 '신청자 명단 (N명)'으로 보여준다.
        """
        roster = event.get("roster", [])
        if "liveRoster" in event:
            live = event["liveRoster"]
            sections = [(f"{label} ({len(people)}명)", _by_student_number(people))
                        for label, people in (("현장 신청자", roster), ("라이브 신청자", live)) if people]
        else:
            sections = [(f"신청자 명단 ({len(roster)}명)", roster)] if roster else []

        if not sections:
            embed.add_field(name="신청자 명단 (0명)", value="(신청자 없음)", inline=False)
            return [embed]

        fence = len("```\n\n```")
        embeds, current, used = [embed], embed, 0
        for title, people in sections:
            lines = [f"{i}. {_person(s)}" for i, s in enumerate(people, start=1)]
            fields = ["```\n" + chunk + "\n```" for chunk in _chunk_lines(lines, FIELD_VALUE_LIMIT - fence)]
            for i, value in enumerate(fields):
                if used and used + len(value) > ROSTER_PER_EMBED:
                    current = self._base_embed("신청자 명단 (이어서)")
                    embeds.append(current)
                    used = 0
                current.add_field(name=title if i == 0 else "\u200b", value=value, inline=False)
                used += len(value)
        return embeds

    def _grade_mentions(self, lecture, all_if_empty=True):
        """대상 학년 역할 멘션. targetGrades가 비면 all_if_empty에 따라 전 학년 또는 멘션 없음."""
        grades = lecture.get("targetGrades") or (list(self.grade_role_ids.keys()) if all_if_empty else [])
        mentions = [f"<@&{self.grade_role_ids[g]}>" for g in grades if g in self.grade_role_ids]
        return " ".join(mentions)

    def _lecture_link(self, lecture):
        """'강연 제목'을 프론트 강연 페이지 링크로 (주소가 없으면 제목만)."""
        title = lecture.get("title", "-")
        if self.front_url and lecture.get("id"):
            return f"[{title}]({self.front_url}/lectures/{lecture['id']})"
        return title

    @staticmethod
    def _total_count(event):
        """현장 + 라이브 인원. 둘 다 모르면 None(표시 안 함).

        - 현장: enrolledCount, 없으면 roster 길이
        - 라이브: liveCount, 없으면 liveRoster 길이
        """
        def count(count_key, roster_key):
            if event.get(count_key) is not None:
                return event[count_key]
            if roster_key in event:
                return len(event[roster_key])
            return None

        counts = [c for c in (count("enrolledCount", "roster"), count("liveCount", "liveRoster")) if c is not None]
        return sum(counts) if counts else None

    @staticmethod
    def _people_value(people):
        """사람 목록을 카드 칸 하나에 들어가게 쉼표로 잇는다. attendance가 있으면 이름 옆에 (현장)/(라이브). 비어 있으면 '없음'."""
        def label(p):
            kind = ATTENDANCE_LABELS.get(p.get("attendance"))
            return f"{_person(p)} ({kind})" if kind else _person(p)
        return (", ".join(label(p) for p in people) or "없음")[:FIELD_VALUE_LIMIT]

    def _find_speaker(self, guild, speaker):
        """학생은 닉네임 '학번 이름', 학번이 없으면(선생님) '이름T'로 찾는다. 못 찾으면 None."""
        if speaker.get("studentNumber"):
            return self._members_by_student_number(guild).get(speaker["studentNumber"])
        return self._find_teacher(guild, speaker.get("name", ""))

    @staticmethod
    def _members_by_student_number(guild):
        """서버 닉네임 '1111 000'에서 학번을 떼어 {학번: 멤버}로 만든다."""
        by_student_number = {}
        for member in guild.members:
            parts = member.display_name.split()
            if parts:
                by_student_number[parts[0]] = member
        return by_student_number

    @staticmethod
    def _find_teacher(guild, name):
        """선생님은 서버 닉네임이 '이름T' 형식이다. (띄어쓰기·소문자 t도 허용)"""
        if not name:
            return None
        targets = {f"{name}T", f"{name}t"}
        for member in guild.members:
            if member.display_name.replace(" ", "") in targets:
                return member
        return None

    def _member_mentions(self, guild, roster):
        """학번으로 신청자를 찾아 멘션한다. 못 찾은 사람은 명단에만 남는다."""
        members = self._members_by_student_number(guild)
        return [members[s["studentNumber"]].mention for s in roster if s.get("studentNumber") in members]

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
