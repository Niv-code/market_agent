from market_agent.text import enrich, fetch
from market_agent.db import connect
from market_agent.text.store import make_linker

def test_linker_precision():
    L = make_linker(connect())
    t, m = L.link("Apple Inc. (NASDAQ: AAPL) beats estimates")
    assert "AAPL" in t and m == "exchange_tag"
    assert "NVDA" in L.link("Buying $NVDA before earnings")[0]
    assert "MSFT" in L.link("Microsoft unveils new AI chip")[0]
    # common-word company names must not link on a bare word
    assert L.link("The target date for the visa decision is Friday")[0] == []
    assert L.link("Fed holds rates steady")[0] == []

def test_event_classifier():
    c = enrich.classify
    assert c("Apple reports quarterly results, EPS beats", "", "cnbc_top") == "earnings"
    assert c("Company X to acquire Y in $5 billion deal", "", "mw_top") == "m&a"
    assert c("Analyst upgrade for Z, raises price target", "", "mw_top") == "analyst"
    assert c("8-K - FOO INC (0000000001)", "Item 2.02: Results of Operations Item 9.01", "sec_8-K") == "earnings"
    assert c("Fed raises rates", "", "cnbc_top") == "macro_fed"

def test_sec_submissions_parse():
    j = {"cik": "320193", "name": "Apple Inc.", "filings": {"recent": {
        "form": ["8-K", "4", "10-Q"], "accessionNumber": ["0000320193-26-000001", "x", "0000320193-26-000002"],
        "acceptanceDateTime": ["2026-11-10T21:05:00.000Z", "2026-11-10T10:00:00.000Z", "2026-10-30T20:00:00.000Z"],
        "items": ["2.02,9.01", "", ""], "primaryDocument": ["a.htm", "b.xml", "c.htm"]}}}
    d = fetch.parse_sec_submissions(j, ["AAPL"])
    assert [x.source for x in d] == ["sec_8-K", "sec_10-Q"]          # Form 4 ignored
    assert d[0].published_at.hour == 21 and d[0].tickers == ["AAPL"]
    assert "Item 2.02: Results of Operations" in d[0].summary
    assert d[0].url.endswith("/320193/000032019326000001/a.htm")
    assert enrich.classify(d[0].title, d[0].summary, d[0].source) == "earnings"

def test_clean_html():
    assert enrich.clean("<p>Hello&nbsp;<b>world</b> &amp; co</p>") == "Hello world & co"
