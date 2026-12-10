from datetime import datetime, timezone

from scripts.hormuz_free_source_audit import correlation_rows, latest_commit_before


def test_source_vintage_never_uses_a_later_commit() -> None:
    commits = [{"sha": "earlier", "commit": {"committer": {"date": "2026-10-20T14:36:51Z"}}},
               {"sha": "later", "commit": {"committer": {"date": "2026-10-28T14:31:33Z"}}}]
    signal = int(datetime(2026, 10, 24, tzinfo=timezone.utc).timestamp())
    assert latest_commit_before(commits, signal)["sha"] == "earlier"


def test_ais_comparison_matches_calendar_day() -> None:
    result = correlation_rows({"2026-12-01": 8, "2026-12-02": 9, "2026-12-03": 10},
                              {"2026-12-01": 1, "2026-12-02": 2, "2026-12-03": 3}, 0)
    assert result["matched_days"] == 3
    assert result["pearson_r"] == 1.0
