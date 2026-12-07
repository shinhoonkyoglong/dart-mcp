"""DART 공시 조회 MCP 서버.

Tool 3개를 제공한다.
- find_company: 회사 이름 -> DART 고유번호
- recent_disclosures: 최근 공시 목록 (원문 링크 포함)
- check_funding_repeat: 최근 1년 전환사채·유상증자·최대주주 변경 반복 여부 (리스크레이더 v2 규칙)

모든 결과에 원문 링크를 붙이고, 근거를 찾지 못하면 found=False와 함께 '확인되지 않습니다'를 돌려준다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import classify as cl
from .dart_client import DartClient, DartError

FUNDING_TYPES = (cl.CONVERTIBLE_BOND, cl.CAPITAL_INCREASE, cl.MAJOR_SHAREHOLDER_CHANGE)
FUNDING_REPEAT_MIN = 3
FUNDING_REPEAT_SCORE = 20
MAX_DAYS = 365 * 3
MAX_LIST = 50

INSTRUCTIONS = """DART(금융감독원 전자공시) 조회 도구입니다.
- 회사 이름만 알면 먼저 find_company로 corp_code를 찾으세요.
- 답할 때는 Tool 결과의 url을 근거로 함께 보여 주세요.
- Tool 결과에 없는 사실은 추측하지 말고 '확인되지 않습니다'라고 답하세요.
- found가 false면 그 이유(message)를 그대로 전하세요."""


def _not_found(message: str, **extra: Any) -> dict[str, Any]:
    return {"found": False, "message": f"확인되지 않습니다: {message}", **extra}


def _parse_date(value: str | None) -> date:
    if not value:
        return date.today()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise ValueError("as_of는 YYYY-MM-DD 또는 YYYYMMDD 형식이어야 합니다")


def create_server(client: DartClient | None = None) -> MCPServer:
    server = MCPServer("dart-disclosure", instructions=INSTRUCTIONS, version="0.1.0")
    holder: dict[str, DartClient] = {}

    def dart() -> DartClient:
        if client is not None:
            return client
        if "c" not in holder:
            holder["c"] = DartClient()
        return holder["c"]

    @server.tool()
    def find_company(name: str) -> dict[str, Any]:
        """회사 이름으로 DART 고유번호(corp_code)를 찾는다. 상장사를 먼저, 최대 10곳을 돌려준다.

        Args:
            name: 회사 이름 (예: 삼성전자). 공백은 무시한다.
        """
        try:
            companies = dart().companies()
        except DartError as e:
            return _not_found(str(e))
        q = cl.compact(name).lower()
        if not q:
            return _not_found("회사 이름이 비어 있습니다")
        exact = [c for c in companies if cl.compact(c.corp_name).lower() == q]
        partial = [c for c in companies if q in cl.compact(c.corp_name).lower() and c not in exact]
        hits = sorted(exact, key=lambda c: c.stock_code is None) + sorted(partial, key=lambda c: (c.stock_code is None, len(c.corp_name)))
        if not hits:
            return _not_found(f"'{name}'와 일치하는 회사를 DART 고유번호 목록에서 찾지 못했습니다")
        return {
            "found": True,
            "companies": [
                {"corp_code": c.corp_code, "corp_name": c.corp_name, "stock_code": c.stock_code, "listed": c.stock_code is not None}
                for c in hits[:10]
            ],
        }

    @server.tool()
    def recent_disclosures(corp_code: str, days: int = 90, keyword: str | None = None) -> dict[str, Any]:
        """회사의 최근 공시 목록을 최신순으로 돌려준다 (최대 50건). 각 공시에 DART 원문 링크(url)가 붙는다.

        Args:
            corp_code: DART 고유번호 8자리 (find_company로 찾는다)
            days: 오늘부터 며칠 전까지 볼지 (1~1095, 기본 90)
            keyword: 제목에 이 단어가 든 공시만 (공백 무시, 예: 유상증자)
        """
        days = max(1, min(int(days), MAX_DAYS))
        end = date.today()
        start = end - timedelta(days=days)
        try:
            items = dart().disclosures(corp_code, start, end)
        except DartError as e:
            return _not_found(str(e))
        if keyword:
            k = cl.compact(keyword)
            items = [d for d in items if k in cl.compact(d.title)]
        if not items:
            what = f"제목에 '{keyword}'가 든 " if keyword else ""
            return _not_found(f"{start}~{end} 기간에 {what}공시가 없습니다", corp_code=corp_code)
        items = sorted(items, key=lambda d: (d.rcept_date, d.rcept_no), reverse=True)
        return {
            "found": True,
            "corp_code": corp_code,
            "corp_name": items[0].corp_name,
            "period": f"{start}~{end}",
            "total": len(items),
            "disclosures": [
                {"date": str(d.rcept_date), "title": d.title.strip(), "filer": d.filer, "url": d.url}
                for d in items[:MAX_LIST]
            ],
        }

    @server.tool()
    def check_funding_repeat(corp_code: str, as_of: str | None = None) -> dict[str, Any]:
        """최근 1년 동안 전환사채 발행, 유상증자 결정, 최대주주 변경 공시가 반복됐는지 확인한다.

        리스크레이더의 점수 규칙 v2: 세 유형을 합쳐 3건 이상이면 '자금조달 반복'으로 20점을 더한다.
        정정 공시는 원 공시와 겹치지 않게 세지 않고, 철회된 공시는 뺀다. 날짜는 공시 접수일 기준이다.

        Args:
            corp_code: DART 고유번호 8자리
            as_of: 기준일 (YYYY-MM-DD, 비우면 오늘). 기준일 포함 직전 1년을 본다
        """
        try:
            d = _parse_date(as_of)
        except ValueError as e:
            return _not_found(str(e))
        since = d.replace(year=d.year - 1) if not (d.month == 2 and d.day == 29) else d - timedelta(days=365)
        try:
            items = dart().disclosures(corp_code, since + timedelta(days=1), d)
        except DartError as e:
            return _not_found(str(e))

        counted: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for x in sorted(items, key=lambda x: (x.rcept_date, x.rcept_no)):
            c = cl.classify(x.title, x.filer)
            row = {"date": str(x.rcept_date), "type": c.event_type, "title": x.title.strip(), "url": x.url}
            if c.kind == "event" and c.event_type in FUNDING_TYPES:
                if c.is_correction:
                    excluded.append({**row, "reason": "정정 공시 (원 공시와 중복)"})
                else:
                    counted.append(row)
            elif c.kind == "withdrawal" and c.event_type in FUNDING_TYPES:
                # 같은 유형 가운데 가장 최근의 원 공시를 철회된 것으로 본다
                for i in range(len(counted) - 1, -1, -1):
                    if counted[i]["type"] == c.event_type:
                        excluded.append({**counted.pop(i), "reason": f"{x.rcept_date} 철회 공시로 취소"})
                        break
                excluded.append({**row, "reason": "철회 공시"})

        triggered = len(counted) >= FUNDING_REPEAT_MIN
        result: dict[str, Any] = {
            "found": bool(counted),
            "corp_code": corp_code,
            "period": f"{since + timedelta(days=1)}~{d}",
            "count": len(counted),
            "threshold": FUNDING_REPEAT_MIN,
            "triggered": triggered,
            "added_score": FUNDING_REPEAT_SCORE if triggered else 0,
            "by_type": {t: sum(1 for r in counted if r["type"] == t) for t in FUNDING_TYPES},
            "evidence": counted,
            "excluded": excluded,
        }
        if not counted:
            result["message"] = f"확인되지 않습니다: {result['period']} 기간에 해당 유형의 공시가 없습니다"
        return result

    return server


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()
