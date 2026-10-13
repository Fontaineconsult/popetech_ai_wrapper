"""Agent facade: a query-oriented layer over :class:`PopeTechClient`.

This is the interface an assistant uses to answer open-ended questions about the
Pope Tech data. It adds the things that make ad-hoc querying efficient:

- fuzzy resolution of org / website names to slugs and public IDs,
- trimming of the very large aggregate payloads down to the numbers that matter,
- cross-organization fan-out (the token here spans several CSU campuses),
- a generic analytical list with field projection, filtering, sorting, top-N.

It is read-only by default (``safe_mode=True``); construct with
``writable=True`` only when a query is explicitly meant to change state.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import wave_categories as wc
from .client import PopeTechClient
from .projection import apply_filters, pluck, project, sort_items

# The six WAVE result categories Pope Tech reports.
CATEGORIES = ("errors", "contrast", "alerts", "features", "structural", "aria")

# Compact field set for website listings (keeps payloads small).
WEBSITE_FIELDS = (
    "public_id",
    "name",
    "full_url",
    "group_name",
    "scan_count",
    "active_pages_count",
    "all_pages_count",
    "latest_scan_errors_per_page",
    "latest_scan_alerts_per_page",
)

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SNAPSHOT_SCHEMA = "popetech-metric-snapshot/1"


class SnapshotInvariantError(ValueError):
    """A Pope Tech payload whose error types don't add up to its total."""


def _today() -> dt.date:
    return dt.date.today()


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _unwrap(value: Any) -> Any:
    return value["data"] if isinstance(value, Mapping) and "data" in value else value


def _num(value: Any) -> float:
    if isinstance(value, str):
        value = value.replace(",", "")  # counts can arrive as "1,112"
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _item_rows(items: Any) -> List[Any]:
    """Aggregate ``items`` as a list: errors/alerts send a list, others a dict."""
    if isinstance(items, Mapping):
        return list(items.values())
    if isinstance(items, list):
        return items
    return []


