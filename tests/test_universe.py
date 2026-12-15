"""Index membership: uses a throwaway in-memory database, never the live one."""
import duckdb, pandas as pd
from market_agent.ingest import universe

def _db():
    c = duckdb.connect(":memory:")
    c.execute("""CREATE TABLE universe (market VARCHAR, ticker VARCHAR, name VARCHAR, sector VARCHAR, index_name VARCHAR,
                 added_on DATE, removed_on DATE, ingested_at TIMESTAMP)""")
    c.execute("CREATE TABLE agent_ideas (ticker VARCHAR, sent_at TIMESTAMP)")
    old, new = pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-15")
    for t in ["AAA", "BBB", "GONE", "IDEA"]: c.execute("INSERT INTO universe VALUES ('US',?,'','','SP500',NULL,NULL,?)", [t, old])
    for t in ["AAA", "BBB", "NEWC"]: c.execute("INSERT INTO universe VALUES ('US',?,'','','SP500',NULL,NULL,?)", [t, new])
    return c

def test_members_is_the_newest_list_only():
    assert universe.members(_db()) == {"AAA", "BBB", "NEWC"}

def test_active_keeps_recently_suggested_stocks_but_drops_other_leavers(monkeypatch):
    import market_agent.broker as b
    monkeypatch.setattr(b.AlpacaPaper, "__init__", lambda self: (_ for _ in ()).throw(RuntimeError("offline")))
    c = _db(); c.execute("INSERT INTO agent_ideas VALUES ('IDEA', now()::TIMESTAMP - INTERVAL 3 DAY)")
    assert universe.active(c) == ["AAA", "BBB", "IDEA", "NEWC"]          # GONE stops being downloaded (its data is kept)

def test_a_broken_short_list_is_never_saved():
    assert universe.save(pd.DataFrame({"ticker": ["AAA"] * 10})) == 0
