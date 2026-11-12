"""Trading calendar (US only): exchange_calendars XNYS."""
import pandas as pd
import exchange_calendars as xc

def us_sessions(start: str, end: str) -> pd.DatetimeIndex:
    return xc.get_calendar("XNYS").sessions_in_range(start, end).tz_localize(None)
