"""Offline tests for metric snapshots and the fixes they depend on.

The fixture is trimmed from a real SF State ``reports/aggregates`` payload
(``date_filter=2026-10-01``), so the numbers are the ones the live acceptance
check expects.
"""

from __future__ import annotations

import copy
import hashlib
import datetime as dt
import json

import pytest

from pope_tech import agent as agent_mod
from pope_tech import query_cli
from pope_tech.agent import Agent, _num

SFSU = "san-francisco-state-university"

SFSU_ERROR_ITEMS = [
    ("very_low_contrast", "Very low contrast", 54957, 14226),
    ("empty_heading", "Empty heading", 4971, 1978),
    ("link_to_pdf_with_errors", "Link to PDF with errors", 2374, 1037),
    ("link_to_untagged_pdf", "Link to untagged PDF", 1219, 655),
    ("broken_aria_reference", "Broken ARIA reference", 759, 265),
    ("missing_form_label", "Missing form label", 491, 482),
    ("empty_link", "Empty link", 229, 130),
    ("empty_table_header", "Empty table header", 209, 49),
    ("youtube_video_missing_captions", "YouTube video missing captions", 130, 108),
    ("missing_alternative_text", "Missing alternative text", 79, 45),
    ("empty_form_label", "Empty form label", 10, 1),
    ("linked_image_missing_alternative_text",
     "Linked image missing alternative text", 1, 1),
]


def sfsu_payload():
    items = [{"key": k, "name": n, "count": c, "pages": p}
             for k, n, c, p in SFSU_ERROR_ITEMS]
    return {"data": {"results": {
        "errors": {"total": 65429, "items": items, "per_page": 2.67},
        "alerts": {"total": 428281, "items": [
            {"key": "redundant_link", "name": "Redundant link",
             "count": 90000, "pages": 20000}]},
        "contrast": {"total": 54957, "items": {"very_low_contrast": items[0]}},
        "aria": {"total": 158998, "items": {
            "aria_label": {"key": "aria_label", "name": "ARIA label",
                           "count": 50000, "pages": 20000}}},
        "contrast_density": {"total": 0.45, "items": []},
        "automated_aim_score": {"total": 1140.0, "scans": 125, "average": 9.12},
        "totals": {"pages": 24508, "pages_delta": 125},
    }}}


# Sonoma, date_filter=2025-07-01: before history starts.
PRE_HISTORY = {"data": {"results": {
    "errors": {"total": 0, "items": [], "total_delta": -20499},
    "alerts": {"total": 0, "items": [], "total_delta": -135969},
}}}


class _Dashboard:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def aggregates(self, org=None, **kw):
        self.calls.append((org, kw))
        return copy.deepcopy(self.payload)


class _Websites:
    def __init__(self, rows):
        self.rows = rows
        self.calls = 0

    def iterate(self, org=None, **params):
        self.calls += 1
        return iter(self.rows)


class _Account:
    def organizations(self):
        return [{"slug": SFSU, "plan": "professional",
                 "name": "San Francisco State University (CSU System)"}]


class FakeClient:
    def __init__(self, payload):
        self.dashboard = _Dashboard(payload)
        self.websites = _Websites([
            {"public_id": "a", "scan_count": "1,112"},
            {"public_id": "b", "scan_count": "0"},
            {"public_id": "c", "scan_count": 3},
        ])
        self.account = _Account()
        self.default_org = None

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(agent_mod, "_today", lambda: dt.date(2026, 10, 9))
    monkeypatch.setattr(
        agent_mod, "_utcnow",
        lambda: dt.datetime(2026, 10, 9, 17, 2, 0, 123, tzinfo=dt.timezone.utc),
    )


def make_agent(payload=None):
    return Agent(client=FakeClient(sfsu_payload() if payload is None else payload))


# -- fixes -----------------------------------------------------------------


@pytest.mark.parametrize("value,expected", [
    ("1,112", 1112.0), ("12", 12.0), (7, 7.0), (None, 0.0), ("n/a", 0.0),
])
def test_num_parses_thousands_separators(value, expected):
    assert _num(value) == expected


def test_summarize_aggregates_ranks_list_and_dict_items():
    out = Agent.summarize_aggregates(sfsu_payload(), top=2)
    assert [i["name"] for i in out["errors"]["top"]] == [
        "Very low contrast", "Empty heading"]
    assert out["contrast"]["top"][0]["count"] == 54957
    assert out["aria"]["top"][0]["name"] == "ARIA label"


# -- snapshot contents -----------------------------------------------------