class Agent:
    def __init__(
        self,
        *,
        token: Optional[str] = None,
        writable: bool = False,
        default_org: Optional[str] = None,
        client: Optional[PopeTechClient] = None,
    ) -> None:
        self.client = client or PopeTechClient(
            token=token, default_org=default_org, safe_mode=not writable
        )
        self._org_cache: Optional[List[Dict[str, Any]]] = None

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "Agent":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- organizations -----------------------------------------------------

    def orgs(self) -> List[Dict[str, Any]]:
        """Compact list of accessible organizations: slug, name, plan."""
        if self._org_cache is None:
            self._org_cache = self.client.account.organizations()
        return [
            {"slug": o.get("slug"), "name": o.get("name"), "plan": o.get("plan")}
            for o in self._org_cache
        ]

    def _org_slugs(self) -> List[str]:
        return [o["slug"] for o in self.orgs() if o.get("slug")]

    def resolve_org(self, text: Optional[str]) -> str:
        """Map a slug, name fragment, or abbreviation to an exact org slug."""
        if not text:
            if self.client.default_org:
                return self.client.default_org
            slugs = self._org_slugs()
            if len(slugs) == 1:
                return slugs[0]
            raise ValueError(
                f"Ambiguous org; specify one of: {', '.join(slugs)}"
            )
        needle = text.strip().lower()
        orgs = self.orgs()
        for o in orgs:  # exact slug
            if o["slug"] == needle:
                return o["slug"]
        for slug, code in wc.CAMPUS_CODES.items():  # campus code (sfsu, ssu, csueb)
            if code == needle and slug in self._org_slugs():
                return slug
        for o in orgs:  # substring on slug or name
            if needle in o["slug"].lower() or needle in (o["name"] or "").lower():
                return o["slug"]
        # fuzzy fallback
        names = {o["slug"]: f"{o['slug']} {o['name']}".lower() for o in orgs}
        best = difflib.get_close_matches(needle, list(names.values()), n=1, cutoff=0.3)
        if best:
            for slug, blob in names.items():
                if blob == best[0]:
                    return slug
        raise ValueError(f"No organization matches {text!r}. Have: {self._org_slugs()}")

    def _orgs_for(self, org: Optional[str], all_orgs: bool) -> List[str]:
        return self._org_slugs() if all_orgs else [self.resolve_org(org)]

    # -- websites ----------------------------------------------------------

    def find_websites(
        self,
        query: Optional[str] = None,
        *,
        org: Optional[str] = None,
        all_orgs: bool = False,
        limit: Optional[int] = None,
        sort_by: str = "latest_scan_errors_per_page",
        fields: Sequence[str] = WEBSITE_FIELDS,
    ) -> List[Dict[str, Any]]:
        """Find websites by name/URL fragment, with key metrics attached.

        Searches one org (or all). With no ``query`` it returns everything.
        Results carry an ``org`` key and are sorted by ``sort_by`` descending.
        """
        needle = (query or "").strip().lower()
        rows: List[Dict[str, Any]] = []
        for slug in self._orgs_for(org, all_orgs):
            for site in self.client.websites.iterate(org=slug):
                hay = f"{site.get('name','')} {site.get('full_url','')}".lower()
                if needle and needle not in hay:
                    continue
                row = project(site, fields)
                row["org"] = slug
                rows.append(row)
        if sort_by:
            rows = sort_items(rows, sort_by, descending=True)
        if limit:
            rows = rows[:limit]
        return rows

    def resolve_website(self, name_or_id: str, org: str) -> Dict[str, Any]:
        """Return the website dict for a public_id or best name/URL match."""
        if _UUID_RE.match(name_or_id.strip()):
            return _unwrap(self.client.websites.get(name_or_id.strip(), org=org))
        matches = self.find_websites(name_or_id, org=org)
        if not matches:
            raise ValueError(f"No website matches {name_or_id!r} in {org}")
        return _unwrap(self.client.websites.get(matches[0]["public_id"], org=org))

    def website_overview(
        self, name_or_id: str, *, org: Optional[str] = None
    ) -> Dict[str, Any]:
        """Full picture of one website: core details + latest scan totals.

        Merges the list-view row (which carries scan/page-count metrics) with the
        detail endpoint (notes/config), since neither alone has everything.
        """
        slug = self.resolve_org(org)
        row: Dict[str, Any] = {}
        if _UUID_RE.match(name_or_id.strip()):
            site = _unwrap(self.client.websites.get(name_or_id.strip(), org=slug))
        else:
            matches = self.find_websites(name_or_id, org=slug)
            if not matches:
                raise ValueError(f"No website matches {name_or_id!r} in {slug}")
            row = matches[0]
            site = _unwrap(self.client.websites.get(row["public_id"], org=slug))
        wid = site.get("public_id") or row.get("public_id")

        def pick(key: str) -> Any:
            value = site.get(key)
            return value if value is not None else row.get(key)

        overview: Dict[str, Any] = {
            "org": slug,
            "public_id": wid,
            "name": pick("name"),
            "full_url": pick("full_url"),
            "group_name": pick("group_name"),
            "scan_count": pick("scan_count"),
            "active_pages_count": pick("active_pages_count"),
            "all_pages_count": pick("all_pages_count"),
            "notes": pick("notes"),
        }
        try:
            agg = self.client.websites.latest_scan_container_aggregates(wid, org=slug)
            overview["latest_scan"] = self.summarize_aggregates(agg)
        except Exception as exc:  # noqa: BLE001 - absence of scans is fine
            overview["latest_scan"] = {"error": str(exc)}
        return overview

    # -- documents ---------------------------------------------------------

    def documents_summary(
        self, name_or_id: str, *, org: Optional[str] = None
    ) -> Dict[str, Any]:
        """Summarize document (PDF/Word) accessibility for one website.

        Uses the Pope Tech *document inventory* (``client.documents``), not WAVE
        page errors. Returns totals plus how many documents are untagged, have
        errors, failed to scan (403/404), and are effectively accessible
        (tagged, zero errors, scanned OK).
        """
        slug = self.resolve_org(org)
        if _UUID_RE.match(name_or_id.strip()):
            wid = name_or_id.strip()
            name = name_or_id.strip()
        else:
            matches = self.find_websites(name_or_id, org=slug)
            if not matches:
                raise ValueError(f"No website matches {name_or_id!r} in {slug}")
            wid = matches[0]["public_id"]
            name = matches[0].get("name")
        docs = list(self.client.documents.iterate(wid, org=slug))

        def failed(d: Mapping[str, Any]) -> bool:
            return pluck(d, "scan_items.status") == "error"

        by_type: Dict[str, int] = {}
        for d in docs:
            key = d.get("type") or "unknown"
            by_type[key] = by_type.get(key, 0) + 1
        with_errors = sum(1 for d in docs if _num(d.get("errors")) > 0)
        scan_failed = sum(1 for d in docs if failed(d))
        accessible = sum(
            1
            for d in docs
            if d.get("is_tagged") and _num(d.get("errors")) == 0 and not failed(d)
        )
        return {
            "org": slug,
            "website": name,
            "public_id": wid,
            "total": len(docs),
            "by_type": by_type,
            "untagged": sum(1 for d in docs if not d.get("is_tagged")),
            "with_errors": with_errors,
            "scan_failed": scan_failed,
            "accessible": accessible,
            "needs_fix": len(docs) - accessible,
        }

    # -- aggregates --------------------------------------------------------

    @staticmethod
    def summarize_aggregates(raw: Any, *, top: int = 3) -> Dict[str, Any]:
        """Trim a giant aggregates payload to per-category totals (+ top items)."""
        results = pluck(raw, "data.results")
        if results is None:
            results = pluck(raw, "results", {})
        summary: Dict[str, Any] = {}
        if not isinstance(results, Mapping):
            return summary
        for cat, block in results.items():
            if not isinstance(block, Mapping):
                continue
            total = block.get("total")
            items = block.get("items")
            if total is None and not items:
                continue  # skip empty/placeholder blocks (e.g. "totals": null)
            entry: Dict[str, Any] = {"total": total}
            if top and items:
                ranked = sorted(
                    (i for i in _item_rows(items) if isinstance(i, Mapping)),
                    key=lambda i: _num(i.get("count")),
                    reverse=True,
                )[:top]
                entry["top"] = [
                    {
                        "name": i.get("name"),
                        "count": i.get("count"),
                        "pages": i.get("pages"),
                    }
                    for i in ranked
                ]
            summary[cat] = entry
        return summary

    def aggregates(
        self,
        *,
        org: Optional[str] = None,
        all_orgs: bool = False,
        top: int = 3,
        **filters: Any,
    ) -> Dict[str, Any]:
        """Dashboard result totals, trimmed. One org or all, keyed by slug."""
        out: Dict[str, Any] = {}
        for slug in self._orgs_for(org, all_orgs):
            raw = self.client.dashboard.aggregates(org=slug, **filters)
            out[slug] = self.summarize_aggregates(raw, top=top)
        return out if (all_orgs or len(out) != 1) else next(iter(out.values()))

    # -- metric snapshots --------------------------------------------------

    def metric_snapshot(
        self,
        org: Optional[str] = None,
        as_of: Optional[str] = None,
        include_breakdown: bool = False,
    ) -> Dict[str, Any]:
        """One ``popetech-metric-snapshot/1`` record for an org on a date.

        ``as_of`` is ``YYYY-MM-DD``; ``None`` means today, pulled without a
        ``date_filter``. Read-only. With ``include_breakdown`` the result also
        carries the serialized breakdown file under ``_breakdown``, which is not
        part of the contract: callers write it out and drop the key.
        """
        slug = self.resolve_org(org)
        today = _today().isoformat()
        if as_of is not None:
            as_of = as_of.strip()
            try:
                if not _DATE_RE.match(as_of):
                    raise ValueError
                dt.date.fromisoformat(as_of)
            except ValueError:
                # The API ignores any other format and returns current data.
                raise ValueError(f"as_of must be YYYY-MM-DD, got {as_of!r}") from None
        query = {"date_filter": as_of or today}
        retrieved_at = _utcnow().replace(microsecond=0).isoformat().replace("+00:00", "Z")
        filters = {"date_filter": as_of} if as_of else {}
        raw = self.client.dashboard.aggregates(org=slug, **filters)
        as_of = as_of or today

        sites: Optional[List[Any]] = None
        if as_of == today:
            sites = list(self.client.websites.iterate(org=slug))

        name = next((o["name"] for o in self.orgs() if o["slug"] == slug), None)
        snapshot: Dict[str, Any] = {
            "schema": SNAPSHOT_SCHEMA,
            "category_map_version": wc.CATEGORY_MAP_VERSION,
            "org": {"slug": slug, "campus": wc.CAMPUS_CODES.get(slug), "name": name},
            "as_of": as_of,
            "source": {
                "tool": "pope-tech",
                "endpoint": f"/organizations/{slug}/reports/aggregates",
                "query": query,
                "retrieved_at": retrieved_at,
            },
        }
        snapshot.update(self._snapshot_metrics(raw, sites))

        if include_breakdown:
            breakdown = {"aggregates": raw, "websites": sites}
            text = json.dumps(
                breakdown, sort_keys=True, indent=2, ensure_ascii=False, default=str
            ) + "\n"
            stem = snapshot["org"]["campus"] or slug
            snapshot["breakdown_file"] = {
                "path": f"{stem}_{as_of}_breakdown.json",
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
            snapshot["_breakdown"] = text
        else:
            snapshot["breakdown_file"] = None
        return snapshot

    def metric_snapshots(
        self,
        orgs: Sequence[Optional[str]],
        dates: Sequence[Optional[str]],
        include_breakdown: bool = False,
        skipped: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Snapshots for every org x date, one request at a time (rate limits).

        A snapshot whose payload fails the invariant raises, unless ``skipped``
        is given: then it is recorded there (org, as_of, error) and the loop
        carries on, so one inconsistent Pope Tech day doesn't sink a backfill.
        """
        out: List[Dict[str, Any]] = []
        for org in orgs:
            for as_of in dates:
                try:
                    out.append(self.metric_snapshot(
                        org, as_of, include_breakdown=include_breakdown
                    ))
                except SnapshotInvariantError as exc:
                    if skipped is None:
                        raise
                    skipped.append({
                        "org": self.resolve_org(org),
                        "as_of": as_of or _today().isoformat(),
                        "error": str(exc),
                    })
        return out

    @staticmethod
    def _snapshot_metrics(
        raw: Any, sites: Optional[List[Any]]
    ) -> Dict[str, Any]:
        """The data part of a snapshot: has_data, coverage, errors, alerts."""
        results = pluck(raw, "data.results")
        if results is None:
            results = pluck(raw, "results", {})
        if not isinstance(results, Mapping):
            results = {}
        errors_block = results.get("errors") or {}
        alerts_block = results.get("alerts") or {}
        pages = int(_num(pluck(results, "totals.pages")))
        # Before history starts the API sends zeros, not an error. That means
        # "no data", never "no errors".
        has_data = pages > 0 and any(
            _num(block.get("total")) or _item_rows(block.get("items"))
            for block in results.values()
            if isinstance(block, Mapping)
        )

        coverage: Dict[str, Any] = {
            "pages": pages if has_data else None,
            "pages_delta": (
                int(_num(pluck(results, "totals.pages_delta"))) if has_data else None
            ),
            "sites_total": None,
            "sites_scanned": None,
            "sites_basis": "current" if sites is not None else "unavailable_for_past_dates",
        }
        if sites is not None and has_data:
            coverage["sites_total"] = len(sites)
            coverage["sites_scanned"] = sum(
                1 for s in sites if _num(s.get("scan_count")) > 0
            )

        if not has_data:
            return {
                "has_data": False,
                "coverage": coverage,
                "errors": {
                    "incl_contrast": None,
                    "excl_contrast": None,
                    "excl_contrast_per_page": None,
                    "categories": {
                        key: {"count": None, "pages": None}
                        for key, _, _ in wc.CATEGORIES
                    },
                    "types": [],
                    "unmapped_error_keys": [],
                },
                "alerts": {"total": None, "per_page": None},
            }

        def rate(count: Optional[int]) -> Optional[float]:
            return round(count / pages, 4) if count is not None and pages else None

        types = []
        for item in _item_rows(errors_block.get("items")):
            if not isinstance(item, Mapping):
                continue
            key = item.get("key")
            types.append({
                "key": key,
                "name": item.get("name"),
                "category": wc.category_for(key),
                "count": int(_num(item.get("count"))),
                "pages": int(_num(item.get("pages"))),
            })
        types.sort(key=lambda t: t["count"], reverse=True)

        categories: Dict[str, Dict[str, Any]] = {}
        for key, _, _ in wc.CATEGORIES:
            members = [t for t in types if t["category"] == key]
            only = wc.single_type(key)
            categories[key] = {
                "count": sum(t["count"] for t in members),
                "pages": (
                    sum(t["pages"] for t in members if t["key"] == only)
                    if only else None
                ),
            }

        incl = int(_num(errors_block.get("total")))
        contrast = categories["contrast"]["count"]
        excl = sum(c["count"] for k, c in categories.items() if k != "contrast")
        summed = sum(c["count"] for c in categories.values())
        if summed != incl or excl != incl - contrast:
            raise SnapshotInvariantError(
                f"Snapshot invariant failed: categories sum to {summed}, "
                f"errors.total is {incl}, contrast is {contrast}; not writing"
            )

        alerts_total = int(_num(alerts_block.get("total")))
        return {
            "has_data": True,
            "coverage": coverage,
            "errors": {
                "incl_contrast": incl,
                "excl_contrast": excl,
                "excl_contrast_per_page": rate(excl),
                "categories": categories,
                "types": types,
                "unmapped_error_keys": sorted(
                    str(t["key"]) for t in types if t["category"] == wc.OTHER
                ),
            },
            "alerts": {"total": alerts_total, "per_page": rate(alerts_total)},
        }

    # -- per-org snapshot --------------------------------------------------

    def org_summary(self, org: Optional[str] = None) -> Dict[str, Any]:
        """One-glance org snapshot: plan, website/user totals, issue totals."""
        slug = self.resolve_org(org)
        detail = _unwrap(self.client.organizations.get(slug))
        snapshot: Dict[str, Any] = {
            "slug": slug,
            "name": detail.get("name"),
            "plan": detail.get("plan"),
            "websites": self._total(self.client.websites.list, slug),
            "users": self._total(self.client.users.list, slug),
        }
        snapshot["issues"] = self.summarize_aggregates(
            self.client.dashboard.aggregates(org=slug), top=0
        )
        return snapshot

    def all_orgs_summary(self) -> List[Dict[str, Any]]:
        return [self.org_summary(slug) for slug in self._org_slugs()]

    @staticmethod
    def _total(list_fn: Any, slug: str) -> Optional[int]:
        """Cheaply read meta.pagination.total without walking every page."""
        try:
            resp = list_fn(slug, limit=1)
        except TypeError:
            resp = list_fn(org=slug)
        if isinstance(resp, Mapping):
            total = pluck(resp, "meta.pagination.total")
            if total is not None:
                return total
            data = resp.get("data")
            if isinstance(data, list):
                return len(data)
        if isinstance(resp, list):
            return len(resp)
        return None

    # -- settings ----------------------------------------------------------

    def org_settings(
        self,
        org: Optional[str] = None,
        key: Optional[str] = None,
        *,
        full: bool = False,
    ) -> Any:
        """Org settings, trimmed for querying.

        With ``key`` (e.g. ``"emails"``) returns just that setting's value.
        Otherwise returns ``{key: value}`` for every setting; bulky blobs
        (the shibboleth certificate/metadata) are elided unless ``full``.
        """
        slug = self.resolve_org(org)
        if key:
            return self.client.settings.get(key, org=slug)
        raw = self.client.settings.all(org=slug)
        data = _unwrap(raw) or {}
        out: Dict[str, Any] = {}
        for name, entry in data.items():
            value = entry.get("value") if isinstance(entry, Mapping) else entry
            if not full and isinstance(value, Mapping):
                value = {
                    k: ("<elided>" if isinstance(v, str) and len(v) > 500 else v)
                    for k, v in value.items()
                }
            out[name] = value
        return out

    def update_setting(
        self, type: str, values: Mapping[str, Any], *, org: Optional[str] = None
    ) -> Any:
        """Save one settings form (``PUT settings?type=...``).

        Requires a writable agent; in read-only mode this raises
        :class:`SafeModeError` before touching the network. See
        :class:`pope_tech.resources.Settings` for the known types/shapes.
        """
        return self.client.settings.update(type, values, org=self.resolve_org(org))

    def set_report_email(
        self,
        *,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        org: Optional[str] = None,
    ) -> Any:
        """Update the scan-report notification email (subject and/or body)."""
        return self.client.settings.update_report_email(
            subject=subject, body=body, org=self.resolve_org(org)
        )

    def set_invite_email(self, *, org: Optional[str] = None, **fields: Any) -> Any:
        """Update the user-invite email; omitted fields keep current values."""
        return self.client.settings.update_invite_email(
            org=self.resolve_org(org), **fields
        )

    # -- generic analytical list ------------------------------------------

    _LISTABLE = {
        "websites": "websites",
        "scans": "scans",
        "scan-containers": "scan_containers",
        "scan_containers": "scan_containers",
        "crawls": "crawls",
        "reports": "reports",
        "users": "users",
    }

    def query(
        self,
        resource: str,
        *,
        org: Optional[str] = None,
        all_orgs: bool = False,
        fields: Optional[Sequence[str]] = None,
        where: Sequence[str] = (),
        sort_by: Optional[str] = None,
        descending: bool = True,
        top: Optional[int] = None,
        paginate: bool = True,
        **params: Any,
    ) -> List[Dict[str, Any]]:
        """Generic list across a resource with projection/filter/sort/top-N.

        Example: ``query("websites", all_orgs=True, where=["scan_count>0"],
        sort_by="latest_scan_errors_per_page", top=10)``.
        """
        key = self._LISTABLE.get(resource)
        if not key:
            raise ValueError(
                f"Unknown resource {resource!r}. Choose from: "
                f"{sorted(set(self._LISTABLE))}"
            )
        ns = getattr(self.client, key)
        rows: List[Dict[str, Any]] = []
        for slug in self._orgs_for(org, all_orgs):
            if paginate and hasattr(ns, "iterate"):
                items = list(ns.iterate(org=slug, **params))
            else:
                items = _unwrap(ns.list(org=slug, **params)) or []
            for item in items:
                if isinstance(item, Mapping):
                    item = {**item, "org": slug}
                rows.append(item)
        if where:
            rows = apply_filters(rows, list(where))
        if sort_by:
            rows = sort_items(rows, sort_by, descending=descending)
        if top:
            rows = rows[:top]
        if fields:
            projected = list(fields)
            if "org" not in projected:
                projected = projected + ["org"]
            rows = [project(r, projected) for r in rows]
        return rows

    # -- escape hatch ------------------------------------------------------

    def raw(self, method: str, path: str, **kwargs: Any) -> Any:
        return self.client.request(method, path, **kwargs)

    # documents_summary() added for Pope Tech document-accessibility queries.
