"""백엔드 없이 봇 알림을 테스트하는 스크립트.

사용법 (봇을 먼저 켜 둔 상태에서):
    python test_send.py LECTURE_APPROVED
    python test_send.py all           # 모든 이벤트 (주간 일정 순서대로)
    python test_send.py LONG_ROSTER   # 명단이 길 때 카드가 나눠지는지 확인

LECTURE_ENDED 하나로 아래 메시지가 전부 온다.
    - 1213 이다원  → 소감 요청 DM (버튼 눌러 제출하면 수미쌤께 '연사 소감' 카드)
    - 9999 없는학생 → 수미쌤께 '찾지 못한 연사' 카드
    - 박졸업(학번 없음) → 수미쌤께 '선생님·졸업생' 카드

LECTURE_NOT_OPENED도 1213 이다원에게 DM이 가고, 9999 없는학생은 학생회 채널에 '찾지 못한 연사' 카드가 온다.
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
# 강연 종료용: 소감 요청 / 못 찾은 학생 / 선생님·졸업생 안내가 한 번에 다 오도록 연사를 섞는다.
ENDED_LECTURE = {
    **LECTURE,
    "speakers": [
        {"name": "이다원", "studentNumber": "1213"},
        {"name": "없는학생", "studentNumber": "9999"},
        {"name": "박졸업"},
    ],
}
# 목요일 승인 마감 전 미승인 강연 목록용
PENDING_LECTURE = {
    **LECTURE,
    "id": 2,
    "title": "백엔드 입문: Spring 한 시간 만에 맛보기",
    "speakers": [{"name": "김선생"}],
}
# 미개설 안내용: 찾는 연사 + 못 찾는 연사
NOT_OPENED_LECTURE = {
    **PENDING_LECTURE,
    "speakers": [{"name": "이다원", "studentNumber": "1213"}, {"name": "없는학생", "studentNumber": "9999"}],
}
# 1차 명단: 현장(좌석 확정) / 라이브. 일부러 학번순이 아니게 넣어서 정렬되는지 본다.
ROSTER = [
    {"studentNumber": "2103", "name": "김동현"},
    {"studentNumber": "1101", "name": "강민우"},
]
LIVE_ROSTER = [
    {"studentNumber": "3201", "name": "최유나"},
    {"studentNumber": "1102", "name": "곽민서"},
]
# 최종 명단: 라이브 1102 곽민서가 빠지고, 현장 3105 박서연 · 라이브 이졸업이 추가된 상황
FINAL_ROSTER = [
    {"studentNumber": "1101", "name": "강민우"},
    {"studentNumber": "2103", "name": "김동현"},
    {"studentNumber": "3105", "name": "박서연"},
]
FINAL_LIVE_ROSTER = [
    {"name": "이졸업"},
    {"studentNumber": "3201", "name": "최유나"},
]

SAMPLES = {
    "LECTURE_SUBMITTED": {"type": "LECTURE_SUBMITTED", "lecture": LECTURE},
    "APPROVAL_REMINDER": {"type": "APPROVAL_REMINDER", "lectures": [LECTURE, PENDING_LECTURE]},
    "LECTURE_APPROVED": {"type": "LECTURE_APPROVED", "lecture": LECTURE},
    # 사설 강연: 2학년만 태그된다. 대상 학년이 비면 태그 없이 오는지는 PRIVATE_NO_TAG로 확인
    "PRIVATE_LECTURE_OPENED": {"type": "PRIVATE_LECTURE_OPENED",
                               "lecture": {**LECTURE, "id": 3, "title": "사설: 알고리즘 같이 풀기", "targetGrades": [2]}},
    "LECTURE_NOT_OPENED": {"type": "LECTURE_NOT_OPENED", "lecture": NOT_OPENED_LECTURE},
    "APPLICATION_OPENED": {"type": "APPLICATION_OPENED", "lecture": LECTURE},
    "LECTURE_CONFIRMED": {"type": "LECTURE_CONFIRMED", "lecture": LECTURE},
    "APPLICATION_CLOSED": {"type": "APPLICATION_CLOSED", "lecture": LECTURE,
                           "roster": ROSTER, "liveRoster": LIVE_ROSTER, "enrolledCount": 2, "liveCount": 2},
    # 명단 없이 인원 수만 온다. (카드에는 인원을 표시하지 않음)
    "ADDITIONAL_RECRUITMENT_OPENED": {"type": "ADDITIONAL_RECRUITMENT_OPENED", "lecture": LECTURE,
                                      "enrolledCount": 2, "liveCount": 2},
    "ADDITIONAL_RECRUITMENT_CLOSED": {"type": "ADDITIONAL_RECRUITMENT_CLOSED", "lecture": LECTURE,
                                      "roster": FINAL_ROSTER, "liveRoster": FINAL_LIVE_ROSTER,
                                      "enrolledCount": 3, "liveCount": 2,
                                      "added": [{"studentNumber": "3105", "name": "박서연", "attendance": "SEAT"},
                                                {"name": "이졸업", "attendance": "LIVE"}],
                                      "removed": [{"studentNumber": "1102", "name": "곽민서", "attendance": "LIVE"}]},
    "LECTURE_REMINDER": {"type": "LECTURE_REMINDER", "lecture": LECTURE,
                         "roster": FINAL_ROSTER, "liveRoster": FINAL_LIVE_ROSTER,
                         "enrolledCount": 3, "liveCount": 2},
    "NOTICE_CREATED": {"type": "NOTICE_CREATED",
                       "notice": {"title": "테스트 공지", "content": "공지 내용이 이렇게 보입니다."}},
    # 연사 학번을 내 서버 닉네임 학번으로 바꾸면 소감 요청 DM이 나에게 온다.
    "LECTURE_ENDED": {"type": "LECTURE_ENDED", "lecture": ENDED_LECTURE},
}

# all에는 안 들어가는 추가 테스트
EXTRA = {
    # 라이브 전용 강연: 모든 카드의 장소 칸이 '라이브'로 나오는지 확인
    # 라이브 전용 강연은 현장 구역 없이 라이브 구역만 나온다.
    "LIVE_ONLY": {"type": "LECTURE_REMINDER", "liveRoster": FINAL_LIVE_ROSTER,
                  "lecture": {**{k: v for k, v in LECTURE.items() if k != "location"}, "liveOnly": True}},
    # 장소가 없는 일반 강연: 장소 칸이 빠지는지 확인
    "NO_LOCATION": {"type": "LECTURE_APPROVED", "lecture": {k: v for k, v in LECTURE.items() if k != "location"}},
    # liveRoster가 없는 예전 형식: '신청자 명단'으로 roster만 나오는지 확인 (하위 호환)
    # 1차 명단이 없던 강연의 최종 명단: added/removed가 빠져서 명단만 나온다.
    "FINAL_NO_CHANGES": {"type": "ADDITIONAL_RECRUITMENT_CLOSED", "lecture": LECTURE,
                         "roster": FINAL_ROSTER, "liveRoster": FINAL_LIVE_ROSTER, "enrolledCount": 3, "liveCount": 2},
    "OLD_ROSTER": {"type": "APPLICATION_CLOSED", "lecture": LECTURE, "roster": FINAL_ROSTER},
    "PRIVATE_NO_TAG": {"type": "PRIVATE_LECTURE_OPENED",
                       "lecture": {**LECTURE, "id": 3, "title": "사설: 알고리즘 같이 풀기", "targetGrades": []}},
    # 신청자 150명: 명단 칸이 나눠지고 '(이어서)' 카드가 따로 오는지 확인 (가짜 학번이라 멘션은 안 감)
    "LONG_ROSTER": {"type": "LECTURE_REMINDER", "lecture": LECTURE,
                    "roster": [{"studentNumber": f"9{i:03d}", "name": f"테스트{i}"} for i in range(1, 151)]},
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
    targets = SAMPLES.values() if name == "all" else [{**SAMPLES, **EXTRA}[name]]
    for event in targets:
        send(event)
