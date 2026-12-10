"""Fix plan P1-3 (audit finding 3, decision D-6): a "no PDF" answer is final only once the date is 7 days old, so a
release NSE publishes after the nightly run is still picked up. Same for the follow-up `_1`, `_2`… releases."""

from __future__ import annotations

from datetime import date, datetime, timezone

from algo_dashboard.clock import ReplayClock
from algo_dashboard.data.constituents import scan_press_releases

TODAY = date(2026, 12, 10)
CLOCK = ReplayClock(datetime(2026, 12, 10, 16, 30, tzinfo=timezone.utc))  # 22:00 IST


class Site:
    def __init__(self, published=()):
        self.published, self.calls = set(published), []

    def get(self, url):
        self.calls.append(url.rsplit("/", 1)[-1])
        name = url.rsplit("/", 1)[-1].removesuffix(".pdf")
        return 200, (b"%PDF-1.4 x" if name in self.published else b"<html>missing</html>")


def _scan(tmp_path, site, start, end=TODAY, **kw):
    return scan_press_releases(tmp_path, start, end, fetcher=site, clock=CLOCK, delay_s=0, **kw)


def _scanned(tmp_path):
    return (tmp_path / "scanned.txt").read_text().split() if (tmp_path / "scanned.txt").exists() else []


def test_a_recent_day_without_a_release_is_not_final_and_a_late_release_is_fetched(tmp_path):
    site = Site()
    _scan(tmp_path, site, date(2026, 12, 9))
    assert _scanned(tmp_path) == []
    site.published.add("ind_prs09122026")  # NSE publishes it after the nightly run
    _scan(tmp_path, site, date(2026, 12, 9))
    assert (tmp_path / "ind_prs09122026.pdf").exists() and "09122026" in _scanned(tmp_path)


def test_a_day_seven_days_old_without_a_release_is_final(tmp_path):
    site = Site()
    _scan(tmp_path, site, date(2026, 12, 3), date(2026, 12, 3))
    assert _scanned(tmp_path) == ["03122026"]
    _scan(tmp_path, site, date(2026, 12, 3), date(2026, 12, 3))
    assert len(site.calls) == 1


def test_follow_up_releases_of_a_recent_day_are_rechecked(tmp_path):
    site = Site({"ind_prs09122026"})
    _scan(tmp_path, site, date(2026, 12, 9), date(2026, 12, 9))
    assert "09122026+" not in _scanned(tmp_path)
    site.published.add("ind_prs09122026_1")
    _scan(tmp_path, site, date(2026, 12, 9), date(2026, 12, 9))
    assert (tmp_path / "ind_prs09122026_1.pdf").exists()


def test_recheck_ignores_scanned_txt_for_the_range(tmp_path):
    (tmp_path / "scanned.txt").write_text("01122026\n")  # wrongly marked by an older version
    site = Site({"ind_prs01122026"})
    _scan(tmp_path, site, date(2026, 12, 1), date(2026, 12, 1), recheck=True)
    assert (tmp_path / "ind_prs01122026.pdf").exists()


def test_recheck_does_not_download_a_stored_pdf_again(tmp_path):
    site = Site({"ind_prs01122026"})
    _scan(tmp_path, site, date(2026, 12, 1), date(2026, 12, 1))
    site.calls.clear()
    _scan(tmp_path, site, date(2026, 12, 1), date(2026, 12, 1), recheck=True)
    assert "ind_prs01122026.pdf" not in site.calls
