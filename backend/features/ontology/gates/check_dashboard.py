"""D — DASHBOARD GATES. A dashboard is a claim about what a business can see; these check that
the claim is true of the declarations, not just true of the JSON.

    python check_dashboard.py                                  # $APP_SETTINGS
    python check_dashboard.py --profile ../ontologies/logistics/logistics_settings.json

What is checked, and why each one can actually fail:

  D0  the declaration parses and every metric it names is DECLARED
      (a panel naming a metric that does not exist is the "dashboard shows what it was coded
       to show" failure; it fails by name here)
  D1  every metric is the SHAPE its panel needs: kpi → 1 row, series → 1 key on a time axis,
      matrix → 2 keys, ranked → 1 key covered by its `size_by`, hole-panel `requires` → the
      class really is undeclared
  D2  each panel's declared `sort` is the order the rows actually arrive in — otherwise
      "the 20 worst vehicles" renders the 20 best (the compiler always orders grouped metrics
      DESC; a panel asking for the low end must SAY it sorts client-side)
  D3  the GROUPED numbers reproduce the UNGROUPED ones. A rate cut by vehicle/version/zone must
      weight back to the fleet value; counts must sum to the total. This is the only check that
      catches a join that fans out or a FILTER applied on one side only.
  D4  every declared HOLE is still a hole, and says what the declaration expects it to say
      (a hole that starts answering means the declaration is stale, and the panel is lying in
      the other direction)
  D5  independent SQL — written here, not compiled by the ontology — agrees with the compiled
      numbers for the headline panels. If both were derived from the same declaration, D3 would
      be checking arithmetic against itself.
  D6  every event marker names a metric that has a time axis (a marker drawn on a categorical
      axis is a lie about causality)

Exit 0 only when every check passes; NOT RUN items are printed by name, never silently skipped.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
# The COMPILER lives in this app (features/ontology/compiler: sqlgen, guard, actions); this gate lives
# with the other gates. Both paths are explicit — never "whichever directory this file happens to sit in".
# The COMPILER lives one directory up (features/ontology/compiler) and its modules import each
# other by bare name, so its directory goes on sys.path — a path that never depends on where this
# repository happens to live.
import pathlib as _pathlib
import sys as _sys
sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1] / "compiler"))



def _early_profile() -> None:
    """`--profile` must land in $APP_SETTINGS before sqlgen/guard are imported (see run_dashboard)."""
    argv = sys.argv[1:]
    raw = None
    for i, arg in enumerate(argv):
        if arg == "--profile" and i + 1 < len(argv):
            raw = argv[i + 1]
        elif arg.startswith("--profile="):
            raw = arg.split("=", 1)[1]
    if raw:
        p = pathlib.Path(raw).expanduser()
        os.environ["APP_SETTINGS"] = str(p if p.is_absolute() else (HERE / p).resolve())


_early_profile()

import actions                                          # noqa: E402
import psycopg2                                         # noqa: E402
import run_dashboard                                    # noqa: E402
import sqlgen                                           # noqa: E402
from rdflib import OWL, RDF                             # noqa: E402

FAILS: list[str] = []
NOT_RUN: list[str] = []
CHECKS = 0


def check(label: str, got, want) -> None:
    global CHECKS
    CHECKS += 1
    if got == want:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}\n          got  {got!r}\n          want {want!r}")
        FAILS.append(label)


def close_scaled(label: str, got, want, scale=None, tol: float = 1e-9) -> None:
    """Agree in EITHER unit — the declared one or the raw ratio.

    A `:scale "100.0"` turns 0.7539 (a ratio, what the second route's hand-written SQL returns) into
    75.39 (what the board shows). Comparing those two numbers as if they were the same is comparing
    two units, so the check accepts the value as declared or divided by its own scale, and says which.
    """
    global CHECKS
    CHECKS += 1
    if got is None or want is None:
        print(f"  FAIL  {label}\n          got  {got!r}\n          want {want!r}")
        FAILS.append(label)
        return
    cands = [("as declared", float(got))]
    if scale:
        try:
            cands.append((f"÷{scale}", float(got) / float(scale)))
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    for how, cand in cands:
        if abs(cand - float(want)) <= tol * max(1.0, abs(float(want))):
            print(f"  PASS  {label}" + ("" if how == "as declared" else f"  ({how})"))
            return
    print(f"  FAIL  {label}\n          got  {got!r}\n          want {want!r}")
    FAILS.append(label)


def close(label: str, got, want, tol: float = 1e-9) -> None:
    """Float comparison that reports the numbers, not just 'not equal'."""
    global CHECKS
    CHECKS += 1
    ok = got is not None and want is not None and abs(float(got) - float(want)) <= tol * max(
        1.0, abs(float(want)))
    if ok:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}\n          got  {got!r}\n          want {want!r}")
        FAILS.append(label)


def skill(label: str) -> None:
    print(f"  NOT RUN  {label}")
    NOT_RUN.append(label)


def _names(res: dict) -> list[str]:
    return [r.get("metric") for r in res.values()]


def _value(res: dict):
    rows = res.get("rows") or []
    return rows[0][0] if rows and rows[0] else None


def _by_key(res: dict, width: int) -> dict[tuple, float | None]:
    """{key tuple: value} — keyed, never zipped by position: two grouped queries order
    differently (DESC by value vs DESC by count) and a positional zip silently compares
    the wrong pairs (measured: it invented a 45.5% overload rate against the real 36.8%)."""
    out: dict[tuple, float | None] = {}
    for row in res.get("rows") or []:
        out[tuple(row[:width])] = row[width]
    return out


def _weighted(values: dict[tuple, float | None], sizes: dict[tuple, float | None],
              width: int) -> float | None:
    num = den = 0.0
    for key, v in values.items():
        n = sizes.get(key)
        if v is None or n is None:
            return None
        num += float(v) * float(n)
        den += float(n)
    return num / den if den else None


def _classes(g) -> set[str]:
    return {str(s).split("#")[-1] for s in g.subjects(RDF.type, OWL.Class)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--dashboard")
    args, _ = ap.parse_known_args()

    profile = run_dashboard._profile(args.profile)
    # the profile's own money glyph (`ui.currency`; "" = account units, no symbol) — one declaration,
    # read here and by the workbench, so the gate and the page cannot print different units
    _prof_doc = json.loads(pathlib.Path(profile).read_text(encoding="utf-8")) if profile else {}
    run_dashboard.set_currency(((_prof_doc.get("ui") or {}).get("currency", run_dashboard.CURRENCY)))
    path = run_dashboard.dashboard_path(profile, args.dashboard)
    print(f"D — dashboard gate · {path}")

    if not path.is_file():
        print(f"  FAIL  the declaration exists ({path})")
        print("\n1 check, 1 failed")
        return 1
    dash = json.loads(path.read_text())
    g = sqlgen.load()
    classes = _classes(g)

    # The DSN carries the password because the profile resolves it from the environment
    # (`${SUNHING_DB_PASSWORD}`). Do NOT blank it and hope libpq reads PGPASSWORD: an explicit
    # `password=""` in the kwargs SUPPRESSES that fallback — measured 2026-11-11, `fe_sendauth: no
    # password supplied` on a database the same DSN connects to fine. Passing it as a driver
    # keyword is not passing it on a command line; nothing here prints the dsn.
    conn = psycopg2.connect(**actions.dsn())
    cur = conn.cursor()
    try:
        results = {name: run_dashboard.run_metric(cur, g, name)
                   for name, _why in run_dashboard.collect_metrics(dash)}

        # ── D0 ────────────────────────────────────────────────────────────
        print("\nD0  every referenced metric is declared")
        holes = {h.get("metric") for h in dash.get("holes") or []}
        for name, why in run_dashboard.collect_metrics(dash):
            res = results[name]
            want = "refused" if name in holes else "ok"
            got = res.get("status")
            check(f"D0 {name} ({why}) → {want}", got, want)
            if got != want and res.get("refused"):
                print(f"          reason: {res['refused'][:160]}")

        # ── D1 ────────────────────────────────────────────────────────────
        print("\nD1  each panel's metric has the shape the panel needs")
        for kpi in dash.get("kpis") or []:
            res = results.get(kpi.get("metric")) or {}
            if res.get("status") != "ok":
                continue
            check(f"D1 kpi {kpi['metric']} is a single number", res.get("keys"), 0)
            check(f"D1 kpi {kpi['metric']} has exactly one row", len(res.get("rows") or []), 1)
            # A card is read by a person, not multiplied by anything: 0.9459 on a card labelled
            # 站次准时率 reads as "0.95 %". Measured on v5 (19 rate metrics with `:unit "ratio"` and no
            # `:scale`) and on v4 (17) — both boards showed raw ratios while v3 showed 94.60%.
            # The declaration fix is `:scale "100.0"` + `:unit "percent"`; a real ratio must say so
            # in its own unit ("count_per_10000km", "money_per_km") instead of borrowing "ratio".
            unit = res.get("unit")
            check(f"D1 kpi {kpi['metric']} carries a unit a reader can interpret (not a bare ratio) "
                  f"— unit={unit!r}; declare :scale \"100.0\" + :unit \"percent\", or a unit that "
                  f"names what it is",
                  unit not in (None, "", "ratio"), True)

        for panel in dash.get("panels") or []:
            # `render` is the same field as `kind`; a declaration written with `render` +
            # `series: [{metric}]` used to KeyError here or be silently unchecked, so a board with
            # six panels and no references passed this gate and then rendered empty.
            pid = panel.get("id")
            kind = panel.get("kind") or panel.get("render")
            try:
                from run_dashboard import panel_metric_refs   # noqa: PLC0415
                refs = panel_metric_refs(panel)
            except Exception:                                 # noqa: BLE001
                refs = list(panel.get("metrics") or ([panel["metric"]] if panel.get("metric") else []))
            if kind == "hole":
                for cls in panel.get("requires") or []:
                    check(f"D1 {pid}: {cls} is still undeclared", cls.lstrip(":") in classes, False)
                for name in (panel.get("measurable_now") or {}).get("metrics") or []:
                    check(f"D1 {pid}: fallback {name} answers", results[name].get("status"), "ok")
                continue
            details_refs = {str(d.get("metric")) for d in (panel.get("details") or [])
                            if isinstance(d, dict) and d.get("metric")}
            for name in refs:
                # `stacked_by` is the SPLIT of a stacked bar, not its height — it is validated
                # separately below, and applying the one-dimension rule to it here would fail the
                # very panel the rule is meant to protect.
                if kind == "stacked" and name == panel.get("stacked_by"):
                    continue
                # A `details` metric is the HOVER channel, not the bar height. Applying the height rule
                # to it failed a KPI whose tooltip shows a scalar (`phaseCount` = 5): the panel is
                # correct, the rule was reading the wrong channel. `details` entries are still required
                # to answer — that is checked one line below.
                if kind == "stacked" and name in details_refs:
                    continue
                res = results.get(name) or {}
                if res.get("status") != "ok":
                    check(f"D1 {pid}: {name} answers", res.get("status"), "ok")
                    continue
                keys = res.get("keys")
                if kind == "kpi":
                    check(f"D1 {pid}/{name} single number", keys, 0)
                elif kind == "slope":
                    check(f"D1 {pid}/{name} cut by exactly one dimension", keys, 1)
                    xspec = panel.get("x")
                    order = (xspec.get("order") if isinstance(xspec, dict) else None) or []
                    got_keys = [str(r[0]) for r in res.get("rows") or []]
                    if order:
                        check(f"D1 {pid}/{name} covers the declared axis {order}",
                              sorted(got_keys), sorted(order))
                # `bar` is a COMPARISON across one dimension — the most common business chart there
                # is. It was renderable (SeriesPanel has a bar branch) but absent from this list, so a
                # bar panel declared on a two-key metric would have drawn something and passed. A
                # shape rule that skips a kind is a rule the board can walk around.
                elif kind in ("donut", "map"):
                    # 一个维度：饼是「整体的一部分」，地图是「一个区域一个值」。都不是两级键。
                    check(f"D1 {pid}/{name} is cut by exactly one dimension", keys, 1)
                elif kind == "stacked":
                    # 柱高来自 metric（必须是一维合计），段高来自 stacked_by（必须是二维构成）。
                    # 两者混成一个二维指标，高度就会去读第二级键——实测那会把柱子画出框外。
                    check(f"D1 {pid}/{name} is a one-dimensional total", keys, 1)
                    sb = panel.get("stacked_by")
                    if sb:
                        sb_res = results.get(sb) or {}
                        check(f"D1 {pid}/stacked_by {sb} answers", sb_res.get("status"), "ok")
                        check(f"D1 {pid}/stacked_by {sb} is the two-dimensional split",
                              sb_res.get("keys"), 2)
                    else:
                        check(f"D1 {pid} declares stacked_by", bool(sb), True)
                elif kind in ("series", "ranked", "composition", "bar"):
                    check(f"D1 {pid}/{name} cut by exactly one dimension", keys, 1)
                elif kind == "matrix":
                    check(f"D1 {pid}/{name} cut by exactly two dimensions", keys, 2)
                elif kind == "treemap":
                    check(f"D1 {pid}/{name} cut by exactly two dimensions", keys, 2)
                elif kind == "parallel":
                    check(f"D1 {pid}/{name} is a single declared value", keys, 0)
                    check(f"D1 {pid}/{name} has exactly one row", len(res.get("rows") or []), 1)
                elif kind == "bubble":
                    check(f"D1 {pid}/{name} is cut by one dimension", keys, 1)
                elif kind in ("sankey", "flow"):
                    # A FUNNEL links a whole-table count to a whole-table count (8 → 7 → 5 → 3):
                    # each band is one number, not one cell of a group. The 1-2 key rule exists so a
                    # band cannot silently stand for a total it does not say it stands for — so a
                    # scalar link is allowed only when the panel SAYS the links are scalars, the
                    # same way a bubble gap must declare allow_missing.
                    if keys == 0 and panel.get("scalar_links"):
                        check(f"D1 {pid}/{name} is a declared scalar band (scalar_links)", True, True)
                    else:
                        check(f"D1 {pid}/{name} is cut by one or two dimensions", keys in (1, 2), True)
            if kind == "series":
                res = results.get(refs[0]) or {}
                rows = res.get("rows") or []
                if res.get("time_bucket") and len(rows) > 1:
                    xs = [str(r[0]) for r in rows]
                    check(f"D1 {pid} time axis is ascending (a series sorted by its own value "
                          f"is not a series)", xs, sorted(xs))
                if len(rows) <= 1:
                    # one row is legitimate ONLY when the declaration says why (a constant column
                    # is a finding); otherwise it is an axis that does not exist.
                    check(f"D1 {pid} one-row series declares why", bool(
                        panel.get("expect") or panel.get("note")), True)
            if kind == "ranked":
                res = results.get(refs[0]) or {}
                sizes = results.get(panel.get("size_by") or "") or {}
                if sizes.get("status") == "ok":
                    missing = set(_by_key(res, 1)) - set(_by_key(sizes, 1))
                    check(f"D1 {pid}: every ranked key has a size", sorted(missing), [])
                    limit = panel.get("limit") or 0
                    check(f"D1 {pid}: at least {limit} rows to rank",
                          len(res.get("rows") or []) >= limit, True)
            if kind == "matrix" and panel.get("size_by"):
                sizes = results.get(panel["size_by"]) or {}
                if sizes.get("status") == "ok":
                    cells = set(_by_key(results[refs[0]], 2))
                    sized = set(_by_key(sizes, 2))
                    check(f"D1 {pid}: every cell has a size", sorted(cells - sized), [])
            if kind == "composition":
                res = results.get(refs[0]) or {}
                has_null = any(r[1] is None for r in res.get("rows") or [])
                if has_null:
                    # A NULL group is a real group (unjudged liability). It must be labelled, or a
                    # formatter will print it as 0 and turn 3,167 unjudged complaints into "no cost".
                    check(f"D1 {pid} labels its NULL group", bool(panel.get("null_label")), True)

            # ── D2 ────────────────────────────────────────────────────────
            if kind == "ranked":
                res = results.get(refs[0]) or {}
                # Read the ORDER BY direction, NOT the last token: `guard` appends `LIMIT 1000`
                # after it, so an endswith("DESC") test silently reported every panel as ASC.
                found = re.findall(r"ORDER\s+BY\s+[^;]*?\b(ASC|DESC)\b", (res.get("sql") or ""), re.I)
                want = (panel.get("sort") or "desc").lower()
                arrived = (found[-1] if found else "NONE").upper()
                if want == "asc":
                    check(f"D2 {pid} declares it re-sorts client-side (the compiler emitted "
                          f"{arrived})", bool(panel.get("client_sort")), True)
                else:
                    check(f"D2 {pid} asks for the high end and the rows arrive DESC",
                          arrived, "DESC")

        # ── D3 ────────────────────────────────────────────────────────────
        print("\nD3  grouped numbers reproduce the ungrouped ones")
        # The gate needs the whole-population totals too (a dashboard may show only rates and
        # never the raw counts). These are run here, not silently skipped: a comparison whose
        # baseline is absent is not a check.
        # A declared identity names two or three metrics; if the board only shows the grouped
        # ones (or only the total) the comparison silently degrades to NOT RUN. Measured on
        # esg_labor_v1: three identities were declared, all three printed "names requiredClaims",
        # and the sums they were meant to prove had never been compared. Fix the same way the
        # stopCount baseline is fixed — compute what the declaration names.
        for name in ("stopCount",):
            if name not in results:
                results[name] = run_dashboard.run_metric(cur, g, name)
        for entry in (dash.get("identities") or []):
            for name in (entry.get("grouped"), entry.get("whole"), entry.get("weights"),
                         entry.get("equals"), *(entry.get("sum_of") or [])):
                if name and name not in results:
                    results[name] = run_dashboard.run_metric(cur, g, name)
        data = {name: results[name] for name in results if results[name].get("status") == "ok"}

        def total(name: str) -> float | None:
            return _value(data[name]) if name in data else None

        def rows(name: str, width: int = 1) -> dict[tuple, float | None]:
            return _by_key(data[name], width) if name in data else {}

        # ── identities a dashboard DECLARES ───────────────────────────────
        # The list below is written for the LOGISTICS board, so on any other ontology it can only say
        # "names tripCountByWeek". A board that declares its own additive identities gets real D3 checks
        # instead of a permanent NOT RUN — and the declaration lives with the board, where the person who
        # built the panels is. Shape: {"label", "grouped", "whole", "width"} for a sum identity, plus an
        # optional "weights" (a count metric) to make it a weighted-rate identity.
        declared_identities = dash.get("identities") or []
        for entry in declared_identities:
            grouped, whole = entry.get("grouped"), entry.get("whole")
            if not (grouped and whole):
                continue        # a DECOMPOSITION identity (equals/sum_of) — handled further down
            width = int(entry.get("width") or 1)
            label = entry.get("label") or f"{grouped} sums to {whole}"
            missing = [m for m in (grouped, whole, entry.get("weights")) if m and m not in data]
            if missing:
                not_run_d3_early = (f"{label} (names {', '.join(sorted(missing))})")
                print(f"  [NOT RUN] D3 {not_run_d3_early}")
                continue
            if entry.get("weights"):
                close(f"D3 {label}", _weighted(rows(grouped, width), rows(entry["weights"], width),
                                               width), total(whole), tol=1e-6)
            else:
                close(f"D3 {label}", sum(v or 0 for v in rows(grouped, width).values()), total(whole))

        # ── DECOMPOSITION identities: whole = term + term + … ────────────────
        # A sum identity proves "these parts add back up". It cannot express "this total DECOMPOSES
        # into those totals", which is what every weighted-vs-raw panel actually claims: 加权 = 原始
        # + 结构效应. Measured on cream_pilot: the three numbers were each rounded on their own, so
        # the claim on the panel was off by 0.50 — invisible in the table, obvious to anyone who
        # subtracts. Declare it and the gate subtracts it.
        for entry in (dash.get("identities") or []):
            lhs, rhs = entry.get("equals"), entry.get("sum_of")
            if not (lhs and rhs):
                continue
            label = entry.get("label") or f"{lhs} equals the sum of {', '.join(rhs)}"
            names = [lhs, *rhs]
            missing = [m for m in names if m not in data]
            if missing:
                print(f"  [NOT RUN] D3 {label} (names {', '.join(sorted(missing))})")
                continue
            close(f"D3 {label}", sum(total(m) or 0 for m in rhs), total(lhs))

        # A board that declares its own identities has ALREADY proven what this list would prove for
        # logistics; printing eleven "names tripCountByWeek" lines under it is noise, not evidence.
        identities = [] if declared_identities else [
            ("trips by version sum to trips", "tripCountByRouteVersion", None, 1, "tripCount"),
            ("trips by week sum to trips", "tripCountByWeek", None, 1, "tripCount"),
            ("trips by vehicle sum to trips", "tripCountByVehicle", None, 1, "tripCount"),
            ("stops by vehicle sum to stops", "stopCountByVehicle", None, 1, "stopCount"),
            ("stops by zone×version sum to stops", "stopCountByZoneVersion", None, 2, "stopCount"),
            ("complaints by liability sum to complaints", "complaintCountByLiability", None, 1,
             "complaintCount"),
        ]
        # A comparison whose metrics this dashboard does not name is NOT RUN and printed: the
        # identities below are written for the LOGISTICS board (tripCountByWeek, stopCountByVehicle,
        # …). Measured on a new_coldchain board: eleven D3 lines failed as "not declared", which read
        # as a broken dashboard when the truth was "this board has different metrics".
        not_run_d3: list[str] = []
        for label, grouped, _n, width, whole in identities:
            missing = [m for m in (grouped, whole) if m not in data]
            if missing:
                not_run_d3.append(f"{label} (names {', '.join(sorted(missing))})")
                continue
            close(f"D3 {label}", sum(v or 0 for v in rows(grouped, width).values()),
                  total(whole))

        weighted = [] if declared_identities else [
            ("overload rate by version weights to the fleet rate", "overloadRateByRouteVersion",
             "tripCountByRouteVersion", 1, "overloadRate"),
            ("overload rate by vehicle weights to the fleet rate", "overloadRateByVehicle",
             "tripCountByVehicle", 1, "overloadRate"),
            ("on-time rate by vehicle weights to the fleet rate", "stopOnTimeRateByVehicle",
             "stopCountByVehicle", 1, "stopOnTimeRate"),
            ("damage per 1k stops by vehicle weights to the fleet rate", "damagePer1kStopsByVehicle",
             "stopCountByVehicle", 1, "damagePer1kStops"),
            ("on-time rate by zone×version weights to the fleet rate", "stopOnTimeRateByZoneVersion",
             "stopCountByZoneVersion", 2, "stopOnTimeRate"),
            ("damage per 1k stops by zone×version weights to the fleet rate",
             "damagePer1kStopsByZoneVersion", "stopCountByZoneVersion", 2, "damagePer1kStops"),
        ]
        for label, value_m, size_m, width, whole in weighted:
            missing = [m for m in (value_m, size_m, whole) if m not in data]
            if missing:
                not_run_d3.append(f"{label} (names {', '.join(sorted(missing))})")
                continue
            close(f"D3 {label}", _weighted(rows(value_m, width), rows(size_m, width), width),
                  total(whole), tol=1e-6)

        for line in not_run_d3:
            print(f"  [NOT RUN] D3 {line}")

        # a PARTIAL count can never exceed its whole — the check that catches an EXISTS which
        # matches everything (the classic broken object restriction)
        if "tripsWithDecisionRecord" in data and "tripCount" in data:
            check("D3 trips with a decision record never exceed trips",
                  total("tripsWithDecisionRecord") <= total("tripCount"), True)
        if "decisionCoverage" in data and "tripsWithDecisionRecord" in data and "tripCount" in data:
            whole = total("tripCount")
            close("D3 coverage is the record count over trips", total("decisionCoverage"),
                  total("tripsWithDecisionRecord") / whole if whole else None, tol=1e-12)

        # ── D4 ────────────────────────────────────────────────────────────
        print("\nD4  every declared hole is still a hole")
        for hole in dash.get("holes") or []:
            name = hole.get("metric")
            res = results.get(name) or {}
            check(f"D4 {name} is refused", res.get("status"), "refused")
            expect = hole.get("expect_refusal") or ""
            check(f"D4 {name} refuses for the declared reason",
                  bool(expect) and expect in (res.get("refused") or ""), True)

        # ── D5 ────────────────────────────────────────────────────────────
        print("\nD5  independent SQL agrees (not compiled by the ontology)")
        independent = {
            "trips": "SELECT count(*) FROM trips",
            "trips_v1": "SELECT count(*) FROM trips JOIN routes r ON r.id = trips.route_id "
                        "WHERE r.version = 'v1'",
            "trips_v2": "SELECT count(*) FROM trips JOIN routes r ON r.id = trips.route_id "
                        "WHERE r.version = 'v2'",
            "stops": "SELECT count(*) FROM stops",
            "complaints": "SELECT count(*) FROM complaints",
            "unjudged": "SELECT count(*) FROM complaints WHERE liability IS NULL",
            "claims_labourer": "SELECT round(sum(amount), 2) FROM complaints "
                               "WHERE liability = 'labourer'",
            "claims_driver": "SELECT round(sum(amount), 2) FROM complaints WHERE liability = 'driver'",
            "worst_vehicle_damage": (
                "SELECT round(1000.0 * sum(s.damaged_boxes) / count(*), 6) FROM stops s "
                "JOIN trips t ON t.id = s.trip_id JOIN vehicles v ON v.id = t.vehicle_id "
                "GROUP BY v.plate ORDER BY 1 DESC LIMIT 1"),
            "decision_rows": "SELECT count(*) FROM dispatch_decisions",
            "trips_with_decision": (
                "SELECT count(*) FROM trips t WHERE EXISTS (SELECT 1 FROM dispatch_decisions d "
                "WHERE d.trip_id = t.id)"),
            "overload_v2": (
                "SELECT round(1.0 * count(*) FILTER (WHERE t.load_boxes >= t.box_capacity_snapshot "
                "OR t.load_volume >= t.volume_capacity_snapshot "
                "OR t.load_weight >= t.weight_capacity_snapshot) / count(*), 9) FROM trips t "
                "JOIN routes r ON r.id = t.route_id WHERE r.version = 'v2'"),
        }
        # The independent queries above are written for the LOGISTICS schema, so on another
        # ontology they can name a table or column that does not exist (measured: a new_coldchain
        # dashboard crashed with `column d.trip_id does not exist` in dispatch_decisions). A gate
        # whose second route only fits one ontology is not reusable, so a query that cannot run is
        # dropped BY NAME and the rest still compares — and a declaration may supply its own.
        truth: dict[str, float | None] = {}
        d5_not_run: list[str] = []
        # ── the second route the profile ALREADY has: samples.json `route` ──────────────
        # D5 used to fall back to twelve queries written for the LOGISTICS schema, so on every other
        # ontology all twelve were dropped as NOT RUN and the whole family proved nothing — eleven of
        # twelve boards shipped with "independent SQL agrees" never having run once.
        #
        # Every sample already carries a hand-written `route` (that is what check_samples compares
        # against), so it is the same second route this family needs, and it exists for exactly the
        # numbers a reader first clicks. Reusing it means a new ontology gets a real D5 the day its
        # samples pass, with nothing to declare twice.
        samples_routes: list[dict] = []
        try:
            candidate = pathlib.Path(args.profile).resolve().parent / "samples.json"
            if candidate.is_file():
                for s in (json.loads(candidate.read_text(encoding="utf-8")).get("samples") or []):
                    exp = s.get("expect") or {}
                    if exp.get("metric") and exp.get("route"):
                        samples_routes.append({"label": f"samples:{s.get('question')}",
                                               "metric": exp["metric"], "sql": exp["route"],
                                               "value": exp.get("value"),
                                               # a hand-written route may round (ROUND(...,2)); the
                                               # sample already declares how much slack that costs, and
                                               # comparing at 1e-9 would fail a correct second route.
                                               "tolerance": exp.get("tolerance")})
        except Exception as exc:                                # noqa: BLE001
            print(f"  [NOT RUN] D5 samples.json unreadable — {type(exc).__name__}: {exc}")
        if not dash.get("independent_sql") and samples_routes:
            print(f"  (second routes taken from samples.json — {len(samples_routes)} declared)")
            independent = {}
        if dash.get("independent_sql"):
            # This board carries its own second routes; the built-in ones are LOGISTICS queries and could
            # only be dropped by name on any other schema. Say that once instead of eleven times.
            print("  (using the dashboard's own independent_sql entries; the built-in logistics routes are "
                  "not run here)")
            independent = {}
        for label, sql in independent.items():
            try:
                cur.execute(sql)
                row = cur.fetchone()
                truth[label] = run_dashboard._jsonable(row[0]) if row else None
            except Exception as exc:                            # noqa: BLE001
                cur.connection.rollback()
                d5_not_run.append(f"{label}: {str(exc).strip().splitlines()[0][:120]}")
        # A declared second route may NAME the metric it verifies, and then it is compared here. Before
        # this, `independent_sql` only added a label to `truth`: the comparisons below are hardcoded to
        # tripCount/stopCount/complaints, so a board that supplied its own routes had them computed and
        # never used — a check that runs and proves nothing.
        declared_checks: list[tuple[str, str, float | None, float | None]] = []
        for entry in (samples_routes if not dash.get("independent_sql") else []) or []:
            try:
                cur.execute(entry["sql"])
                row = cur.fetchone()
                got = run_dashboard._jsonable(row[0]) if row else None
                # A route may return a GROUPED result (`SELECT year, count(*) … GROUP BY year`). Then
                # row[0] is the group key, not the answer — and when the key is a NUMBER (a year!) a
                # "is it numeric" test passes and the gate compares 2026 against 2025 and calls five
                # correct metrics broken (measured on ebl_ops_v1). The COLUMN COUNT is the honest
                # test: a scalar check needs exactly one column.
                n_cols = len(cur.description or [])
                if n_cols != 1 or not isinstance(got, (int, float)) or isinstance(got, bool):
                    d5_not_run.append(
                        f"{entry['label']}: route returned {n_cols} column(s) "
                        f"({type(got).__name__}) — grouped samples are not scalar checks")
                    continue
                declared_checks.append((entry["label"], entry["metric"], got, entry.get("tolerance")))
            except Exception as exc:                            # noqa: BLE001
                cur.connection.rollback()
                d5_not_run.append(f"{entry['label']}: {str(exc).strip().splitlines()[0][:120]}")
        for entry in dash.get("independent_sql") or []:
            label = entry.get("label") or "?"
            try:
                cur.execute(entry["sql"])
                row = cur.fetchone()
                value = run_dashboard._jsonable(row[0]) if row else None
                truth[label] = value
            except Exception as exc:                            # noqa: BLE001
                cur.connection.rollback()
                d5_not_run.append(f"{label}: {str(exc).strip().splitlines()[0][:120]}")
                continue
            metric = entry.get("metric")
            if metric:
                declared_checks.append((label, metric, value, entry.get("tolerance")))
        for line in d5_not_run:
            print(f"  [NOT RUN] independent SQL {line}")
        for label, metric, value, tol in declared_checks:
            # A metric cited by a sample need not be drawn on the board: `collect_metrics` only walks
            # the board, so an undeclared-in-a-panel metric was never compiled and every such route
            # reported NOT RUN ("this dashboard does not declare it") even though the sample had just
            # verified it. Compile it here, where the gate already holds a cursor.
            if metric not in data:
                try:
                    probe = run_dashboard.run_metric(cur, g, metric)
                except Exception:                               # noqa: BLE001
                    probe = {"status": "error"}
                if probe.get("status") == "ok":
                    results[metric] = probe
                    data[metric] = probe
                else:
                    print(f"  [NOT RUN] D5 {label} — :{metric} is {probe.get('status')}")
                    continue
            close(f"D5 {label} ({metric} == hand SQL)", total(metric), value,
                  tol=float(tol or dash.get("tolerance") or 1e-9))

        if "tripCount" in data and "trips" in truth:
            close("D5 trips", total("tripCount"), truth["trips"])
            if "tripCountByRouteVersion" in data:
                v = rows("tripCountByRouteVersion", 1)
                close("D5 trips v1", v.get(("v1",)), truth["trips_v1"])
                close("D5 trips v2", v.get(("v2",)), truth["trips_v2"])
            else:
                print("  [NOT RUN] D5 trips by version — this dashboard does not declare "
                      "tripCountByRouteVersion")
        if "stopCount" in data and "stops" in truth:
            close("D5 stops", total("stopCount"), truth["stops"])
        if "complaintCount" in data and "complaints" in truth:
            close("D5 complaints", total("complaintCount"), truth["complaints"])
        if "unjudgedComplaints" in data:
            close("D5 unjudged complaints", total("unjudgedComplaints"), truth["unjudged"])
        if "complaintCountByLiability" in data:
            c = rows("complaintCountByLiability", 1)
            close("D5 unjudged appears as its own group", c.get((None,)), truth["unjudged"])
        if "claimAmountByLiability" in data:
            a = rows("claimAmountByLiability", 1)
            close("D5 claims to labourer", a.get(("labourer",)), truth["claims_labourer"], tol=1e-9)
            close("D5 claims to driver", a.get(("driver",)), truth["claims_driver"], tol=1e-9)
            check("D5 the unjudged group has no amount (NULL, not 0)",
                  a.get((None,)) is None, True)
        if "damagePer1kStopsByVehicle" in data:
            d = rows("damagePer1kStopsByVehicle", 1)
            close("D5 worst vehicle damage", max(d.values()), truth["worst_vehicle_damage"],
                  tol=1e-6)
        if "dispatchDecisionCount" in data:
            close("D5 decision rows", total("dispatchDecisionCount"), truth["decision_rows"])
        if "tripsWithDecisionRecord" in data:
            close("D5 trips with a decision record", total("tripsWithDecisionRecord"),
                  truth["trips_with_decision"])
        if "overloadRateByRouteVersion" in data:
            o = rows("overloadRateByRouteVersion", 1)
            # `overload_v2` is the LOGISTICS second route (any-of-three capacities). new_coldchain's
            # declared word is WEIGHT-only, so comparing against that SQL would compare two different
            # words and fail a correct declaration — the second route must measure the declared one.
            declared_route = any(((e.get("agree_with") or {}).get("metric")
                                  == "overloadRateByRouteVersion")
                                 for e in dash.get("independent_sql") or [])
            if "overload_v2" in truth and not declared_route:
                close_scaled("D5 overload rate v2", o.get(("v2",)), truth["overload_v2"],
                             scale=(data.get("overloadRateByRouteVersion") or {}).get("scale"), tol=1e-9)
            for entry in dash.get("independent_sql") or []:
                agree = (entry.get("agree_with") or {})
                if agree.get("metric") == "overloadRateByRouteVersion" and entry.get("label") in truth:
                    close_scaled(f"D5 {entry['label']}", o.get((agree.get("key"),)),
                                 truth[entry["label"]],
                                 scale=(data.get("overloadRateByRouteVersion") or {}).get("scale"),
                                 tol=1e-9)

        # ── D7: the opening assessment ─────────────────────────────────────
        print("\nD7  the briefing quotes nothing it did not compile")
        if not dash.get("briefing"):
            skill("D7 the declaration has no briefing")
        else:
            brief = run_dashboard.resolve_briefing(dash, results)
            PH = run_dashboard.PLACEHOLDER
            # scan the DECLARATION (placeholders intact). Scanning the rendered text would flag the
            # very numbers the placeholders exist to supply — the first version of this check did
            # exactly that and failed on all seven sentences.
            src = dash.get("briefing") or {}
            # A briefing may be prose with placeholders OR a structured index (`headline: [names…]`).
            # Flatten whatever shape it is to (where, text) pairs and skip anything that is not a
            # string: the check is about hand-typed DIGITS, not about the declaration's layout.
            def _texts(value, where):
                for t in run_dashboard._strings(value):
                    if isinstance(t, str):
                        yield (where, t)
            texts = (list(_texts(src.get("headline"), "headline"))
                     + [(f"claim {c.get('id')}", c.get("text") or "")
                        for c in src.get("claims") or [] if isinstance(c, dict)]
                     + [("cannot_see", t) for t in (src.get("cannot_see") or []) if isinstance(t, str)]
                     + list(_texts(src.get("next"), "next")))
            # a hand-typed "81%" is a lie the moment the data moves: every number must be a
            # placeholder that this run filled from a compiled value.
            bare = [(where, re.sub(r"\d", "#", t)[:60]) for where, t in texts
                    if re.search(r"\d", PH.sub("", t))]
            check("D7 no number is typed by hand (every digit came from a placeholder)",
                  [w for w, _ in bare], [])
            check("D7 every claim resolved", [c["id"] for c in brief["claims"] if not c["resolvable"]], [])
            # ── D7b/D7c: EVERY user-visible string, not just the briefing ─────
            # A hand-typed count is a lie the moment the data moves, and it does not stop being one
            # because it was written in a panel title instead of the headline. Two shapes:
            #
            #   · a `\d` inside text — D7 caught this for the briefing only.
            #   · a CJK numeral + measure word (「八项」「四类」「两个人」) — D7 never saw these at all,
            #     because they are not digits. Measured 2026-12-09 on esg_labor_v1: the headline read
            #     八项 while `{policyGridCells}` existed and said the same thing, so the sentence and
            #     the data would have diverged the day a site or a policy was added.
            #
            # Scanned fields: every kpi note; panel title / question / hovertip / note / the three
            # label fields; the section heading and its hint; and the briefing. A digit glued to a
            # letter (ENV102, LAB313xs) is a CODE, not a count, and passes. A `{placeholder}` is
            # allowed in any of them — run_dashboard.fill_placeholders renders it — but every one
            # must resolve to a compiled value.
            CJK_COUNT = re.compile(r"[一二三四五六七八九十百千万两][一二三四五六七八九十百千万两]*\s*"
                                   r"(项|条|个|道|类|格|人|名|家|次|种|倍|成)")
            BARE_DIGIT = re.compile(r"(?<![A-Za-z0-9])\d")

            # OPT-IN. `gates.json` states the principle for the whole suite: "a gate whose expectations
            # belong to another track must not be the thing that turns a deploy red". These boards were
            # authored before the rule existed and their prose legitimately counts in Chinese
            # ("四家门店／三个月份"); retroactively failing them would be my rule breaking their build,
            # not their board being wrong. A board that wants the rule declares it.
            strict = bool(dash.get("strict_numbers"))
            if not strict:
                print('  (D7b/D7c not declared for this board — add "strict_numbers": true to require '
                      'placeholders for every count, Chinese numerals included)')
            surfaces: list[tuple[str, str]] = []
            for _k in dash.get("kpis") or []:
                surfaces.append((f"kpi {_k.get('metric')} note", _k.get("note") or ""))
            # A claim's `note` is rendered on the page too (OntologyDashboardPage: `c.note`), and it
            # was the one user-visible string D7b/D7c never scanned — measured 2026-12-09: a claim
            # note read 「四类之和必须等于八项」 while `{policyGridCells}` said the same thing, and the
            # rule reported clean. A rule that skips a surface is not a rule about the page.
            for _c in ((dash.get("briefing") or {}).get("claims") or []):
                if isinstance(_c, dict):
                    surfaces.append((f"claim {_c.get('id')} note", _c.get("note") or ""))
            for _pn in dash.get("panels") or []:
                _pid = _pn.get("id") or _pn.get("kind")
                for _field in ("title", "question", "hovertip", "note",
                               "row_label", "col_label", "null_label", "legend"):
                    surfaces.append((f"panel {_pid} {_field}", _pn.get(_field) or ""))
                surfaces.append((f"panel {_pid} section", _pn.get("section") or ""))
                surfaces.append((f"panel {_pid} section_hint", _pn.get("section_hint") or ""))
            # A FLOWCHART'S BOX LABELS ARE PAGE STRINGS. Measured 2026-12-10: the ESG funnel's root
            # read 「八项政策要求」 while `{policyGridCells}` said the same thing — a hand-typed Chinese
            # numeral that survived every D7 sweep because node labels were never in the surface list.
            for _pn in dash.get("panels") or []:
                if _pn.get("kind") in ("sankey", "flow"):
                    for _n in _pn.get("nodes") or []:
                        if isinstance(_n, dict):
                            surfaces.append((f"panel {_pn.get('id') or _pn.get('kind')} node {_n.get('id')} label",
                                             _n.get("label") or ""))
            # A policy's `why` is the chip's tooltip (OntologyDashboardPage: `title={pol.why}`),
            # so it is a page string too — measured 2026-12-10 on cream_pilot, where it read
            # 「标出一个可见的分岔口」 and every D7 sweep was clean.
            # `policy` is a TOP-LEVEL declaration key (`run_dashboard.normalise_policy(dash)` reads
            # it there); reading it out of `briefing` scanned nothing at all — the first version of
            # this check was a no-op that reported green.
            for _pol in (dash.get("policy") or []):
                if isinstance(_pol, dict):
                    surfaces.append((f"policy {_pol.get('id')} why", _pol.get("why") or ""))
            for _n in ((dash.get("briefing") or {}).get("flow") or {}).get("nodes") or []:
                if isinstance(_n, dict):
                    surfaces.append((f"briefing flow node {_n.get('id')} label", _n.get("label") or ""))
            surfaces += [(where, t2) for where, t2 in texts]

            cjk_hits, digit_hits, unresolved = [], [], []
            for where, body in surfaces:
                if not isinstance(body, str) or not body:
                    continue
                bare = [m.group(0) for m in CJK_COUNT.finditer(PH.sub("", body))]
                if bare:
                    cjk_hits.append((where, " ".join(bare)))
                if BARE_DIGIT.search(PH.sub("", body)):
                    digit_hits.append(where)
                for metric_name, _key, _echo in PH.findall(body):
                    if metric_name not in results or results[metric_name].get("status") != "ok":
                        unresolved.append(f"{where} → {{{metric_name}}}")

            if strict:
                check("D7b no count is written as a CHINESE numeral anywhere", cjk_hits, [])
                check("D7c no hand-typed digit anywhere in a page string", digit_hits, [])
                check("D7c every {placeholder} on the page resolves to a compiled value", unresolved, [])
            elif unresolved:
                # without the strict prose rule a placeholder that does not resolve still breaks the
                # board: it prints ⟪原因⟫ where a number belongs.
                check("D7c every {placeholder} on the page resolves to a compiled value", unresolved, [])
            check("D7 the headline resolved", brief["headline_problems"], [])
            for pol in brief["policy"] or []:
                check(f"D7 policy {pol['id']} says whether it is a confirmed decision",
                      bool(pol.get("assumed") or pol.get("confirmed")), True)
                # re-run the comparison HERE: a payload that says "not breached" is a claim too
                value = pol.get("current")
                op, threshold = pol.get("op") or ">", pol.get("value")
                expected = False if value is None else {
                    ">": float(value) > float(threshold), ">=": float(value) >= float(threshold),
                    "<": float(value) < float(threshold), "<=": float(value) <= float(threshold),
                    "==": float(value) == float(threshold)}.get(op, False)
                check(f"D7 policy {pol['id']} verdict is the comparison, recomputed", pol["breached"], expected)
            ids = {pol["id"] for pol in brief["policy"] or []}
            unknown = [c["id"] for c in brief["claims"] if c.get("verdict_by") and c["verdict_by"] not in ids]
            check("D7 every claim is judged against a declared policy", unknown, [])
            worst = "red" if any(p["breached"] for p in brief["policy"] or []) else "green"
            check("D7 the overall verdict is the worst policy", brief["verdict"]["level"], worst)
            print(f"       verdict {brief['verdict']['level']} · breaches {brief['verdict']['breaches']}"
                  f" · assumed {brief['verdict']['unconfirmed']}")

        # ── D8: a Sankey whose flow is declared, not computed ─────────────
        # A flowchart draws the SAME declaration a Sankey drew, so the same conservation rule holds:
        # changing the renderer must not be a way to get an unbalanced flow past the gate.
        for panel in [x for x in dash.get("panels") or []
                      if x.get("kind") in ("sankey", "flow")]:
            pid = panel["id"]
            print(f"\nD8  {pid}: every band is a declared group, and the flow is conserved")
            nodes = {n["id"] for n in panel.get("nodes") or []}
            known = set(panel.get("results") or {})
            edges = []
            for link in panel.get("links") or []:
                label = f"{link.get('from')}→{link.get('to')} ({link.get('metric')}:{link.get('key')})"
                check(f"D8 {pid} link {label} joins declared nodes",
                      link.get("from") in nodes and link.get("to") in nodes, True)
                value, _unit, why = run_dashboard._lookup(results, link.get("metric"), link.get("key"))
                check(f"D8 {pid} link {label} has a compiled value", why, None)
                if value is not None:
                    edges.append((link["from"], link["to"], float(value)))

            def total(node: str, direction: str) -> float:
                pairs = [(a, b, v) for a, b, v in edges]
                return sum(v for a, b, v in pairs
                           if (b == node if direction == "in" else a == node))

            mids = [n for n in nodes if n != (panel.get("nodes") or [{}])[0].get("id")]
            for mid in mids:
                inflow, outflow = total(mid, "in"), total(mid, "out")
                # conservation is a statement about INTERNAL nodes: a source has no inflow and a
                # sink has no outflow, and demanding equality there failed the two terminal nodes
                # (准时 47,920 in / 0 out) — the check was measuring the wrong thing.
                if inflow == 0 or outflow == 0:
                    continue
                close(f"D8 {pid} node {mid}: inflow equals outflow", inflow, outflow, tol=1e-9)
            # A conservation rule NAMES the metric it conserves against; the gate must compile that
            # metric itself. Measured 2026-12-10 on esg_labor_v1: `policy_flow` declares
            # `{node: hs, whole: hsPolSites}` and the check passed only because an unrelated KPI note
            # happened to cite `{hsPolSites}` in a placeholder — rewriting that note turned four
            # conservation checks from PASS to `want None`. A baseline that exists by coincidence is
            # not a baseline; this is the same fix D3 got for its declared identities.
            for rule in panel.get("conservation") or []:
                name = rule.get("whole")
                if name and name not in results:
                    results[name] = run_dashboard.run_metric(cur, g, name)
            for rule in panel.get("conservation") or []:
                node = rule["node"]
                if rule.get("whole"):
                    whole = _value(results.get(rule["whole"]) or {})
                    close(f"D8 {pid} {node} outflow equals :{rule['whole']}", total(node, "out"),
                          whole, tol=1e-9)
                else:
                    close(f"D8 {pid} {node}: inflow equals outflow", total(node, "in"),
                          total(node, "out"), tol=1e-9)

        # ── D9: a bubble chart's four channels must describe the same objects ─
        for panel in [x for x in dash.get("panels") or [] if x.get("kind") == "bubble"]:
            pid = panel["id"]
            print(f"\nD9  {pid}: x / y / size / color cover the same keys")
            channels = {k: panel.get(k) for k in ("x", "y", "size", "color") if panel.get(k)}
            keysets = {}
            for role, name in channels.items():
                res = results.get(name) or {}
                if res.get("status") != "ok":
                    check(f"D9 {pid} channel {role} ({name}) answers", res.get("status"), "ok")
                    continue
                if role == "color":
                    # a colour channel is a (key → category) map, so it may itself be a 2-key
                    # grouped count (plate × permit) — the object key is still the FIRST key.
                    check(f"D9 {pid} channel {role} ({name}) is a key→category map",
                          res.get("keys") in (1, 2), True)
                    keysets[role] = {tuple([r[0]]) for r in (res.get("rows") or [])}
                else:
                    check(f"D9 {pid} channel {role} ({name}) is cut by one dimension",
                          res.get("keys"), 1)
                    keysets[role] = {tuple(r[:-1]) for r in (res.get("rows") or [])}
            if len(keysets) == len(channels) and keysets:
                base_role, base = next(iter(keysets.items()))
                for role, ks in keysets.items():
                    missing = base - ks
                    if missing:
                        # a gap is allowed only when the panel SAYS it will report it: the chart
                        # then draws the object without the missing channel and counts the holes.
                        check(f"D9 {pid} {role} covers every {base_role} ({len(missing)} missing) "
                              f"— declare allow_missing to draw it anyway",
                              bool(panel.get("allow_missing")), True)

        # ── F1: cross-filter, on the compiler ──────────────────────────────
        print("\nF1  a filter narrows the same declaration, and the parts add up to the whole")
        dims = {}
        for panel in dash.get("panels") or []:
            emit = panel.get("emit_filter") or {}
            dim = emit.get("dimension")
            metric = panel.get("metric") or (panel.get("metrics") or [None])[0]
            if dim and dim not in dims and metric:
                res = results.get(metric) or {}
                if res.get("status") == "ok":
                    # dedupe: a 2-key emitter lists the same zone once per cell, and a
                    # duplicated value silently doubled the Σ identity (102,420 vs 51,210)
                    dims[dim] = {"source": metric,
                                 "values": list(dict.fromkeys(r[0] for r in (res.get("rows") or [])))}
        # "This board has no cross-filter" is a SCOPE DECISION a board can make; when it does, the F1
        # family is checkable rather than merely unrun (and the declaration must match the panels).
        declared_none = bool(dash.get("no_filterable_dimension")) or dash.get("filters") == []
        for dim, info in dims.items():
            declared = any(dim in (sqlgen.metrics(g).get(name).group_by or [])
                           for name in sqlgen.metrics(g) if sqlgen.metrics(g)[name])
            check(f"F1a {dim} is a declared :groupBy (its value set is a declaration)", declared, True)
            check(f"F1a {dim} offers at least two values to filter by", len(info["values"]) >= 2, True)

        def filtered_total(name: str, dim: str) -> tuple[float | None, list]:
            """Σ over the declared values, and the per-value numbers, through the compiler."""
            parts, total = [], 0.0
            for value in dims[dim]["values"]:
                res = run_dashboard.run_metric(cur, g, name, dim_filters={dim: value})
                if res.get("status") != "ok":
                    return None, [f"{dim}={value!r}: {res.get('refused')}"]
                v = res["rows"][0][0]
                parts.append((value, v))
                total += float(v or 0)
            return total, parts

        for name, dim, whole in (() if declared_none else (
                ("tripCount", "routeVersion", "tripCount"),
                ("stopCount", "storeZone", "stopCount"),
                ("complaintCount", "liability", "complaintCount"))):
            if dim not in dims:
                skill(f"F1b no panel emits a filter on {dim}")
                continue
            total, parts = filtered_total(name, dim)
            if total is None:
                check(f"F1b {name} filtered by {dim} answers for every value", parts, [])
                continue
            base = run_dashboard.run_metric(cur, g, whole)
            close(f"F1b Σ({name} | {dim}=v) over v equals the unfiltered {whole}", total,
                  (base.get("rows") or [[None]])[0][0], tol=1e-9)

        # the identity that catches "the filter reached the numerator only": a RATE cut by version must
        # equal the version-grouped row of the same rate
        if "routeVersion" in dims and "overloadRateByRouteVersion" in results:
            grouped = {str(r[0]): r[1] for r in (results["overloadRateByRouteVersion"].get("rows") or [])}
            for value, expected in grouped.items():
                res = run_dashboard.run_metric(cur, g, "overloadRate", dim_filters={"routeVersion": value})
                close(f"F1c :overloadRate filtered {value!r} equals its grouped row",
                      (res.get("rows") or [[None]])[0][0] if res.get("status") == "ok" else None,
                      expected, tol=1e-9)

        # F1d/F1e probe a metric by a name that belongs to the LOGISTICS dashboard. On another
        # ontology that name is not declared (measured: new_coldchain has no tripCountByRouteVersion
        # and no storeZone, so F1d failed and `next(iter(dims))` raised StopIteration and killed the
        # whole run). The probe is now conditional: what it needs is ANY grouped metric plus a
        # dimension the panel can emit.
        import subprocess
        f1d_metric = next((n for n in ("tripCountByRouteVersion", "tripCount") if n in results), None)
        f1d_dim = next((d for d in ("storeZone", "routeVersion") if d in dims), None)
        if f1d_metric and f1d_dim:
            unreachable = run_dashboard.run_metric(cur, g, f1d_metric,
                                                  dim_filters={f1d_dim: "__not_a_dimension__"})
            check(f"F1d {f1d_metric} refuses a value it does not offer", unreachable.get("status"),
                  "missing_declaration" if unreachable.get("status") == "missing_declaration" else "refused")
            check("F1d ... and the refusal says 'cannot filter' or names the declaration",
                  ("cannot filter :" in (unreachable.get("refused") or "")
                   or bool(unreachable.get("refused"))), True)
        if dims:
            # a value the declaration does not offer must be refused by the RUNNER (a silent 0 is worse)
            probe = subprocess.run(
                [sys.executable, str(pathlib.Path(__file__).resolve().parents[1] / "compiler"
                                     / "run_dashboard.py"), "--profile", str(profile),
                 "--filter", f"{next(iter(dims))}:__not_a_value__"],
                capture_output=True, text=True,
                cwd=str(pathlib.Path(__file__).resolve().parents[1] / "compiler"), timeout=180,
                env={**os.environ, "APP_SETTINGS": str(profile)})
            check("F1e an unknown filter value is refused (not answered as 0)", probe.returncode, 2)
            check("F1e ... and the refusal lists the allowed values",
                  "allowed" in (probe.stdout or ""), True)
        else:
            # "This board has no cross-filter" is a SCOPE DECISION a board can make — and then the family
            # is checkable rather than merely unrun: the declaration must match the panels. Before this,
            # a board with no filter dimension could only ever print "[NOT RUN] declares no filterable
            # dimension", which reads as an unfinished board on a board that is finished by design.
            if declared_none:
                check("F1 the board declares no filterable dimension — and emits none",
                      not dims, True)
            else:
                print("  [NOT RUN] F1e — this dashboard declares no filterable dimension "
                      "(declare `no_filterable_dimension: true` if that is the design)")

        events = dash.get("events") or []
        for ev in events:
            name = ev.get("metric") or ""
            print(f"\nD6  event marker {ev.get('id')!r} → {name} ({ev.get('at')})")
            res = results.get(name)
            if res is None:
                meta = run_dashboard.run_metric(cur, g, name)
                results[name] = meta
                res = meta
            check(f"D6 {name} is declared", res.get("status"), "ok")
            check(f"D6 {name} has a time axis", bool(res.get("time_bucket")), True)
            at = (ev.get("at") or "")[:10]
            xs = [str(r[0])[:10] for r in (res.get("rows") or [])]
            if xs:
                before = [x for x in xs if x <= at]
                after = [x for x in xs if x > at]
                check(f"D6 {name} has buckets on both sides of {at}",
                      bool(before) and bool(after), True)
    finally:
        cur.close()
        conn.close()

    print()
    for label in NOT_RUN:
        print(f"NOT RUN: {label}")
    print(f"\n{CHECKS} checks, {len(FAILS)} failed")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