def test_snapshot_categories_sum_and_rates():
    snap = make_agent().metric_snapshot(SFSU, "2026-10-01")
    err = snap["errors"]
    assert snap["schema"] == "popetech-metric-snapshot/1"
    assert snap["org"] == {"slug": SFSU, "campus": "sfsu",
                           "name": "San Francisco State University (CSU System)"}
    assert snap["has_data"] is True
    assert err["incl_contrast"] == 65429
    assert err["excl_contrast"] == 10472
    assert err["excl_contrast_per_page"] == 0.4273
    assert sum(c["count"] for c in err["categories"].values()) == 65429
    assert err["categories"]["contrast"] == {"count": 54957, "pages": 14226}
    assert err["categories"]["linked_documents"] == {"count": 3593, "pages": None}
    assert err["categories"]["page_structure"]["count"] == 5180
    assert err["categories"]["forms"]["count"] == 501
    assert err["categories"]["media"] == {"count": 130, "pages": 108}
    assert err["categories"]["other"] == {"count": 0, "pages": None}
    assert len(err["types"]) == 12
    assert err["types"][0]["key"] == "very_low_contrast"
    assert err["types"][1]["category"] == "page_structure"
    assert err["unmapped_error_keys"] == []
    assert snap["alerts"] == {"total": 428281, "per_page": 17.4752}
    assert snap["coverage"]["pages"] == 24508
    assert snap["breakdown_file"] is None
    assert "features" not in snap


def test_snapshot_source_and_dated_query():
    a = make_agent()
    snap = a.metric_snapshot(SFSU, "2026-10-01")
    assert a.client.dashboard.calls == [(SFSU, {"date_filter": "2026-10-01"})]
    assert snap["source"] == {
        "tool": "pope-tech",
        "endpoint": f"/organizations/{SFSU}/reports/aggregates",
        "query": {"date_filter": "2026-10-01"},
        "retrieved_at": "2026-10-09T17:02:00Z",
    }


def test_snapshot_today_is_undated_with_current_sites():
    a = make_agent()
    snap = a.metric_snapshot(SFSU)
    assert a.client.dashboard.calls == [(SFSU, {})]  # no date_filter sent
    assert snap["as_of"] == "2026-10-09"
    assert snap["source"]["query"] == {"date_filter": "2026-10-09"}
    assert snap["coverage"]["sites_total"] == 3
    assert snap["coverage"]["sites_scanned"] == 2  # "1,112" counts as scanned
    assert snap["coverage"]["sites_basis"] == "current"


def test_snapshot_past_date_has_null_site_counts():
    a = make_agent()
    snap = a.metric_snapshot(SFSU, "2026-10-01")
    assert snap["coverage"]["sites_total"] is None
    assert snap["coverage"]["sites_scanned"] is None
    assert snap["coverage"]["sites_basis"] == "unavailable_for_past_dates"
    assert a.client.websites.calls == 0


def test_list_and_dict_items_both_handled():
    payload = sfsu_payload()
    errors = payload["data"]["results"]["errors"]
    errors["items"] = {i["key"]: i for i in errors["items"]}
    snap = make_agent(payload).metric_snapshot(SFSU, "2026-10-01")
    assert snap["errors"]["excl_contrast"] == 10472
    assert len(snap["errors"]["types"]) == 12


def test_unmapped_key_goes_to_other_and_is_listed():
    payload = sfsu_payload()
    errors = payload["data"]["results"]["errors"]
    errors["items"].append(
        {"key": "brand_new_check", "name": "Brand new", "count": 4, "pages": 2})
    errors["total"] += 4
    snap = make_agent(payload).metric_snapshot(SFSU, "2026-10-01")
    assert snap["errors"]["categories"]["other"] == {"count": 4, "pages": None}
    assert snap["errors"]["unmapped_error_keys"] == ["brand_new_check"]
    assert snap["errors"]["excl_contrast"] == 10476


def test_pre_history_payload_is_no_data_not_zero():
    snap = make_agent(PRE_HISTORY).metric_snapshot(SFSU, "2025-07-01")
    assert snap["has_data"] is False
    assert snap["as_of"] == "2025-07-01"
    assert snap["source"]["query"] == {"date_filter": "2025-07-01"}
    err = snap["errors"]
    assert err["incl_contrast"] is None and err["excl_contrast"] is None
    assert err["excl_contrast_per_page"] is None
    assert all(c == {"count": None, "pages": None}
               for c in err["categories"].values())
    assert snap["alerts"] == {"total": None, "per_page": None}
    assert snap["coverage"]["pages"] is None


@pytest.mark.parametrize("bad", ["2026-10", "last_30_days", "30", "2026-13-01",
                                 "2026-01-01..2026-02-01"])
def test_bad_as_of_raises(bad):
    a = make_agent()
    with pytest.raises(ValueError):
        a.metric_snapshot(SFSU, bad)
    assert a.client.dashboard.calls == []


def test_invariant_violation_raises():
    payload = sfsu_payload()
    payload["data"]["results"]["errors"]["total"] = 65430  # items sum to 65429
    with pytest.raises(ValueError, match="invariant"):
        make_agent(payload).metric_snapshot(SFSU, "2026-10-01")


