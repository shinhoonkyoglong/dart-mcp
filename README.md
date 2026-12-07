# dart-mcp

DART(금융감독원 전자공시)를 AI 에이전트가 직접 조회할 수 있게 해 주는 MCP 서버입니다.
"○○ 최근 1년 안에 유상증자 했어?"라고 물으면, 에이전트가 이 서버의 Tool을 불러 실제 공시를 찾고 원문 링크와 함께 답합니다.

SSAFY 최종 프로젝트 [리스크레이더](https://github.com/shinhoonkyoglong/Risk_radar)(부실 조기경보)에서 쓰던 DART 호출 방식과 공시 분류 규칙을 Tool로 다시 만든 것입니다.

## 왜 만들었나

리스크레이더는 공시를 매일 모아 점수로 바꾸는 배치 서비스였습니다. 그런데 여신 담당자가 실제로 궁금한 건 "이 회사, 요즘 자금조달을 반복하고 있나?" 같은 질문 하나입니다.
같은 데이터와 규칙을 MCP Tool로 열어 두면, 화면을 새로 만들지 않아도 에이전트가 질문에 맞춰 필요한 조회만 골라 부를 수 있습니다.

## Tool

| Tool | 하는 일 |
|---|---|
| `find_company(name)` | 회사 이름으로 DART 고유번호(corp_code)를 찾습니다. 상장사를 먼저 보여 줍니다 |
| `recent_disclosures(corp_code, days=90, keyword=None)` | 최근 공시를 최신순으로 돌려줍니다 (최대 50건, 원문 링크 포함) |
| `check_funding_repeat(corp_code, as_of=None)` | 최근 1년 전환사채 발행, 유상증자 결정, 최대주주 변경 공시가 3건 이상인지 확인합니다 (리스크레이더 점수 규칙 v2, +20점) |

### 근거 없으면 멈춘다

- 모든 공시 결과에 DART 원문 링크(`url`)를 붙입니다.
- 공시가 없거나, 회사를 못 찾거나, API 오류가 나면 `found: false`와 `확인되지 않습니다: <이유>`를 돌려줍니다. 에이전트가 빈자리를 추측으로 채우지 않게 하기 위해서입니다.
- `check_funding_repeat`는 센 공시(`evidence`)뿐 아니라 **뺀 공시와 그 이유(`excluded`)**도 돌려줍니다. 정정 공시, 철회된 공시, 종속회사 공시, 거래소가 낸 공시가 왜 빠졌는지 사람이 다시 확인할 수 있습니다.

### 분류 규칙 (리스크레이더에서 옮김)

- 제목의 공백과 가운뎃점을 지우고, `[기재정정]` 같은 앞 대괄호를 떼고 비교합니다.
- 유형별 포함/제외 키워드는 리스크레이더의 `classification_rule` 시드와 같습니다. 예: 유상증자는 `유상증자`와 `결정`이 모두 있어야 하고, `가액`, `종속회사`, `결과`, `무상증자` 등이 있으면 뺍니다.
- 유가증권, 코스닥, 코넥스 시장본부가 낸 공시는 회사 공시가 아니므로 뺍니다.
- `정정명령부과` 공시는 사건이 아니므로 뺍니다.
- 정정 공시는 원 공시와 겹치므로 세지 않습니다.
- 철회 공시가 나오면 같은 유형의 가장 최근 원 공시를 취소로 처리합니다.

**리스크레이더와 다른 점:** 리스크레이더는 사건일과 정정·철회 이력을 DB로 추적했습니다. 이 서버는 DB 없이 그때그때 조회하므로 **공시 접수일** 기준으로 셉니다. 원 공시가 1년보다 앞에 있고 정정 공시만 기간 안에 있으면 세지 않는 한계가 있습니다.

## 설치 (Windows)

Python 3.10 이상이 필요합니다.

```powershell
cd C:\Users\<사용자>\dart-mcp
python -m venv .venv
.venv\Scripts\pip install -e .
```

## Claude Desktop에 연결

`%APPDATA%\Claude\claude_desktop_config.json`을 열어 아래를 넣습니다. Claude Desktop의 설정 > 개발자 > 구성 편집으로도 열 수 있습니다.
**API 키는 이 파일의 `env`에만 넣고, 코드나 깃허브에는 올리지 않습니다.**

```json
{
  "mcpServers": {
    "dart": {
      "command": "C:\\Users\\<사용자>\\dart-mcp\\.venv\\Scripts\\dart-mcp.exe",
      "env": { "DART_API_KEY": "여기에_발급받은_키" }
    }
  }
}
```

Claude Desktop을 완전히 껐다가 다시 켜면 도구 목록에 `dart`가 보입니다.

### 시연 질문

- "에코프로 최근 3개월 공시 보여줘"
- "○○○ 최근 1년 안에 전환사채나 유상증자 공시가 반복됐어? 근거 링크도 줘"
- "△△△ 2024년 12월 31일 기준으로 자금조달 반복 규칙에 걸렸었는지 확인해줘"

처음 `find_company`를 부를 때 DART 고유번호 목록(zip, 수 MB)을 한 번 내려받아 `~/.cache/dart-mcp`에 일주일 동안 저장합니다.

## 테스트

DART를 흉내 낸 가짜 응답으로 Tool을 MCP 클라이언트로 끝까지 불러 봅니다. 실제 키와 네트워크 없이 돌아갑니다.

```powershell
.venv\Scripts\pip install -e .[test]
.venv\Scripts\python -m pytest -q
```

테스트가 확인하는 것: Tool 목록, 이름 검색 우선순위, 최신순 정렬과 링크, 빈 결과의 `확인되지 않습니다`, 정정·철회·종속회사·거래소 공시 제외, 기준일 지정, 키 누락 안내, 오류 메시지에 API 키가 섞이지 않는지.

## 구조

```
src/dart_mcp/
  server.py       MCP 서버와 Tool 3개 (mcp SDK 2.x, MCPServer)
  dart_client.py  DART OpenAPI 호출, 상태 코드 처리, 고유번호 캐시
  classify.py     공시 제목 정리와 분류 규칙
tests/
```
