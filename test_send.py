"""백엔드 없이 봇 알림을 테스트하는 스크립트.

사용법 (봇을 먼저 켜 둔 상태에서):
    python test_send.py LECTURE_APPROVED
    python test_send.py all
"""
import json
import os
import sys
import urllib.error
import urllib.request

from dotenv import load_dotenv

load_dotenv()

URL = f"http://localhost:{os.getenv('BOT_HTTP_PORT', '8081')}/events"
TOKEN = os.getenv("BOT_API_TOKEN", "")

LECTURE = {
    "id": 1,
    "title": "내가 AI 쓰는법 / 돌리는법",
    "speakers": [{"name": "이다원", "studentNumber": "1213"}],
    "targetGrades": [],
    "location": "컴플렉스존",
    "lectureDate": "2026-12-08",
    "lectureTime": "19:30:00",
    "applicationDeadline": "2026-12-05T23:55:00",
}
ROSTER = [
    {"studentNumber": "1101", "name": "강민우"},
    {"studentNumber": "1102", "name": "곽민서"},
    {"studentNumber": "2103", "name": "김동현"},
]

SAMPLES = {
    "LECTURE_SUBMITTED": {"type": "LECTURE_SUBMITTED", "lecture": LECTURE},
    "LECTURE_APPROVED": {"type": "LECTURE_APPROVED", "lecture": LECTURE},
    "APPLICATION_OPENED": {"type": "APPLICATION_OPENED", "lecture": LECTURE},
    "LECTURE_CONFIRMED": {"type": "LECTURE_CONFIRMED", "lecture": LECTURE},
    "APPLICATION_CLOSED": {"type": "APPLICATION_CLOSED", "lecture": LECTURE, "roster": ROSTER},
    "LECTURE_REMINDER": {"type": "LECTURE_REMINDER", "lecture": LECTURE, "roster": ROSTER},
    "NOTICE_CREATED": {"type": "NOTICE_CREATED",
                       "notice": {"title": "테스트 공지", "content": "공지 내용이 이렇게 보입니다."}},
    # 연사 학번을 내 서버 닉네임 학번으로 바꾸면 소감 요청 DM이 나에게 온다.
    "LECTURE_ENDED": {"type": "LECTURE_ENDED", "lecture": LECTURE},
}


def send(event):
    request = urllib.request.Request(
        URL,
        data=json.dumps(event).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Bot-Token": TOKEN},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            print(event["type"], response.status, response.read().decode())
    except urllib.error.HTTPError as e:
        print(event["type"], e.code, e.read().decode())


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "all"
    targets = SAMPLES.values() if name == "all" else [SAMPLES[name]]
    for event in targets:
        send(event)