def test_breakdown_sha256_stable_across_runs():
    one = make_agent().metric_snapshot(SFSU, "2026-10-01", include_breakdown=True)
    two = make_agent().metric_snapshot(SFSU, "2026-10-01", include_breakdown=True)
    assert one["breakdown_file"]["path"] == "sfsu_2026-10-01_breakdown.json"
    assert one["breakdown_file"]["sha256"] == two["breakdown_file"]["sha256"]
    assert one["_breakdown"] == two["_breakdown"]
    assert json.loads(one["_breakdown"])["aggregates"] == sfsu_payload()


def test_metric_snapshots_loops_orgs_and_dates():
    a = make_agent()
    snaps = a.metric_snapshots([SFSU], ["2026-09-01", "2026-10-01"])
    assert [s["as_of"] for s in snaps] == ["2026-09-01", "2026-10-01"]


# -- CLI -------------------------------------------------------------------


def test_cli_refuses_write(capsys):
    assert query_cli.run(["metric-snapshot", "--org", "sfsu", "--write"]) == 4
    assert "read-only" in capsys.readouterr().err


def test_snapshot_dates_monthly(monkeypatch):
    class _Date(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 10, 9)

    monkeypatch.setattr(query_cli.dt, "date", _Date)
    assert query_cli._snapshot_dates([], "2026-07-15") == [
        "2026-08-01", "2026-09-01", "2026-10-01", None]
    assert query_cli._snapshot_dates(["2026-08-01"], "2026-08-01") == [
        "2026-08-01", "2026-09-01", "2026-10-01", None]
    assert query_cli._snapshot_dates([], None) == [None]


def test_write_snapshots_files(tmp_path):
    snap = make_agent().metric_snapshot(SFSU, "2026-10-01", include_breakdown=True)
    written = query_cli._write_snapshots([snap], str(tmp_path))
    assert [p.split("\\")[-1].split("/")[-1] for p in written] == [
        "sfsu_2026-10-01.json", "sfsu_2026-10-01_breakdown.json"]
    saved = json.loads((tmp_path / "sfsu_2026-10-01.json").read_text("utf-8"))
    assert "_breakdown" not in saved
    body = (tmp_path / "sfsu_2026-10-01_breakdown.json").read_bytes()
    assert hashlib.sha256(body).hexdigest() == saved["breakdown_file"]["sha256"]


# -- review fixes ------------------------------------------------------------


class _ByDateDashboard(_Dashboard):
    """Sonoma 2026-09-01 really did this: types sum to one more than the total."""

    def aggregates(self, org=None, **kw):
        payload = super().aggregates(org, **kw)
        if kw.get("date_filter") == "2026-09-01":
            payload["data"]["results"]["errors"]["total"] -= 1
        return payload


def make_backfill_agent():
    a = make_agent()
    a.client.dashboard = _ByDateDashboard(sfsu_payload())
    return a


def test_metric_snapshots_skips_bad_date_when_asked():
    skipped = []
    snaps = make_backfill_agent().metric_snapshots(
        [SFSU], ["2026-08-01", "2026-09-01", "2026-10-01"], skipped=skipped)
    assert [s["as_of"] for s in snaps] == ["2026-08-01", "2026-10-01"]
    assert len(skipped) == 1
    assert skipped[0]["org"] == SFSU and skipped[0]["as_of"] == "2026-09-01"
    assert "invariant" in skipped[0]["error"]


def test_metric_snapshots_raises_without_skip_list():
    with pytest.raises(agent_mod.SnapshotInvariantError):
        make_backfill_agent().metric_snapshots([SFSU], ["2026-09-01"])


def test_cli_backfill_writes_good_dates_and_exits_5(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(query_cli, "Agent", lambda **kw: make_backfill_agent())
    code = query_cli.run([
        "metric-snapshot", "--org", "sfsu", "--out", str(tmp_path),
        "--as-of", "2026-08-01", "--as-of", "2026-09-01", "--as-of", "2026-10-01",
    ])
    assert code == 5
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "sfsu_2026-08-01.json", "sfsu_2026-10-01.json"]
    out = json.loads(capsys.readouterr().out)
    assert [s["as_of"] for s in out["skipped"]] == ["2026-09-01"]


@pytest.mark.parametrize("bad", ["2026-10", "2026-13-01", "20261001"])
def test_cli_bad_date_is_usage_error(bad):
    with pytest.raises(SystemExit) as exc:
        query_cli.run(["metric-snapshot", "--org", "sfsu", "--as-of", bad])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        query_cli.run(["metric-snapshot", "--org", "sfsu", "--monthly-from", bad])
    assert exc.value.code == 2


def test_resolve_org_accepts_campus_code():
    assert make_agent().resolve_org("sfsu") == SFSU
    assert make_agent().resolve_org("SFSU") == SFSU
