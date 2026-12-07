"""DART 응답을 흉내 낸 가짜 서버로 MCP Tool을 끝까지 불러 본다 (실제 네트워크 없음)."""

import io
import json
import zipfile
from datetime import date, timedelta

import httpx
import pytest
from mcp.client.client import Client

from dart_mcp import classify as cl
from dart_mcp.dart_client import DartClient
from dart_mcp.server import create_server

TODAY = date.today()


def ymd(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).strftime("%Y%m%d")


CORP_XML = """<?xml version="1.0" encoding="UTF-8"?><result>
<list><corp_code>00000001</corp_code><corp_name>위험테크</corp_name><stock_code>111111</stock_code></list>
<list><corp_code>00000002</corp_code><corp_name>위험테크홀딩스</corp_name><stock_code> </stock_code></list>
<list><corp_code>00000003</corp_code><corp_name>안전산업</corp_name><stock_code>333333</stock_code></list>
</result>""".encode()

LIST = [  # (days_ago, title, filer)
    (400, "주요사항보고서(유상증자결정)", "위험테크"),                       # 1년 밖
    (300, "주요사항보고서(전환사채권발행결정)", "위험테크"),                 # 셈
    (290, "[기재정정]주요사항보고서(전환사채권발행결정)", "위험테크"),       # 정정 -> 제외
    (200, "최대주주변경", "위험테크"),                                       # 셈
    (150, "주요사항보고서(유상증자결정)", "위험테크"),                       # 셈했다가 철회로 취소
    (140, "기타주요경영사항(유상증자결정(제3자배정)철회)", "위험테크"),     # 철회
    (100, "주요사항보고서(유상증자결정)", "위험테크"),                       # 셈
    (90, "유상증자결정(종속회사의주요경영사항)", "위험테크"),                # 제외 키워드
    (80, "최대주주변경을수반하는주식양수도계약체결", "코스닥시장본부"),     # 거래소 공시 -> 제외
    (30, "분기보고서 (2026.09)", "위험테크"),
]


def fake_dart(request: httpx.Request) -> httpx.Response:
    assert request.url.params.get("crtfc_key") == "test-key"
    if request.url.path.endswith("/corpCode.xml"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("CORPCODE.xml", CORP_XML)
        return httpx.Response(200, content=buf.getvalue())
    if request.url.path.endswith("/list.json"):
        p = request.url.params
        if p["corp_code"] != "00000001":
            return httpx.Response(200, json={"status": "013", "message": "조회된 데이타가 없습니다."})
        rows = [
            {"rcept_no": f"2026{i:010d}", "corp_name": "위험테크", "report_nm": t, "flr_nm": f, "rcept_dt": ymd(a)}
            for i, (a, t, f) in enumerate(LIST)
            if p["bgn_de"] <= ymd(a) <= p["end_de"]
        ]
        return httpx.Response(200, json={"status": "000", "total_page": 1, "list": rows})
    return httpx.Response(404)


@pytest.fixture
def server(tmp_path):
    http = httpx.Client(base_url="https://opendart.fss.or.kr/api", transport=httpx.MockTransport(fake_dart))
    return create_server(DartClient(api_key="test-key", http=http, cache_dir=tmp_path))


async def call(server, tool, **args):
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
        assert not r.is_error, r
        return r.structured_content


@pytest.mark.anyio
async def test_tools_are_listed(server):
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {"find_company", "recent_disclosures", "check_funding_repeat"}
    assert "corp_code" in tools["check_funding_repeat"].input_schema["properties"]


@pytest.mark.anyio
async def test_find_company_prefers_exact_and_listed(server):
    r = await call(server, "find_company", name="위험 테크")
    assert r["found"] is True
    assert [c["corp_code"] for c in r["companies"]] == ["00000001", "00000002"]
    assert r["companies"][1]["listed"] is False


@pytest.mark.anyio
async def test_find_company_not_found(server):
    r = await call(server, "find_company", name="없는회사")
    assert r["found"] is False and r["message"].startswith("확인되지 않습니다")


@pytest.mark.anyio
async def test_recent_disclosures_newest_first_with_links(server):
    r = await call(server, "recent_disclosures", corp_code="00000001", days=365, keyword="유상 증자")
    assert r["found"] is True
    dates = [d["date"] for d in r["disclosures"]]
    assert dates == sorted(dates, reverse=True)
    assert all(d["url"].startswith("https://dart.fss.or.kr/dsaf001/main.do?rcpNo=") for d in r["disclosures"])


@pytest.mark.anyio
async def test_recent_disclosures_empty_is_explicit(server):
    r = await call(server, "recent_disclosures", corp_code="00000003")
    assert r["found"] is False and "확인되지 않습니다" in r["message"]


@pytest.mark.anyio
async def test_funding_repeat_counts_like_riskradar(server):
    r = await call(server, "check_funding_repeat", corp_code="00000001")
    assert r["count"] == 3
    assert r["by_type"] == {cl.CONVERTIBLE_BOND: 1, cl.CAPITAL_INCREASE: 1, cl.MAJOR_SHAREHOLDER_CHANGE: 1}
    assert r["triggered"] is True and r["added_score"] == 20
    reasons = [e["reason"] for e in r["excluded"]]
    assert any("정정" in x for x in reasons)
    assert any("철회 공시로 취소" in x for x in reasons)


@pytest.mark.anyio
async def test_funding_repeat_with_past_date(server):
    # 기준일을 250일 전으로 두면 그 전 1년 안에는 유상증자(400일 전)와 전환사채(300일 전) 2건뿐이다
    as_of = (TODAY - timedelta(days=250)).isoformat()
    r = await call(server, "check_funding_repeat", corp_code="00000001", as_of=as_of)
    assert r["count"] == 2 and r["triggered"] is False and r["added_score"] == 0


@pytest.mark.anyio
async def test_missing_key_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.delenv("DART_API_KEY", raising=False)
    s = create_server(DartClient(api_key="", cache_dir=tmp_path))
    r = await call(s, "recent_disclosures", corp_code="00000001")
    assert r["found"] is False and "DART_API_KEY" in r["message"]


@pytest.mark.anyio
async def test_api_error_hides_key(tmp_path):
    def err(_):
        return httpx.Response(200, json={"status": "020", "message": "요청 제한"})
    http = httpx.Client(base_url="https://opendart.fss.or.kr/api", transport=httpx.MockTransport(err))
    s = create_server(DartClient(api_key="secret-key-123", http=http, cache_dir=tmp_path))
    r = await call(s, "recent_disclosures", corp_code="00000001")
    assert "한도" in r["message"] and "secret-key-123" not in json.dumps(r, ensure_ascii=False)
