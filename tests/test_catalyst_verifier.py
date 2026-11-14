import json
from market_agent.agent import catalyst as c

DOC = "Baird downgrades Nvidia on CEO Huang worries, AI uncertainty. Analyst cuts rating to neutral"
def mk(**kw):
    base = dict(ticker="NVDA", event="analyst", direction="negative", magnitude=3, horizon="days", confidence=0.8,
                evidence_quote="Baird downgrades Nvidia on CEO Huang worries", reason="downgrade")
    return json.dumps({"catalysts": [{**base, **kw}]})

def test_valid():
    ok, bad = c.verify(mk(), DOC, ["NVDA"]); assert len(ok) == 1 and not bad

def test_rejects_invented_quote():
    ok, bad = c.verify(mk(evidence_quote="Nvidia will miss earnings next quarter"), DOC, ["NVDA"])
    assert not ok and "NOT found" in bad[0]

def test_rejects_unlinked_ticker_and_bad_enums():
    assert not c.verify(mk(ticker="AAPL"), DOC, ["NVDA"])[0]
    assert not c.verify(mk(event="rumor"), DOC, ["NVDA"])[0]
    assert not c.verify(mk(direction="bullish"), DOC, ["NVDA"])[0]
    assert not c.verify(mk(magnitude=9), DOC, ["NVDA"])[0]
    assert not c.verify(mk(evidence_quote="Baird"), DOC, ["NVDA"])[0]            # too short to prove anything

def test_garbage_never_crashes():
    for raw in ["", "nope", "[]", '{"catalysts": "x"}', '{"catalysts": [1, null]}']:
        ok, bad = c.verify(raw, DOC, ["NVDA"]); assert ok == [] and bad

def test_quote_matching_ignores_case_and_punctuation():
    assert c.verify(mk(evidence_quote="BAIRD downgrades nvidia, on CEO Huang worries!"), DOC, ["NVDA"])[0]

def test_empty_list_is_valid_and_means_no_catalyst():
    ok, bad = c.verify('{"catalysts": []}', DOC, ["NVDA"]); assert ok == [] and bad == []


def test_financing_is_a_valid_event_and_capital_return_still_is():
    assert "financing" in c.EVENTS and "capital_return" in c.EVENTS
    ok, _ = c.verify(mk(event="financing", evidence_quote="Baird downgrades Nvidia on CEO"), DOC, ["NVDA"]); assert ok

def test_mentions_requires_the_company_to_be_named():
    assert c.mentions("Cooper Companies (COO) Faces A CEO Exit", "COO", "Cooper Companies (The)")
    assert c.mentions("Jack Dorsey's Block is cutting jobs again", "XYZ", "Block, Inc.")
    assert c.mentions("Encanto ended its relationship with parent Yum Brands", "YUM", "Yum! Brands")
    assert not c.mentions("Bank of Canada signals more rate hikes", "CL", "Colgate-Palmolive")
    assert not c.mentions("Loblaw August Food Inflation Report", "L", "Loews Corporation")
    assert not c.mentions("Pizza franchisee files Chapter 11 bankruptcy", "KR", "Kroger")
