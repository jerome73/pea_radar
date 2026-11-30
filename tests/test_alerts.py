"""Tests des alertes : classification, planification, base et scan (sans réseau)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from market_screener import alerts, db
from market_screener.providers import config, googlenews, registry
from market_screener.providers.base import Capability, Sourced
from market_screener.providers.types import NewsArticle

_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item>
<title>Air Liquide annonce une augmentation de capital - Les Echos</title>
<link>https://news.google.com/rss/articles/abc</link>
<pubDate>Fri, 27 Nov 2026 10:00:00 GMT</pubDate>
<description>&lt;p&gt;Le groupe lève des fonds.&lt;/p&gt;</description>
<source>Les Echos</source>
</item>
</channel></rss>
"""


def _article(
    title: str,
    *,
    published: datetime | None = None,
    summary: str | None = None,
) -> NewsArticle:
    return NewsArticle(
        title=title,
        url="https://example.test/article",
        publisher="Le Figaro",
        published_at=published,
        summary=summary,
    )


def _insert_alert(key: str, severity: str) -> None:
    db.alert_insert(
        key,
        symbol="AI.PA",
        name="Air Liquide",
        title=f"Titre {key}",
        url="https://example.test",
        publisher="Le Figaro",
        published_at=datetime.now(timezone.utc),
        severity=severity,
        keywords=["test"],
        source="yfinance",
    )


# --- Classification ------------------------------------------------------------


def test_augmentation_de_capital_is_strong_negative():
    verdict = alerts.classify("Air Liquide annonce une augmentation de capital")

    assert verdict is not None
    assert verdict.severity == alerts.STRONG_NEGATIVE
    assert verdict.polarity == "negative"
    assert "augmentation de capital" in verdict.keywords


def test_ak_acronym_is_strong_negative_but_case_sensitive():
    assert alerts.classify("AK chez Vusion").severity == alerts.STRONG_NEGATIVE
    assert alerts.classify("Une ak classique") is None
    assert alerts.classify("L'AK est confirmée").severity == alerts.STRONG_NEGATIVE


def test_opa_is_strong_positive():
    verdict = alerts.classify("OPA sur le groupe")

    assert verdict is not None
    assert verdict.severity == alerts.STRONG_POSITIVE
    assert verdict.polarity == "positive"


def test_word_boundaries_avoid_partial_matches():
    assert alerts.classify("Une société opaque") is None
    assert alerts.classify("Le mot sanctionné est innocent") is None
    assert alerts.classify("Uneamination") is None


def test_negative_priority_over_positive_and_summary_is_analysed():
    verdict = alerts.classify(
        "Le groupe annonce des résultats record",
        "Mais une enquête est ouverte",
    )

    assert verdict is not None
    assert verdict.severity == alerts.STRONG_NEGATIVE
    assert "enquête" in verdict.keywords
    assert "record" not in verdict.keywords


def test_moderate_signals_require_opt_in():
    title = "Le groupe annonce une croissance de ses ventes"

    assert alerts.classify(title) is None
    moderate = alerts.classify(title, include_moderate=True)
    assert moderate is not None
    assert moderate.severity == alerts.POSITIVE


def test_keywords_by_severity_exposes_ak_for_documentation():
    words = alerts.keywords_by_severity()

    assert "AK" in words[alerts.STRONG_NEGATIVE]
    assert "OPA" in words[alerts.STRONG_POSITIVE]
    assert "augmentation de capital" in words[alerts.STRONG_NEGATIVE]


def test_alert_key_is_stable_and_case_insensitive():
    first = alerts.alert_key("AI.PA", "Profit warning !")
    assert first == alerts.alert_key("ai.pa", "profit warning")
    assert first != alerts.alert_key("AI.PA", "Résultats record")


# --- Planification -------------------------------------------------------------


def test_scan_due_follows_three_local_slots():
    assert not alerts.scan_due(datetime(2026, 11, 28, 7, 59), None)
    assert alerts.scan_due(datetime(2026, 11, 28, 8, 0), None)
    assert not alerts.scan_due(
        datetime(2026, 11, 28, 9, 0), datetime(2026, 11, 28, 8, 0)
    )
    assert alerts.scan_due(
        datetime(2026, 11, 28, 13, 0), datetime(2026, 11, 28, 11, 59, 59)
    )


def test_next_slot_rolls_to_next_day():
    assert alerts.next_slot(datetime(2026, 11, 28, 7, 30)).hour == 8
    assert alerts.next_slot(datetime(2026, 11, 28, 8, 0)).hour == 12
    tomorrow = alerts.next_slot(datetime(2026, 11, 28, 20, 0))
    assert tomorrow.day == 29 and tomorrow.hour == 8


# --- Persistance ---------------------------------------------------------------


def test_state_roundtrip():
    assert db.state_get("alerts.last_scan") is None
    db.state_set("alerts.last_scan", "2026-11-28T08:00:00+00:00")
    assert db.state_get("alerts.last_scan") == "2026-11-28T08:00:00+00:00"


def test_unread_counts_distinguish_red_and_green():
    _insert_alert("neg", alerts.STRONG_NEGATIVE)
    _insert_alert("neg2", alerts.NEGATIVE)
    _insert_alert("pos", alerts.STRONG_POSITIVE)

    assert db.alert_unread_counts() == {"negative": 2, "positive": 1, "total": 3}

    assert db.alert_mark_read("neg")
    assert not db.alert_mark_read("neg")  # déjà lue
    assert db.alert_unread_counts() == {"negative": 1, "positive": 1, "total": 2}
    assert db.alert_mark_all_read() == 2
    assert db.alert_unread_counts()["total"] == 0
    assert all(row["read_at"] for row in db.alert_list())


