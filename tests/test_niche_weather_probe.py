from datetime import date, datetime, timezone

from scripts.niche_weather_probe import event_date, is_early


def test_event_date_handles_yearless_and_archive_suffixes():
    listed = datetime(2025, 12, 30, tzinfo=timezone.utc)
    assert event_date("highest-temperature-in-nyc-on-january-2", listed) == date(2026, 1, 2)
    assert event_date("highest-temperature-in-nyc-on-jan-23-25", listed) == date(2025, 1, 23)
    assert event_date("highest-temperature-in-london-on-may-8-625", listed) == date(2025, 5, 8)
    assert event_date("highest-temperature-in-london-on-february-6-2026", listed) == date(2026, 2, 6)


def test_pre_event_cutoff_uses_city_local_time():
    listed = datetime(2026, 3, 16, tzinfo=timezone.utc)
    ticker = "highest-temperature-in-nyc-on-march-20-2026"
    # New York is on daylight saving time: midnight March 19 is 04:00 UTC.
    assert is_early(datetime(2026, 3, 19, 4, tzinfo=timezone.utc), ticker, listed,
                    "nyc-daily-weather")
    assert not is_early(datetime(2026, 3, 19, 4, 0, 1, tzinfo=timezone.utc), ticker,
                        listed, "nyc-daily-weather")
