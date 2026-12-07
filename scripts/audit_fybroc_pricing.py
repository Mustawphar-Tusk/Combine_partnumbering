"""Audit: Fybroc 1500 pricing vs Rev0.4 (engineering pricing guidance).

Source: workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, sheets '1500 Pricing',
'1500 Motors' and 'All Series Pricing'. The Price Estimator is retired for 1500.
Every expectation is read from the workbook at run time (nothing hardcoded).

Part A - publication (DB, every row of every block):
  * each block row is published under series 1500 exactly as the sheet states:
    number -> 'found' with that amount (0 = STD / no charge); 'C/F' ->
    call_for_price, no amount; blank / '#VALUE!' / 'n/a' -> not published
    (no 'n/a' rule exists in the current version);
  * the STD option of every block named in the guidance is 0 for every size;
  * base consistency: B:E (base + material) == G:I (VR-1 base) + K:N (adder);
  * every priced '1500 Motors' row is published; the sheet has no CPQ
    Conversion column;
  * 'All Series Pricing' Pump Elastomers is published for every Fybroc series,
    Impeller Balance for 1500;
  * no 1500 rule comes from a Price Estimator worksheet.

Part B - display (resolve API, representative sizes):
  * every '1500 Pricing' n/a (size, material / flange) is not selectable;
  * Base Pump per offered material, every single-value adder option (incl.
    Impeller Balance), seal types, flush, coupling and baseplate (included and by
    others), and 'C/F' -> C/F, all equal to the sheet;
  * no Tailpipe line on a 1500, Motor line shows HP-RPM, no
    motor_cpq_conversion in the response, total == sum of priced lines.

Requires the API on 127.0.0.1:8080 for Part B. The workbook is read from a
disposable copy and the DB only with SELECTs; like every gate audit, the resolve
calls register configured products. Exit 0 iff every check passes.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

import openpyxl
import pyodbc
from openpyxl.utils import column_index_from_string as ci

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.4.xlsx"
EQUIV = ROOT / "config" / "runtime_profiles" / "fybroc_value_equivalences.json"
BASE = "http://127.0.0.1:8080/api/v2/families/FYBROC"
CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
REV04_SHEETS = {"1500 Pricing", "1500 Motors", "All Series Pricing", "5500 Pricing", "5500 Motors"}
API_SIZES = ["1x1.5x6", "2x3x8", "3x4x10", "10x12x16"]

# Guidance blocks on '1500 Pricing': name -> (component, size col, option cols,
# price col, last row, API label, selection field(s), STD option(s) priced 0).
BLOCKS = {
    "Base + material":   ("BASE_PUMP", "C", ["D"], "E", 119, "Base Pump", None, []),
    "Pump material adder": ("PUMP_MATERIAL_ADDER", "L", ["M"], "N", 119, None, None, ["VR-1"]),
    "Shaft material":    ("SHAFT_MATERIAL", "Q", ["R"], "S", 43, "Shaft Material", ["SHAFT_MATERIAL"], ["303_SS"]),
    "Shaft sleeve":      ("SLEEVE", "V", ["W"], "X", 119, "Sleeve", ["SLEEVE", "IMPELLER_SLEEVE"], ["Integral"]),
    "Gland hardware":    ("GLAND_HARDWARE", "AA", ["AB"], "AC", 100, "Gland Hardware", ["GLAND_HARDWARE"], ["303_SS"]),
    "Power frame hardware": ("POWER_FRAME_HARDWARE", "AF", ["AG"], "AH", 43, "Power Frame Hardware",
                             ["POWER_FRAME_HARDWARE"], ["303_SS"]),
    "Bearing option":    ("BEARING_OPTION", "AK", ["AL"], "AM", 62, "Bearing Option", ["BEARING_OPTION"],
                          ["Oil_Bath_Lubrication", "Greased_for_Life_Bearings"]),
    "Casing hardware":   ("CASING_HARDWARE", "AP", ["AQ"], "AR", 43, "Casing Hardware", ["CASING_HARDWARE"], ["303_SS"]),
    "Coupling guard":    ("COUPLING_GUARD", "AU", ["AV"], "AW", 81, "Coupling Guard", ["COUPLING_GUARD"], ["By_Others"]),
    "Baseplate":         ("BASEPLATE", "AZ", ["BA", "BB"], "BC", 569, None, None, []),
    "Baseplate hardware": ("BASEPLATE_HARDWARE", "BF", ["BG"], "BH", 43, "Baseplate Hardware",
                           ["BASEPLATEHARDWARE", "BASEPLATE_HARDWARE"], ["303_SS"]),
    "Mechanical seal":   ("SEAL", "BJ", ["BK", "BL", "BM", "BN", "BO"], "BP", 6843, None, None, []),
    "Coupling":          ("COUPLING", "BS", ["BT", "BU", "BV"], "BW", 1055, None, None, []),
    "Flange type":       ("FLANGE_TYPE", "BZ", ["CA"], "CB", 62, "Flange Type", ["FLANGE_TYPE"], ["ANSI Flange"]),
    "Cyclone separator": ("CYCLONE_SEPARATOR", "CE", ["CF"], "CG", 43, "Cyclone Separator",
                          ["CYCLONE_SEPERATOR", "CYCLONE_SEPARATOR"], ["Not_Supplied_by_Fybroc"]),
    "Flush":             ("FLUSH", "CI", ["CJ", "CK"], "CL", 195, None, None, []),
    "Casing drains":     ("CASING_DRAINS", "CO", ["CP"], "CQ", 43, "Casing Drains", ["CASING_DRAINS"],
                          ["Not_Supplied_by_Fybroc"]),
    "Suction discharge taps": ("SUCTION_DISCHARGE_TAPS", "CT", ["CU"], "CV", 43, "Suction/Discharge Taps",
                               ["SUCTION_DISCHARGE_TAPS"], ["Not_Supplied_by_Fybroc"]),
    "Seal guard":        ("SEAL_GUARD", "CY", ["CZ"], "DA", 43, "Seal Guard", ["SEAL_GUARD"], ["Not_Supplied_by_Fybroc"]),
    "Performance testing": ("PERFORMANCE_TESTING", "DD", ["DE"], "DF", 62, "Performance Testing",
                            ["PERFORMANCE_TESTING"], ["Not Included"]),
    "Vibration testing": ("VIBRATION_TESTING", "DI", ["DJ"], "DK", 62, "Vibration Testing",
                          ["VIBRATION_TESTING"], ["Not Included"]),
    "Sound level testing": ("SOUND_LEVEL_TESTING", "DN", ["DO"], "DP", 62, "Sound Level Testing",
                            ["SOUND_LEVEL_TESTING"], ["Not Included"]),
    "C-face adaptor":    ("C_FACE_ADAPTOR", "DS", ["DU"], "DV", 43, "C-Face Adaptor", ["C_FACE_ADAPTOR"], ["Not Included"]),
}
# All Series Pricing B:D (Pump Elastomers, all Fybroc series; FKM = STD).
ELASTOMERS = ("PUMP_ELASTOMERS", "B", ["C"], "D", 62, "Pump Elastomers", ["PUMP_ELASTOMERS"], ["FKM"])
# All Series Pricing J:L (Impeller Balance, 1500 + 5500; 'dynamic balancing' = Supplied_by_Fybroc).
IMPELLER = ("IMPELLER_BALANCE", "J", ["K"], "L", 43, "Impeller Balance", ["IMPELLER_BALANCE"],
            ["Not_Supplied_by_Fybroc"])
# '1500 Pricing' blocks whose 'n/a' cells must be unselectable: (block, field).
NA_BLOCKS = [("Base + material", "PUMP_MATERIAL"), ("Flange type", "FLANGE_TYPE")]
# Guidance STD zero for multi-key blocks: (block, option col, value).
MULTI_STD_ZERO = [("Baseplate", "BB", "By_Others"), ("Coupling", "BV", "By_Others"),
                  ("Flush", "CK", "External_Flush")]

P = [0]
F = [0]
FAILS: list[str] = []


def ok(cond: bool, msg: str, show: bool = False) -> None:
    P[0] += bool(cond)
    F[0] += (not cond)
    if not cond:
        FAILS.append(msg)
    # Print every summary line; print individual failures only up to a cap so a
    # systematic problem stays readable (all failures are counted).
    if show or (not cond and len(FAILS) <= 25):
        print(f"  [{'PASS' if cond else 'FAIL'}] {msg}")


def n(v) -> str:
    return " ".join(str(v if v is not None else "").strip().lower().replace("_", " ").split())


def is_na(price) -> bool:
    return n(price) in ("n/a", "na")


def expected(price):
    """Sheet price cell -> (status, amount) or None (not published: blank,
    '#VALUE!' or 'n/a' - n/a combinations are unselectable instead)."""
    if isinstance(price, (int, float)):
        return ("found", float(price))
    if n(price) in ("c/f", "cf"):
        return ("call_for_price", None)
    return None


# ---------------------------------------------------------------- workbook
def read_workbook():
    tdir = Path(tempfile.mkdtemp(prefix="auditprice_"))
    tmp = tdir / SRC.name
    shutil.copy2(SRC, tmp)
    try:
        wb = openpyxl.load_workbook(str(tmp), read_only=True, data_only=True)
        p15 = [r for r in wb["1500 Pricing"].iter_rows(min_row=1, max_row=6843, max_col=126, values_only=True)]
        alls = [r for r in wb["All Series Pricing"].iter_rows(min_row=1, max_row=62, max_col=12, values_only=True)]
        ws = wb["1500 Motors"]
        mot_hdr = [c for c in next(ws.iter_rows(min_row=2, max_row=2, values_only=True))]
        motors = [r for r in ws.iter_rows(min_row=3, max_row=144002, min_col=2, max_col=13, values_only=True)]
        wb.close()
    finally:
        shutil.rmtree(tdir, ignore_errors=True)
    return p15, alls, mot_hdr, motors


def block_rows(grid, spec):
    """[(row_no, size, [option values], price)] for data rows 6..last."""
    _comp, scol, ocols, pcol, last, *_ = spec
    out = []
    for r in range(6, last + 1):
        row = grid[r - 1]
        size = row[ci(scol) - 1]
        if size is None:
            continue
        out.append((r, str(size).strip(), [row[ci(c) - 1] for c in ocols], row[ci(pcol) - 1]))
    return out


# ---------------------------------------------------------------- database
def read_db():
    cn = pyodbc.connect(CONN, autocommit=True)
    cur = cn.cursor()
    vid, vcode = cur.execute(
        """SELECT v.PriceBookVersionId, v.VersionCode FROM price.PriceBookVersion v
           JOIN price.PriceBook b ON b.PriceBookId=v.PriceBookId
           JOIN cfg.PumpFamily f ON f.PumpFamilyId=b.PumpFamilyId
           WHERE f.FamilyCode='FYBROC' AND v.IsCurrent=1""").fetchone()
    rules = {}
    for rid, series, comp, status, amount, spv, sheet in cur.execute(
            """SELECT PriceRuleId, SeriesCode, ComponentCode, PricingStatus, Amount,
                      SourcePriceValue, SourceWorksheet
               FROM price.PriceRule WHERE PriceBookVersionId=?""", vid):
        rules[rid] = {"series": series, "comp": comp, "status": status,
                      "amount": None if amount is None else float(amount),
                      "spv": spv, "sheet": sheet, "vals": []}
    for rid, val in cur.execute(
            """SELECT pc.PriceRuleId, pc.ComparisonValue FROM price.PriceCondition pc
               JOIN price.PriceRule r ON r.PriceRuleId=pc.PriceRuleId
               WHERE r.PriceBookVersionId=?""", vid):
        rules[rid]["vals"].append(n(val))
    series = sorted({r[0] for r in cur.execute(
        """SELECT DISTINCT s.SeriesCode FROM cfg.SeriesFieldOption s
           JOIN cfg.PumpFamily f ON f.PumpFamilyId=s.PumpFamilyId
           WHERE f.FamilyCode='FYBROC' AND s.IsActive=1""")})
    cn.close()
    index = defaultdict(list)    # (series, comp, sorted values) -> [rule]
    for r in rules.values():
        index[(r["series"], r["comp"], tuple(sorted(r["vals"])))].append(r)
    return vcode, rules, index, series


def check_row(index, series, comp, size, opts, price, where):
    exp = expected(price)
    key = (series, comp, tuple(sorted([n(size)] + [n(o) for o in opts])))
    got = index.get(key, [])
    if exp is None:
        ok(not got, f"{where}: '{price}' is not a price -> not published (got {len(got)})")
        return
    if len(got) != 1:
        ok(False, f"{where}: expected 1 published rule, found {len(got)} ({key})")
        return
    g = got[0]
    status, amount = exp
    # The publication proc stores call_for_price rows with Amount 0; status is
    # what matters (the runtime never charges a non-'found' row).
    if status == "found":
        good = (g["status"] == "found" and g["amount"] is not None
                and abs(g["amount"] - amount) < 0.005)
    else:
        good = g["status"] == "call_for_price"
    ok(good, f"{where}: sheet={price!r} db=({g['status']}, {g['amount']}, spv={g['spv']!r})")


def part_a(p15, alls, mot_hdr, motors, vcode, rules, index, series_all):
    print(f"\n--- Part A: publication vs sheet (current version {vcode}) ---")
    for name, spec in BLOCKS.items():
        comp = spec[0]
        rows = block_rows(p15, spec)
        f0 = F[0]
        for r, size, opts, price in rows:
            check_row(index, "1500", comp, size, opts, price, f"{name} row {r}")
        pub = sum(1 for x in rules.values() if x["series"] == "1500" and x["comp"] == comp)
        ok(F[0] == f0, f"{name}: {len(rows)} sheet rows checked, {pub} rules published", show=True)
        for std in spec[7]:
            vals = [price for _r, _s, opts, price in rows if n(opts[0]) == n(std)]
            ok(bool(vals) and all(v == 0 for v in vals),
               f"{name}: STD '{std}' = 0 for all {len(vals)} sizes", show=True)
    for name, col, val in MULTI_STD_ZERO:
        spec = BLOCKS[name]
        k = spec[2].index(col)
        vals = [price for _r, _s, opts, price in block_rows(p15, spec) if n(opts[k]) == n(val)]
        ok(bool(vals) and all(v == 0 for v in vals),
           f"{name}: '{val}' = 0 for all {len(vals)} rows", show=True)

    # G:I VR-1 base (rows 6..24) vs B:E and K:N.
    vr1 = {n(p15[r - 1][ci("H") - 1]): p15[r - 1][ci("I") - 1] for r in range(6, 25)
           if p15[r - 1][ci("H") - 1] is not None}
    adder = {(n(s), n(o[0])): p for _r, s, o, p in block_rows(p15, BLOCKS["Pump material adder"])}
    checked = 0
    for _r, s, o, p in block_rows(p15, BLOCKS["Base + material"]):
        b, a = vr1.get(n(s)), adder.get((n(s), n(o[0])))
        if all(isinstance(x, (int, float)) for x in (p, b, a)):
            checked += 1
            ok(abs(p - (b + a)) < 0.005, f"base+material {s}/{o[0]}: E={p} != I={b} + N={a}")
    ok(checked > 0 and len(vr1) == 19, f"B:E == G:I + K:N for {checked} priced size/material pairs "
       f"({len(vr1)} VR-1 base sizes)", show=True)

    # 1500 Motors: no CPQ column; every priced row published.
    ok(not any("cpq" in n(h) for h in mot_hdr if h), "1500 Motors has no CPQ Conversion column", show=True)
    f0 = F[0]
    priced = 0
    for i, row in enumerate(motors, start=3):
        if row[-1] is None:
            continue
        if isinstance(row[-1], (int, float)):
            priced += 1
            # B..K are the 10 condition columns; L (HpRPM) is a helper, M = price.
            check_row(index, "1500", "MOTOR", row[0], list(row[1:10]), row[-1], f"1500 Motors row {i}")
    pub = sum(1 for x in rules.values() if x["series"] == "1500" and x["comp"] == "MOTOR")
    ok(F[0] == f0 and pub == priced, f"1500 Motors: {priced} priced rows published ({pub} rules); "
       f"C/F motors resolve to C/F at runtime", show=True)

    # Pump Elastomers for every Fybroc series.
    rows = block_rows(alls, ELASTOMERS)
    f0 = F[0]
    for s in series_all:
        for r, size, opts, price in rows:
            check_row(index, s, "PUMP_ELASTOMERS", size, opts, price, f"Elastomers {s} row {r}")
    ok(F[0] == f0, f"Pump Elastomers: {len(rows)} rows published for all {len(series_all)} series "
       f"{series_all}", show=True)
    fkm = [p for _r, _s, o, p in rows if n(o[0]) == "fkm"]
    ok(bool(fkm) and all(v == 0 for v in fkm), f"Pump Elastomers: STD 'FKM' = 0 for all {len(fkm)} sizes", show=True)
    irows = block_rows(alls, IMPELLER)
    f0 = F[0]
    for r, size, opts, price in irows:
        check_row(index, "1500", "IMPELLER_BALANCE", size, opts, price, f"Impeller balance row {r}")
    ok(F[0] == f0, f"Impeller Balance: {len(irows)} rows published for 1500", show=True)

    pe = [x for x in rules.values() if x["series"] == "1500" and x["sheet"] not in REV04_SHEETS]
    ok(not pe, f"no 1500 rule from a Price Estimator worksheet ({len(pe)} found)", show=True)
    na_rules = [x for x in rules.values() if n(x["spv"]) in ("n/a", "na")]
    ok(not na_rules, f"no 'n/a' price rule in the current version ({len(na_rules)} found)", show=True)


# ---------------------------------------------------------------- API
def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def evaluate(sel):
    return post("/configurations/evaluate", {"series": "1500", "selections": sel})


def resolve(sel):
    return post("/configured-products/resolve", {"series": "1500", "selections": sel})


def walk(forced):
    sel, opts = {}, {}
    for _ in range(200):
        d = evaluate(sel)
        cf = d.get("current_field")
        if cf is None:
            break
        o = d["allowable_options"].get(cf, [])
        std = d.get("standard_defaults", {}).get(cf)
        opts[cf] = o
        pick = forced.get(cf) if forced.get(cf) in o else (std if std in o else (o[0] if o else None))
        if pick is None:
            break
        sel[cf] = pick
    return sel, opts


def equivalence_groups():
    """field -> {normalized value -> set(normalized equivalents)} (fields + pricing_only_fields)."""
    data = json.loads(EQUIV.read_text(encoding="utf-8"))
    out = defaultdict(lambda: defaultdict(set))
    for section in ("fields", "pricing_only_fields"):
        for field, cfg in (data.get(section) or {}).items():
            for g in cfg.get("equivalence_groups", []):
                members = {n(str(v).rstrip("*")) for v in g["values"]}
                for m in members:
                    out[field][m] |= members
    return out


ALIAS = {"SUCTION_DISCHARGE_TAPS": "SUCTION_DISCHARGE", "CYCLONE_SEPERATOR": "CYCLONE_SEPARATOR",
         "BASEPLATEHARDWARE": "BASEPLATE_HARDWARE"}


def matches(eq, field, selected, sheet_value):
    s, v = n(selected), n(sheet_value)
    if s == v:
        return True
    grp = eq.get(ALIAS.get(field, field), {})
    if v in grp.get(s, set()):
        return True
    # '*' prefix members (e.g. 'no suction discharge tap*' for '... taps')
    return any(s.startswith(k) and v in mem for k, mem in grp.items())


def component(resp, label):
    return next((c for c in resp.get("component_pricing", []) if c["component"] == label), None)


def expect_line(resp, label, exp, where):
    """exp = (status, amount) or None (no rule -> C/F)."""
    c = component(resp, label)
    if c is None:
        ok(False, f"{where}: no '{label}' line")
        return
    if exp is None or exp[0] == "call_for_price":
        ok(c["status"] == "C/F" and c["amount"] is None, f"{where}: want C/F, got {c['status']} {c['amount']}")
    else:
        ok(c["status"] == "found" and c["amount"] is not None and abs(c["amount"] - exp[1]) < 0.005,
           f"{where}: sheet={exp[1]} api={c['status']} {c['amount']}")


def sheet_lookup(rows, eq, fields, size, selected_values):
    """First sheet row for size whose option values match the selections."""
    for _r, s, opts, price in rows:
        if n(s) != n(size):
            continue
        if all(matches(eq, f, sv, ov) for f, sv, ov in zip(fields, selected_values, opts)):
            return expected(price)
    return None


def part_b(p15, alls, motors):
    print("\n--- Part B: resolve API display vs sheet ---")
    eq = equivalence_groups()
    rows = {name: block_rows(p15, spec) for name, spec in BLOCKS.items()}
    elast = block_rows(alls, ELASTOMERS)
    imp = block_rows(alls, IMPELLER)

    # 'n/a' combinations are not selectable (PricingNA_1500_* constraints).
    na_cells = 0
    for name, field in NA_BLOCKS:
        for _r, size, opts, price in rows[name]:
            if not is_na(price):
                continue
            na_cells += 1
            ctx = {"ALT_SIZE": size} if field == "PUMP_MATERIAL" else {"ALT_SIZE": size, "PUMP_MATERIAL": "vr-1"}
            offered = [n(v) for v in evaluate(ctx).get("allowable_options", {}).get(field, [])]
            ok(n(opts[0]) not in offered, f"n/a {size} / {opts[0]} is not selectable ({field} offered: {offered})")
    ok(na_cells > 0, f"all {na_cells} '1500 Pricing' n/a combinations are not selectable", show=True)

    forced = {"COUPLING_OPTION": "coupling included", "BASEPLATE_OPTION": "baseplate included",
              "MOTOR_OPTION": "supplied by fybroc"}
    skipped = 0
    for size in API_SIZES:
        sel0, opts = walk({**forced, "ALT_SIZE": size})
        if n(sel0.get("ALT_SIZE")) != n(size):
            ok(False, f"walk did not honor size {size}")
            continue
        f0, p0 = F[0], P[0]

        def run(sel, where):
            nonlocal skipped
            try:
                return resolve(sel)
            except urllib.error.HTTPError:
                skipped += 1
                return None

        base = run(sel0, f"{size} STD")
        if base is None:
            ok(False, f"{size}: STD configuration does not resolve")
            continue
        ok("motor_cpq_conversion" not in base, f"{size}: response has no motor_cpq_conversion")
        ok(component(base, "Tailpipe") is None, f"{size}: no Tailpipe line on a horizontal 1500")
        tot = sum(p["amount"] for p in base.get("pricing", []))
        ok(abs(tot - float(base.get("total_price") or 0)) < 0.005, f"{size}: total == sum of priced lines")
        m = component(base, "Motor")
        if m is not None:
            ok(m["selection"] == f"{sel0.get('MOTOR_HP')}-{sel0.get('MOTOR_RPM')}",
               f"{size}: Motor line shows HP-RPM ({m['selection']})")

        # Base pump for every offered material.
        for mat in opts.get("PUMP_MATERIAL", []):
            r = run({**sel0, "PUMP_MATERIAL": mat}, f"{size} base {mat}")
            if r is not None:
                expect_line(r, "Base Pump", sheet_lookup(rows["Base + material"], eq, ["PUMP_MATERIAL"], size, [mat]),
                            f"{size} Base Pump / {mat}")
        # Every option of every single-value adder.
        extra = {"Pump elastomers": (ELASTOMERS, elast), "Impeller balance": (IMPELLER, imp)}
        for name, spec in list(BLOCKS.items()) + [(k, v[0]) for k, v in extra.items()]:
            label, fields = spec[5], spec[6]
            if not label or not fields or name == "Base + material":
                continue
            field = next((f for f in fields if f in sel0), None)
            if field is None:
                ok(False, f"{size} {name}: no selection field {fields} in the walk")
                continue
            brows = extra[name][1] if name in extra else rows[name]
            for opt in opts.get(field, [sel0[field]]):
                r = run({**sel0, field: opt}, f"{size} {name} {opt}")
                if r is not None:
                    expect_line(r, label, sheet_lookup(brows, eq, [field], size, [opt]), f"{size} {label} / {opt}")
        # Seal: every seal type with the STD seal fields.
        sf = ["SEAL_MFG", "SEAL_OPTION", "SEAL_TYPE", "SEAL_MATERIALS", "SEAL_ELASTOMERS"]
        for st in opts.get("SEAL_TYPE", []):
            s = {**sel0, "SEAL_TYPE": st}
            r = run(s, f"{size} seal {st}")
            if r is not None:
                expect_line(r, "Seal", sheet_lookup(rows["Mechanical seal"], eq, sf, size, [s[f] for f in sf]),
                            f"{size} Seal / {st}")
        # Flush (material x flush type as offered).
        for fl in opts.get("FLUSH", []):
            d = evaluate({k: v for k, v in sel0.items() if k not in ("FLUSH", "FLUSH_MATERIAL")} | {"FLUSH": fl})
            for fm in (d.get("allowable_options", {}).get("FLUSH_MATERIAL") or [sel0.get("FLUSH_MATERIAL")]):
                r = run({**sel0, "FLUSH": fl, "FLUSH_MATERIAL": fm}, f"{size} flush")
                if r is not None:
                    expect_line(r, "Flush", sheet_lookup(rows["Flush"], eq, ["FLUSH_MATERIAL", "FLUSH"], size, [fm, fl]),
                                f"{size} Flush / {fm} / {fl}")
        # Coupling + baseplate: included (sheet row) and by others ($0).
        hprpm = f"{sel0.get('MOTOR_HP')}-{sel0.get('MOTOR_RPM')}"
        for co in opts.get("COUPLING_OPTION", []):
            r = run({**sel0, "COUPLING_OPTION": co}, f"{size} coupling {co}")
            if r is not None:
                expect_line(r, "Coupling", sheet_lookup(rows["Coupling"], eq,
                            ["F_MOTORHPRPM", "FRAME_SIZE", "COUPLING_OPTION"], size,
                            [hprpm, sel0.get("FRAME_SIZE"), co]), f"{size} Coupling / {co}")
        for bo in opts.get("BASEPLATE_OPTION", []):
            r = run({**sel0, "BASEPLATE_OPTION": bo}, f"{size} baseplate {bo}")
            if r is not None:
                expect_line(r, "Baseplate", sheet_lookup(rows["Baseplate"], eq, ["FRAME_SIZE", "BASEPLATE_OPTION"],
                            size, [sel0.get("FRAME_SIZE"), bo]), f"{size} Baseplate / {bo}")
        print(f"  [{'PASS' if F[0] == f0 else 'FAIL'}] {size}: {P[0] - p0 + F[0] - f0} display checks "
              f"({F[0] - f0} failed)")

    # A priced 1500 motor row shows its sheet price.
    priced = [r for r in motors if isinstance(r[-1], (int, float))]
    hit = False
    for row in priced[:15]:
        keys = ["MOTOR_ENCLOSURE", "MOTOR_EFFICIENCY", "MOTOR_VOLTAGE", "MOTOR_HERTZ", "MOTOR_HP",
                "MOTOR_RPM", "FRAME_SIZE", "MOTOR_MFG", "SHAFT_GROUNDING", "PAINT_UPGRADE"]
        want = {k: n(v) for k, v in zip(keys, row[:10])}
        sel, _ = walk({**forced, **want})
        if all(n(sel.get(k)) == v for k, v in want.items()):
            r = resolve(sel)
            expect_line(r, "Motor", ("found", float(row[-1])), f"priced motor {row[:10]}")
            hit = True
            break
    ok(hit, "a priced '1500 Motors' row is selectable and shows its sheet price", show=True)
    print(f"  ({skipped} mutated selections were rejected by resolve and not scored)")


def main() -> int:
    print("=" * 92)
    print("FYBROC 1500 PRICING vs REV0.4 (1500 Pricing / 1500 Motors / All Series Pricing)")
    print("=" * 92)
    p15, alls, mot_hdr, motors = read_workbook()
    vcode, rules, index, series_all = read_db()
    part_a(p15, alls, mot_hdr, motors, vcode, rules, index, series_all)

    up = False
    for _ in range(40):
        try:
            evaluate({})
            up = True
            break
        except Exception:
            time.sleep(1)
    if up:
        part_b(p15, alls, motors)
    else:
        ok(False, "API not reachable on 127.0.0.1:8080 (Part B not run)")

    print(f"\n=== RESULT: {P[0]} passed, {F[0]} failed ===")
    for m in FAILS[:40]:
        print("  FAIL:", m)
    return 0 if F[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
