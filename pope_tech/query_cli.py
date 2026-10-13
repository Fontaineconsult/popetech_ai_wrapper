"""``ptq`` - the agent-facing query CLI.

Designed to answer one question per invocation and print compact, trimmed JSON
so an assistant can parse it cheaply. Read-only by default; ``--write`` opts in
to state changes.

    ptq orgs
    ptq summary                         # all orgs, one-glance snapshot
    ptq find sonoma                     # websites matching "sonoma" (all orgs)
    ptq site www.sonoma.edu --org sonoma
    ptq aggregates --all-orgs
    ptq list websites --all-orgs --where scan_count>0 \
        --sort latest_scan_errors_per_page --top 10 \
        --fields name,full_url,latest_scan_errors_per_page
    ptq raw GET /organizations/<slug>/groups
    ptq catalog                         # what this tool can do
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from typing import Any, List, Optional

from .agent import Agent, WEBSITE_FIELDS
from .exceptions import PopeTechError

try:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console is cp1252 by default
except Exception:  # pragma: no cover
    pass


def _emit(value: Any, *, compact: bool = False) -> None:
    if hasattr(value, "status_code"):  # raw requests.Response
        print(f"<Response {value.status_code} {value.headers.get('Content-Type','')}>")
        return
    if compact:
        print(json.dumps(value, ensure_ascii=False, default=str))
    else:
        print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _split_fields(value: str) -> List[str]:
    return [f.strip() for f in value.split(",") if f.strip()]


def _unmangle(path: str) -> str:
    """Undo Git-Bash-for-Windows rewriting a leading-slash arg into a file path.

    ``/organizations/x`` becomes ``C:/Program Files/Git/organizations/x`` under
    Git Bash; recover the original path so ``raw`` works in any shell.
    """
    if re.match(r"^[A-Za-z]:[\\/]", path) and "Git" in path and "/" in path:
        idx = path.rfind("/Git")
        if idx == -1:
            idx = path.find("Git")
            rest = path[idx + 3:]
        else:
            rest = path[idx + 4:]
        return rest or "/"
    return path


CATALOG = {
    "tool": "ptq - Pope Tech query CLI",
    "default_mode": "read-only (pass --write to allow changes)",
    "global_flags": {
        "--org": "org slug or fuzzy name fragment (e.g. 'sonoma')",
        "--all-orgs": "fan out across every accessible organization",
        "--write": "allow state-changing requests",
        "--compact": "single-line JSON output",
    },
    "commands": {
        "orgs": "list accessible organizations (slug, name, plan)",
        "summary": "per-org snapshot: plan, website/user totals, issue totals",
        "find <text>": "find websites by name/URL fragment + key metrics",
        "site <name|id>": "one website: details + latest-scan issue totals",
        "documents <name|id>": (
            "PDF/Word document accessibility summary for one website "
            "(total, untagged, with-errors, scan-failed, accessible)"
        ),
        "aggregates": "dashboard issue totals per category (--top N items)",
        "metric-snapshot": (
            "read-only popetech-metric-snapshot/1 JSON per org per date: WAVE "
            "errors in 8 categories (+ raw types), alerts, page coverage; "
            "--as-of YYYY-MM-DD (repeatable) or --monthly-from YYYY-MM-DD, "
            "--out DIR writes <campus>_<as_of>.json, --include-breakdown. "
            "Exit 0 ok; 2 bad date; 4 --write given; 5 some dates skipped "
            "because Pope Tech's payload didn't add up (listed under "
            "'skipped', the rest still written)"
        ),
        "list <resource>": (
            "generic list with --fields/--where/--sort/--desc/--top; "
            "resources: websites, scans, scan-containers, crawls, reports, users"
        ),
        "users": "list users in an org",
        "settings [key]": (
            "org settings, trimmed ('--full' keeps big blobs); with a key "
            "(e.g. 'emails') just that value"
        ),
        "settings-set <type>": (
            "save one settings form (--write required); -f k=v fields or -d "
            "JSON body; types: email-reports (report_subject, report_body), "
            "email-invites (invite_subject, invite_message, support_team_name, "
            "support_team_email), organization_defaults, security, shibboleth, "
            "accessibility_progress_report, default_timezone; email types "
            "prefill omitted fields from current values"
        ),
        "raw <METHOD> <path>": "call any endpoint; -q k=v query, -d JSON body",
        "catalog": "print this capability catalog",
    },
    "where_operators": ["=", "!=", "~ (contains)", ">", "<", ">=", "<="],
    "examples": [
        "ptq summary",
        "ptq find sonoma",
        "ptq site www.sonoma.edu --org sonoma",
        "ptq documents financialaid --org sonoma",
        "ptq aggregates --all-orgs --top 5",
        "ptq metric-snapshot --all-orgs --as-of 2026-10-01 --out snapshots/",
        "ptq list websites --all-orgs --where scan_count>0 --sort latest_scan_errors_per_page --top 10 --fields name,latest_scan_errors_per_page",
    ],
}


def build_parser() -> argparse.ArgumentParser:
    # Shared flags, accepted *after* the command name (the natural position).
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--org", help="Org slug or fuzzy name fragment.")
    common.add_argument("--all-orgs", action="store_true", help="Span all orgs.")
    common.add_argument("--write", action="store_true", help="Allow state changes.")
    common.add_argument("--compact", action="store_true", help="Single-line JSON.")
    common.add_argument("--token", help="Bearer token (default: env POPE_TECH_API_KEY).")

    p = argparse.ArgumentParser(
        prog="ptq", description="Pope Tech query CLI (read-only by default)."
    )
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("orgs", parents=[common], help="List accessible organizations.")
    sub.add_parser("catalog", parents=[common], help="Print capability catalog.")
    sub.add_parser("summary", parents=[common], help="Per-org snapshot.")

    f = sub.add_parser("find", parents=[common], help="Find websites by name/URL.")
    f.add_argument("text", nargs="?", default=None)
    f.add_argument("--top", type=int, default=None)
    f.add_argument("--fields", type=_split_fields, default=list(WEBSITE_FIELDS))
    f.add_argument("--sort", default="latest_scan_errors_per_page")

    s = sub.add_parser("site", parents=[common], help="One website overview.")
    s.add_argument("name")

    dq = sub.add_parser(
        "documents", parents=[common],
        help="Document (PDF/Word) accessibility summary for a website.",
    )
    dq.add_argument("name")

    a = sub.add_parser("aggregates", parents=[common], help="Dashboard issue totals.")
    a.add_argument("--top", type=int, default=3)
    a.add_argument("-q", "--query", action="append", default=[], metavar="K=V")

    ms = sub.add_parser(
        "metric-snapshot", parents=[common],
        help="Read-only metric snapshot JSON per org per date.",
    )
    ms.add_argument(
        "--as-of", action="append", default=[], metavar="YYYY-MM-DD",
        type=_iso_date, help="Snapshot date; repeatable. Default: today.",
    )
    ms.add_argument(
        "--monthly-from", default=None, metavar="YYYY-MM-DD", type=_iso_date,
        help="The 1st of each month from this date up to today, plus today.",
    )
    ms.add_argument("--out", default=None, metavar="DIR", help="Write files here.")
    ms.add_argument(
        "--include-breakdown", action="store_true",
        help="Also write the raw payload as <campus>_<as_of>_breakdown.json.",
    )

    lst = sub.add_parser("list", parents=[common], help="Generic analytical list.")
    lst.add_argument("resource")
    lst.add_argument("--fields", type=_split_fields, default=None)
    lst.add_argument("--where", action="append", default=[], metavar="EXPR")
    lst.add_argument("--sort", default=None)
    lst.add_argument("--desc", action="store_true", default=True)
    lst.add_argument("--asc", dest="desc", action="store_false")
    lst.add_argument("--top", type=int, default=None)
    lst.add_argument("-q", "--query", action="append", default=[], metavar="K=V")

    u = sub.add_parser("users", parents=[common], help="List users in an org.")
    u.add_argument("--fields", type=_split_fields, default=None)

    st = sub.add_parser("settings", parents=[common], help="Org settings (trimmed).")
    st.add_argument("key", nargs="?", default=None, help="One setting, e.g. emails.")
    st.add_argument("--full", action="store_true", help="Keep large blobs.")

    ss = sub.add_parser(
        "settings-set", parents=[common],
        help="Save one settings form (requires --write).",
    )
    ss.add_argument("type", help="Settings type, e.g. email-reports.")
    ss.add_argument(
        "-f", "--field", action="append", default=[], metavar="K=V",
        help="Form field; repeatable. Email types prefill omitted fields.",
    )
    ss.add_argument("-d", "--data", default=None, help="JSON body (overrides -f).")

    r = sub.add_parser("raw", parents=[common], help="Call any endpoint directly.")
    r.add_argument("method")
    r.add_argument("path")
    r.add_argument("-q", "--query", action="append", default=[], metavar="K=V")
    r.add_argument("-d", "--data", default=None, help="JSON body for writes.")
    return p


def _kv(pairs: List[str]) -> dict:
    out = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise SystemExit(f"Invalid k=v pair: {pair!r}")
        k, v = pair.split("=", 1)
        out[k] = v
    return out


def _iso_date(value: str) -> str:
    """argparse type for YYYY-MM-DD; a bad date is a usage error (exit 2).

    The API silently ignores any other format and returns current data, so a
    typo must never reach it.
    """
    value = value.strip()
    try:
        if len(value) != 10:
            raise ValueError
        dt.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected YYYY-MM-DD, got {value!r}"
        ) from None
    return value


def _snapshot_dates(as_of: List[str], monthly_from: Optional[str]) -> List[Optional[str]]:
    """Dates for ``metric-snapshot``; ``None`` is today, pulled undated."""
    dates: List[Optional[str]] = list(dict.fromkeys(as_of))
    if monthly_from:
        start = dt.date.fromisoformat(monthly_from)
        today = dt.date.today()
        month = start.replace(day=1)
        if month < start:
            month = (month + dt.timedelta(days=32)).replace(day=1)
        while month < today:  # today itself is the undated pull below
            if month.isoformat() not in dates:
                dates.append(month.isoformat())
            month = (month + dt.timedelta(days=32)).replace(day=1)
        dates.append(None)
    return dates or [None]


def _write_snapshots(snapshots: List[dict], out: str) -> List[str]:
    """Write snapshot (+ breakdown) files; return the paths written."""
    os.makedirs(out, exist_ok=True)
    written = []
    for snap in snapshots:
        breakdown = snap.pop("_breakdown", None)
        stem = snap["org"]["campus"] or snap["org"]["slug"]
        path = os.path.join(out, f"{stem}_{snap['as_of']}.json")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(snap, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        written.append(path)
        if breakdown is not None:
            bpath = os.path.join(out, snap["breakdown_file"]["path"])
            with open(bpath, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(breakdown)
            written.append(bpath)
    return written


class _PartialResult(Exception):
    """Output to print before exiting 5: some snapshots were skipped."""

    def __init__(self, result: Any) -> None:
        super().__init__("partial result")
        self.result = result


def run(argv: List[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "metric-snapshot" and args.write:
        print("error: metric-snapshot is read-only; drop --write", file=sys.stderr)
        return 4
    agent = Agent(token=args.token, writable=args.write, default_org=args.org)
    try:
        result = _dispatch(agent, args)
    except _PartialResult as partial:
        _emit(partial.result, compact=args.compact)
        for item in partial.result["skipped"]:
            print(f"skipped: {item['org']} {item['as_of']}: {item['error']}",
                  file=sys.stderr)
        return 5
    except (PopeTechError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if getattr(exc, "errors", None):
            print(json.dumps(exc.errors, indent=2), file=sys.stderr)
        return 1
    finally:
        agent.close()
    _emit(result, compact=args.compact)
    return 0


def _dispatch(agent: Agent, args: argparse.Namespace) -> Any:
    cmd = args.command
    all_orgs = args.all_orgs

    if cmd == "catalog":
        return CATALOG
    if cmd == "orgs":
        return agent.orgs()
    if cmd == "summary":
        if args.org and not all_orgs:
            return agent.org_summary(args.org)
        return agent.all_orgs_summary()
    if cmd == "find":
        return agent.find_websites(
            args.text, org=args.org, all_orgs=all_orgs or not args.org,
            limit=args.top, sort_by=args.sort, fields=args.fields,
        )
    if cmd == "site":
        return agent.website_overview(args.name, org=args.org)
    if cmd == "documents":
        return agent.documents_summary(args.name, org=args.org)
    if cmd == "aggregates":
        return agent.aggregates(
            org=args.org, all_orgs=all_orgs, top=args.top, **_kv(args.query)
        )
    if cmd == "metric-snapshot":
        orgs = agent._org_slugs() if all_orgs else [args.org]
        skipped: List[dict] = []
        snapshots = agent.metric_snapshots(
            orgs, _snapshot_dates(args.as_of, args.monthly_from),
            include_breakdown=args.include_breakdown, skipped=skipped,
        )
        if args.out:
            result: Any = {"written": _write_snapshots(snapshots, args.out)}
        else:
            for snap in snapshots:
                snap.pop("_breakdown", None)
            result = snapshots[0] if len(snapshots) == 1 else snapshots
        if skipped:
            if not args.out:
                result = {"snapshots": snapshots, "skipped": skipped}
            else:
                result["skipped"] = skipped
            raise _PartialResult(result)
        return result
    if cmd == "users":
        return agent.query("users", org=args.org, all_orgs=all_orgs, fields=args.fields)
    if cmd == "settings":
        return agent.org_settings(args.org, args.key, full=args.full)
    if cmd == "settings-set":
        values = json.loads(args.data) if args.data else _kv(args.field)
        if not values:
            raise SystemExit("settings-set needs -f k=v fields or a -d JSON body")
        # Email forms get partial-update semantics: omitted fields are
        # prefilled from the current values instead of being blanked.
        if args.type == "email-reports" and not args.data:
            return agent.set_report_email(
                subject=values.get("report_subject"),
                body=values.get("report_body"),
                org=args.org,
            )
        if args.type == "email-invites" and not args.data:
            return agent.set_invite_email(
                subject=values.get("invite_subject"),
                message=values.get("invite_message"),
                support_team_name=values.get("support_team_name"),
                support_team_email=values.get("support_team_email"),
                org=args.org,
            )
        return agent.update_setting(args.type, values, org=args.org)
    if cmd == "list":
        return agent.query(
            args.resource, org=args.org, all_orgs=all_orgs,
            fields=args.fields, where=args.where, sort_by=args.sort,
            descending=args.desc, top=args.top, **_kv(args.query),
        )
    if cmd == "raw":
        body = json.loads(args.data) if args.data else None
        return agent.raw(
            args.method, _unmangle(args.path), params=_kv(args.query), json=body
        )
    raise SystemExit(f"unknown command {cmd}")


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