def test_duplicate_alert_key_is_ignored():
    _insert_alert("same", alerts.NEGATIVE)
    _insert_alert("same", alerts.NEGATIVE)
    assert len(db.alert_list()) == 1


def test_prune_removes_old_read_alerts_but_keeps_unread():
    old = datetime.now(timezone.utc) - timedelta(days=31)
    _insert_alert("old", alerts.NEGATIVE)
    _insert_alert("new", alerts.POSITIVE)
    db.alert_mark_read("old", when=old)

    assert db.alert_prune(days=30) == 1
    assert [row["key"] for row in db.alert_list(include_read=False)] == ["new"]


# --- Scan ----------------------------------------------------------------------


def test_run_scan_inserts_and_persists_last_scan():
    moment = datetime(2026, 11, 28, 12, 30, tzinfo=timezone.utc)
    articles = [
        _article(
            "Profit warning chez Air Liquide",
            published=moment - timedelta(hours=2),
        )
    ]
    calls = []

    def fetcher(symbol, name, params):
        calls.append((symbol, name, params))
        return Sourced(articles, "yfinance + googlenews", moment)

    result = alerts.run_scan(
        ["AI.PA"],
        names={"AI.PA": "Air Liquide"},
        fetcher=fetcher,
        now=moment,
    )

    assert result.inserted == 1
    assert result.sources == ("yfinance + googlenews",)
    assert calls[0][0] == "AI.PA" and calls[0][1] == "Air Liquide"
    assert "slot" in calls[0][2] and calls[0][2]["when"] == "3d"
    row = db.alert_list()[0]
    assert row["severity"] == alerts.STRONG_NEGATIVE
    assert "profit warning" in row["keywords"]
    assert alerts.last_scan() == moment


def test_run_scan_dedupes_and_respects_window_and_threshold():
    moment = datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    fresh = _article("Augmentation de capital", published=moment - timedelta(hours=1))
    stale = _article("Profit warning", published=moment - timedelta(hours=25))
    moderate = _article("Ventes en croissance", published=moment)

    def fetcher(symbol, name, params):
        return Sourced([fresh, fresh, stale, moderate], "yfinance", moment)

    result = alerts.run_scan(["AI.PA"], fetcher=fetcher, now=moment)
    assert result.inserted == 1  # doublon ignoré, ancien et modéré exclus
    assert [row["severity"] for row in db.alert_list()] == [alerts.STRONG_NEGATIVE]

    alerts.run_scan(["AI.PA"], fetcher=fetcher, now=moment, include_moderate=True)
    assert len(db.alert_list()) == 2


def test_run_scan_collects_errors_without_blocking_other_symbols():
    moment = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)

    def fetcher(symbol, name, params):
        if symbol == "BAD.PA":
            raise RuntimeError("source indisponible")
        return Sourced(
            [_article("AK confirmée", published=moment)], "googlenews", moment
        )

    result = alerts.run_scan(
        ["BAD.PA", "AI.PA"], fetcher=fetcher, now=moment, max_workers=2
    )

    assert result.inserted == 1
    assert result.errors and "BAD.PA" in result.errors[0]


# --- Google News RSS -----------------------------------------------------------


def test_googlenews_parses_rss_with_publisher_and_date():
    articles = googlenews.parse(Capability.NEWS, _RSS, "AI.PA", {})

    assert len(articles) == 1
    assert articles[0].publisher == "Les Echos"
    assert articles[0].published_at is not None
    assert articles[0].published_at.year == 2026
    assert articles[0].published_at.tzinfo is not None
    assert articles[0].summary == "Le groupe lève des fonds."
    assert articles[0].url.startswith("https://")


def test_googlenews_builds_a_french_query():
    with patch(
        "market_screener.providers.googlenews.http.get_text", return_value=_RSS
    ) as mocked:
        googlenews.fetch(Capability.NEWS, "AI.PA", {"query": "Air Liquide"})

    args = mocked.call_args.args
    assert args[1] == googlenews.BASE_URL
    assert args[2]["q"] == '"Air Liquide" when:3d'
    assert args[2]["hl"] == "fr" and args[2]["gl"] == "FR"


def test_fetch_all_aggregates_sources_and_deduplicates():
    config.configure({})  # Finnhub non configuré : seules les sources gratuites
    moment = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
    from_yahoo = _article("Résultats record", published=moment)
    from_google = _article(
        "Air Liquide annonce une augmentation de capital - Les Echos",
        published=moment,
    )

    with (
        patch(
            "market_screener.providers.yfinance.fetch",
            return_value=[from_yahoo, from_google],
        ),
        patch(
            "market_screener.providers.googlenews.fetch",
            return_value=_RSS,
        ),
    ):
        entry = registry.fetch_all(
            Capability.NEWS,
            "AI.PA",
            {"query": "Air Liquide", "slot": "slot:test", "count": 20, "when": "3d"},
        )

    titles = [article.title for article in entry.value]
    assert len(titles) == 2  # le titre commun aux deux sources est dédupliqué
    assert "yfinance" in entry.source and "googlenews" in entry.source
    assert all(article.title for article in entry.value)
