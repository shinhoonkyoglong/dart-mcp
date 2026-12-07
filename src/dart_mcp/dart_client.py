"""DART OpenAPI를 부르는 얇은 클라이언트.

응답 status: 000 정상, 013 데이터 없음, 그 외는 오류 (010 키 미등록, 020 한도 초과 등).
API 키는 환경변수 DART_API_KEY에서만 읽고, 오류 메시지에 절대 넣지 않는다.
"""

from __future__ import annotations

import io
import os
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

BASE_URL = "https://opendart.fss.or.kr/api"
VIEWER_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={}"
PAGE_SIZE = 100
CORP_CACHE_MAX_AGE = 7 * 24 * 3600  # 고유번호 목록은 일주일에 한 번만 새로 받는다

STATUS_MESSAGES = {
    "010": "등록되지 않은 API 키입니다",
    "011": "사용할 수 없는 API 키입니다",
    "012": "접근할 수 없는 IP입니다",
    "020": "API 요청 한도를 넘었습니다 (하루 2만 건)",
    "021": "조회 가능한 회사 수를 넘었습니다",
    "100": "필드 값이 잘못되었습니다",
    "800": "DART 시스템 점검 중입니다",
    "900": "DART에서 정의되지 않은 오류가 났습니다",
    "901": "API 키 사용 기간이 끝났습니다",
}


class DartError(RuntimeError):
    pass


@dataclass(frozen=True)
class Company:
    corp_code: str
    corp_name: str
    stock_code: str | None


@dataclass(frozen=True)
class Disclosure:
    rcept_no: str
    corp_name: str
    title: str
    filer: str
    rcept_date: date

    @property
    def url(self) -> str:
        return VIEWER_URL.format(self.rcept_no)


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


class DartClient:
    def __init__(self, api_key: str | None = None, http: httpx.Client | None = None, cache_dir: Path | None = None):
        self._api_key = api_key if api_key is not None else os.environ.get("DART_API_KEY", "")
        self._http = http or httpx.Client(base_url=BASE_URL, timeout=20.0)
        self._cache_dir = cache_dir or Path(os.environ.get("DART_MCP_CACHE", Path.home() / ".cache" / "dart-mcp"))
        self._companies: list[Company] | None = None

    # ------------------------------------------------------------------ 공통
    def _key(self) -> str:
        if not self._api_key:
            raise DartError("DART_API_KEY 환경변수가 비어 있습니다. MCP 클라이언트 설정의 env에 넣어 주세요")
        return self._api_key

    def _get_json(self, path: str, params: dict[str, str]) -> dict:
        try:
            r = self._http.get(path, params={"crtfc_key": self._key(), **params})
            r.raise_for_status()
            body = r.json()
        except httpx.HTTPError as e:
            # 예외 문자열에 키가 든 URL이 섞일 수 있어 종류만 남긴다
            raise DartError(f"DART 호출 실패 ({type(e).__name__}): {path}") from None
        status = str(body.get("status", ""))
        if status in ("000", "013"):
            return body
        raise DartError(f"DART 오류 {status}: {STATUS_MESSAGES.get(status, body.get('message', '알 수 없는 오류'))}")

    # ------------------------------------------------------------------ 회사 고유번호
    def companies(self) -> list[Company]:
        if self._companies is None:
            self._companies = self._parse_corp_xml(self._corp_xml())
        return self._companies

    def _corp_xml(self) -> bytes:
        cache = self._cache_dir / "CORPCODE.xml"
        if cache.exists() and time.time() - cache.stat().st_mtime < CORP_CACHE_MAX_AGE:
            return cache.read_bytes()
        try:
            r = self._http.get("/corpCode.xml", params={"crtfc_key": self._key()})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise DartError(f"고유번호 목록을 받지 못했습니다 ({type(e).__name__})") from None
        try:
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                xml = z.read(z.namelist()[0])
        except zipfile.BadZipFile:
            # 오류일 때는 zip 대신 status가 든 JSON/XML이 온다
            raise DartError("고유번호 목록 대신 오류 응답이 왔습니다. API 키를 확인해 주세요") from None
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(xml)
        return xml

    @staticmethod
    def _parse_corp_xml(xml: bytes) -> list[Company]:
        out = []
        for el in ET.fromstring(xml).iter("list"):
            stock = (el.findtext("stock_code") or "").strip()
            out.append(Company(
                corp_code=(el.findtext("corp_code") or "").strip(),
                corp_name=(el.findtext("corp_name") or "").strip(),
                stock_code=stock or None,
            ))
        return out

    # ------------------------------------------------------------------ 공시검색
    def disclosures(self, corp_code: str, start: date, end: date, max_pages: int = 10) -> list[Disclosure]:
        """기간 안의 공시를 접수일 오름차순으로 모두 가져온다 (최대 max_pages × 100건)."""
        items: list[Disclosure] = []
        page = 1
        while page <= max_pages:
            body = self._get_json("/list.json", {
                "corp_code": corp_code, "bgn_de": _ymd(start), "end_de": _ymd(end),
                "sort": "date", "sort_mth": "asc", "page_no": str(page), "page_count": str(PAGE_SIZE),
            })
            if body.get("status") == "013":
                break
            for m in body.get("list", []):
                d = m.get("rcept_dt", "")
                items.append(Disclosure(
                    rcept_no=m.get("rcept_no", ""),
                    corp_name=m.get("corp_name", ""),
                    title=m.get("report_nm", "") or "",
                    filer=m.get("flr_nm", "") or "",
                    rcept_date=date(int(d[:4]), int(d[4:6]), int(d[6:8])),
                ))
            if page >= int(body.get("total_page", 1) or 1):
                break
            page += 1
        return items
