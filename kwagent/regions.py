"""예측 영역과 대표 지점.

지점은 기상청 ASOS 주요 관측소 위치에 맞췄다. 영역 평균 = 지점 값의 단순 평균.
권역은 위도가 아니라 행정구역으로 나눈다(예: 안동은 위도 36.6°지만 경북 → 경상).
권역(2026-11-29 사용자 결정, 전력수요 권역과 맞춤): 수도권(서울·인천·경기), 강원권, 충청권(대전·세종·충남·충북),
호남권(전북·전남·광주), 경상권(경북·대구·경남·부산·울산). 강원은 중요도가 낮아 지점을 늘리지 않음(춘천·강릉·원주).
옛 '중부'(central) = 수도권+강원+충청 은 지난 기록 채점·표시용으로 남겨 둔다(2026-11-24~11-29 발표분).
제주는 전국 평균에만 들어간다. 옛 '남부권'(south) = 호남+경상+제주 는 지난 기록 표시용으로 남겨 둔다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Point:
    name: str
    stn: int        # 기상청 ASOS 지점번호 (관측 교체 시 사용)
    lat: float
    lon: float
    zone: str       # capital | gangwon | chungcheong | honam | yeongnam | jeju


POINTS: list[Point] = [
    # 중부권: 서울·인천·경기, 강원, 충북·충남·대전
    Point("서울", 108, 37.571, 126.966, "capital"),
    Point("인천", 112, 37.478, 126.625, "capital"),
    Point("수원", 119, 37.257, 126.983, "capital"),
    Point("춘천", 101, 37.903, 127.736, "gangwon"),
    Point("강릉", 105, 37.751, 128.891, "gangwon"),
    Point("원주", 114, 37.338, 127.947, "gangwon"),
    Point("청주", 131, 36.639, 127.441, "chungcheong"),
    Point("대전", 133, 36.372, 127.372, "chungcheong"),
    Point("서산", 129, 36.777, 126.494, "chungcheong"),
    Point("충주", 127, 36.970, 127.953, "chungcheong"),
    # 호남: 전북·전남·광주 (군산·정읍·남원은 2026-11-24 추가 — 서해안 눈·전북 내륙)
    Point("전주", 146, 35.822, 127.155, "honam"),
    Point("광주", 156, 35.173, 126.892, "honam"),
    Point("목포", 165, 34.817, 126.381, "honam"),
    Point("여수", 168, 34.739, 127.741, "honam"),
    Point("군산", 140, 36.005, 126.761, "honam"),
    Point("정읍", 245, 35.563, 126.866, "honam"),
    Point("남원", 247, 35.421, 127.397, "honam"),
    # 경상: 경북·대구·경남·부산·울산 (창원·구미는 2026-11-24 추가)
    Point("대구", 143, 35.878, 128.653, "yeongnam"),
    Point("안동", 136, 36.573, 128.707, "yeongnam"),
    Point("포항", 138, 36.032, 129.380, "yeongnam"),
    Point("부산", 159, 35.105, 129.032, "yeongnam"),
    Point("울산", 152, 35.582, 129.335, "yeongnam"),
    Point("진주", 192, 35.164, 128.040, "yeongnam"),
    Point("창원", 155, 35.170, 128.573, "yeongnam"),
    Point("구미", 279, 36.131, 128.321, "yeongnam"),
    # 제주: 전국 평균에만
    Point("제주", 184, 33.514, 126.530, "jeju"),
]

REGION_LABELS = {"korea": "전국", "capital": "수도권", "gangwon": "강원", "chungcheong": "충청", "honam": "호남",
                 "yeongnam": "경상", "central": "중부", "south": "남부권"}
REGION_ORDER = ("korea", "capital", "gangwon", "chungcheong", "honam", "yeongnam", "central", "south")
ZONES = {"capital": ("capital",), "gangwon": ("gangwon",), "chungcheong": ("chungcheong",),
         "honam": ("honam",), "yeongnam": ("yeongnam",),
         "central": ("capital", "gangwon", "chungcheong"),        # 옛 중부: 지난 기록 채점·표시용
         "south": ("honam", "yeongnam", "jeju")}                  # 옛 남부권: 지난 기록 표시용


def points_for(region: str) -> list[Point]:
    if region == "korea":
        return POINTS
    pts = [p for p in POINTS if p.zone in ZONES.get(region, ())]
    if not pts:
        raise ValueError(f"unknown region: {region}")
    return pts
