"""공시 제목으로 자금조달·지배구조 변경 공시를 가려낸다.

리스크레이더(SSAFY 최종 프로젝트)의 분류 규칙 가운데 세 유형만 파이썬으로 옮겼다.
- 제목은 공백과 가운뎃점을 지우고, 앞 대괄호 접두어([기재정정] 등)를 떼고 비교한다.
- 포함 키워드는 모두 있어야 하고, 제외 키워드는 하나라도 있으면 뺀다.
- 거래소(시장본부)가 낸 공시는 회사 공시가 아니므로 뺀다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CONVERTIBLE_BOND = "전환사채 등 발행"
CAPITAL_INCREASE = "유상증자 결정"
MAJOR_SHAREHOLDER_CHANGE = "최대주주 변경"

EXCHANGE_FILERS = frozenset({"유가증권시장본부", "코스닥시장본부", "코넥스시장본부"})
CORRECTION_PREFIXES = frozenset({"기재정정", "첨부정정", "첨부추가", "정정명령부과"})
WITHDRAWAL_WORD = "철회"
CORRECTION_ORDER = "정정명령부과"

_IGNORED = re.compile(r"[\s　ㆍ·•‧・∙]+")


@dataclass(frozen=True)
class Rule:
    event_type: str
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    priority: int


# 리스크레이더 classification_rule 시드와 같은 키워드 (priority가 큰 규칙이 먼저)
RULES: tuple[Rule, ...] = (
    Rule(MAJOR_SHAREHOLDER_CHANGE, ("최대주주변경",), ("소유주식변동신고서", "담보", "해제", "취소"), 33),
    Rule(CONVERTIBLE_BOND, ("사채권발행결정",), ("종속회사", "자회사"), 32),
    Rule(CONVERTIBLE_BOND, ("전환사채발행결정",), ("종속회사", "자회사"), 32),
    Rule(CONVERTIBLE_BOND, ("CB발행결정",), ("종속회사", "자회사"), 32),
    Rule(CAPITAL_INCREASE, ("유상증자", "결정"), ("가액", "종속회사", "자회사", "결과", "무상증자", "판결", "가처분"), 31),
)


def compact(text: str | None) -> str:
    return _IGNORED.sub("", text or "")


@dataclass(frozen=True)
class Title:
    prefixes: tuple[str, ...]
    body: str

    @property
    def is_correction(self) -> bool:
        return any(p in CORRECTION_PREFIXES for p in self.prefixes)


def split_title(title: str) -> Title:
    rest = compact(title)
    prefixes: list[str] = []
    while rest.startswith("["):
        close = rest.find("]")
        if close < 0:
            break
        prefixes.append(rest[1:close])
        rest = rest[close + 1 :]
    return Title(tuple(prefixes), rest)


def match(body: str) -> str | None:
    for rule in RULES:
        if all(k in body for k in rule.include) and not any(k in body for k in rule.exclude):
            return rule.event_type
    return None


def withdrawn_name(body: str) -> str:
    """철회 공시 제목에서 원 공시명을 뽑는다.

    기타주요경영사항(유상증자결정(제3자배정)철회) -> 유상증자결정(제3자배정)
    기타주요경영사항(전환사채권발행결정-철회) -> 전환사채권발행결정
    """
    end = body.find(WITHDRAWAL_WORD)
    depth, start = 0, -1
    for i in range(end - 1, -1, -1):
        c = body[i]
        if c == ")":
            depth += 1
        elif c == "(":
            if depth == 0:
                start = i
                break
            depth -= 1
    return body[start + 1 : end].rstrip("-_:")


@dataclass(frozen=True)
class Classified:
    kind: str  # "event" | "withdrawal" | "none"
    event_type: str | None
    is_correction: bool
    body: str


def classify(title: str, filer: str | None) -> Classified:
    t = split_title(title)
    if (filer or "") in EXCHANGE_FILERS or t.body.startswith(CORRECTION_ORDER):
        return Classified("none", None, t.is_correction, t.body)
    if WITHDRAWAL_WORD in t.body:
        origin = withdrawn_name(t.body)
        event_type = match(origin) if origin and not t.is_correction else None
        return Classified("withdrawal" if event_type else "none", event_type, t.is_correction, origin)
    event_type = match(t.body)
    return Classified("event" if event_type else "none", event_type, t.is_correction, t.body)
