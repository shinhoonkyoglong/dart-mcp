from dart_mcp import classify as cl


def test_compact_removes_spaces_and_middle_dots():
    assert cl.compact("횡령ㆍ배임 발생") == "횡령배임발생"


def test_rules():
    assert cl.classify("주요사항보고서(전환사채권발행결정)", "회사").event_type == cl.CONVERTIBLE_BOND
    assert cl.classify("주요사항보고서(신주인수권부사채권발행결정)", "회사").event_type == cl.CONVERTIBLE_BOND
    assert cl.classify("주요사항보고서(유상증자결정)", "회사").event_type == cl.CAPITAL_INCREASE
    assert cl.classify("최대주주변경", "회사").event_type == cl.MAJOR_SHAREHOLDER_CHANGE


def test_exclusions():
    assert cl.classify("유상증자결정(종속회사의주요경영사항)", "회사").kind == "none"
    assert cl.classify("[발행조건확정]증권신고서 유상증자 최종발행가액 결정", "회사").kind == "none"
    assert cl.classify("최대주주등소유주식변동신고서", "회사").kind == "none"
    assert cl.classify("최대주주변경", "코스닥시장본부").kind == "none"
    assert cl.classify("정정명령부과(2020.03.25.제출주요사항보고서(전환사채권발행결정))", "회사").kind == "none"


def test_correction_and_withdrawal():
    c = cl.classify("[기재정정]주요사항보고서(유상증자결정)", "회사")
    assert c.kind == "event" and c.is_correction
    w = cl.classify("기타주요경영사항(전환사채권발행결정-철회)", "회사")
    assert w.kind == "withdrawal" and w.event_type == cl.CONVERTIBLE_BOND
    assert cl.withdrawn_name("기타주요경영사항(유상증자결정(제3자배정)철회)") == "유상증자결정(제3자배정)"
