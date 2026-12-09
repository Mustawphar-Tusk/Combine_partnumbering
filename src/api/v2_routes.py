"""U120 - FastAPI V2 Routes with In-Memory Caching.

Target endpoints:
  GET  /api/v2/families/{family}/configuration-dictionary
  POST /api/v2/families/{family}/configurations/evaluate
  POST /api/v2/families/{family}/configurations/validate
  POST /api/v2/families/{family}/configured-products/resolve

Caching strategy:
  - Configuration dictionary: cached per family, invalidated on publication change
  - Attribute codes: cached per family, invalidated on publication change
  - Evaluate/validate: not cached (depends on input)
  - Resolve: not cached (creates side effects)

Cache is keyed on (family_code, publication_id). When the active publication
changes, the cache auto-invalidates because the key changes.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import pyodbc
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

router_v2 = APIRouter(prefix="/api/v2", tags=["v2"])


# ---------------------------------------------------------------------------
# Value-equivalence pricing bridge
# ---------------------------------------------------------------------------
# The selectable option vocabulary (SeriesFieldOption, e.g. "no suction discharge
# taps") differs from the pricing vocabulary (price.PriceRule SourceOptionValue,
# e.g. "Not_Supplied_by_Fybroc") for several supplied/not-supplied adders. The
# authoritative reconciliation already lives in
# config/runtime_profiles/fybroc_value_equivalences.json (used by the config
# engine). Pricing lookups must use the SAME reconciliation so a selected option
# resolves to its priced row. This builds, per family + field code, a map from a
# normalized selection value to the set of ALL values in its equivalence group
# (so a pricing lookup can try each). Loaded once; small JSON.

_PRICING_ROOT = Path(__file__).resolve().parents[2]

# A few runtime SFO field codes differ from the config field code the
# value-equivalence profile is keyed by. Map the former to the latter for the
# pricing bridge (mirrors the config engine's SFO->combo field mapping).
_EQUIV_FIELD_ALIAS = {
    "SUCTION_DISCHARGE_TAPS": "SUCTION_DISCHARGE",
    "CYCLONE_SEPERATOR": "CYCLONE_SEPARATOR",   # runtime SFO field code (misspelled) -> profile
    "CYCLONE_SEPARATOR": "CYCLONE_SEPARATOR",
    "IMPELLER_SLEEVE": "IMPELLER_SLEEVE",
    "BASEPLATEHARDWARE": "BASEPLATE_HARDWARE",
    "F_COUPLING_OPTION": "COUPLING_OPTION",
}


def _norm_equiv(v: str) -> str:
    # Normalize for matching: lowercase, underscores->spaces, trim. A trailing '*'
    # in the profile marks the field's STANDARD-default value (not a literal), so
    # it is dropped here; prefix semantics are handled in _value_equivalence_map.
    return str(v or "").strip().lower().replace("_", " ").rstrip("*").strip()


@lru_cache(maxsize=8)
def _value_equivalence_map(family_upper: str) -> dict[str, dict[str, set]]:
    """family -> {FIELD_CODE -> {normalized_value -> {equivalent raw values}}}.

    Each equivalence group's members are mutually interchangeable, so any member's
    normalized form maps to the full set of the group's raw values. A profile value
    ending in '*' (STD marker) is registered BOTH as its exact normalized form and
    (because the '*' can stand in for a trailing suffix such as the plural 's', e.g.
    profile 'No Suction Discharge Tap*' vs selection 'no suction discharge taps') as
    a prefix alias, so the selectable value still resolves to the group. Returns {}
    if the family has no profile."""
    path = _PRICING_ROOT / "config" / "runtime_profiles" / f"{family_upper.lower()}_value_equivalences.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, dict[str, set]] = {}
    # "pricing_only_fields" holds groups that bridge the selectable vocabulary to
    # the PRICE-TABLE vocabulary only. The config engine reads "fields" alone, so
    # these never change configuration behaviour.
    sections = list((data.get("fields") or {}).items()) + list(
        (data.get("pricing_only_fields") or {}).items())
    for field_code, cfg in sections:
        field_map: dict[str, set] = {}
        prefix_aliases: list[tuple[str, set]] = []  # (prefix, member_set) for '*' values
        for group in cfg.get("equivalence_groups", []):
            members = [str(v) for v in group.get("values", [])]
            member_set = set(members)
            for m in members:
                field_map.setdefault(_norm_equiv(m), set()).update(member_set)
                if str(m).rstrip().endswith("*"):
                    prefix_aliases.append((_norm_equiv(m), member_set))
        # Register prefix aliases: any selection value that starts with a '*'-marked
        # profile value's prefix maps to that group (covers a wildcard suffix).
        for prefix, member_set in prefix_aliases:
            field_map.setdefault(("prefix:" + prefix), set()).update(member_set)
        if field_map:
            merged = out.setdefault(field_code, {})
            for k, v in field_map.items():
                merged.setdefault(k, set()).update(v)
    return out


# ---------------------------------------------------------------------------
# Cache layer
# ---------------------------------------------------------------------------

class MetadataCache:
    """In-memory cache for configuration metadata. Thread-safe via GIL."""

    def __init__(self):
        self._cache: dict[str, Any] = {}
        self._timestamps: dict[str, float] = {}
        self._ttl_seconds = 300  # 5 minutes max before checking publication

    def get(self, key: str) -> Any | None:
        if key in self._cache:
            age = time.time() - self._timestamps.get(key, 0)
            if age < self._ttl_seconds:
                return self._cache[key]
            else:
                del self._cache[key]
                del self._timestamps[key]
        return None

    def set(self, key: str, value: Any) -> None:
        self._cache[key] = value
        self._timestamps[key] = time.time()

    def invalidate(self, prefix: str = "") -> None:
        keys_to_remove = [k for k in self._cache if k.startswith(prefix)]
        for k in keys_to_remove:
            del self._cache[k]
            self._timestamps.pop(k, None)


# Global cache instance (lives for the process lifetime)
_cache = MetadataCache()


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _get_conn_str(request: Request) -> str:
    settings = request.app.state.settings
    return settings.connection_string


# Short-lived cache of the active publication. It changes only when a new
# metadata publication is activated (rare), so caching it avoids an extra DB
# round-trip on every request - which matters a lot when the DB is reached over
# a remote tunnel (e.g. ngrok) where each query has real network latency.
_ACTIVE_PUB_CACHE: dict[str, object] = {"value": None, "expires": 0.0}
_ACTIVE_PUB_TTL_SECONDS = 60.0


def _get_active_publication(
    conn_str: str, conn: "pyodbc.Connection | None" = None
) -> tuple[int, str]:
    """Return (publication_id, version_code) for the active publication.

    Reuses the caller's open connection when provided (avoids a second
    TCP+TLS+login handshake per request), and caches the result for a short TTL
    since the active publication rarely changes.
    """
    now = time.monotonic()
    cached = _ACTIVE_PUB_CACHE["value"]
    if cached is not None and now < float(_ACTIVE_PUB_CACHE["expires"]):
        return cached  # type: ignore[return-value]

    owns_conn = conn is None
    if owns_conn:
        conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        row = conn.cursor().execute(
            "SELECT TOP 1 MetadataPublicationId, VersionCode "
            "FROM cfg.MetadataPublication WHERE Status = 'Active' "
            "ORDER BY ActivatedAt DESC"
        ).fetchone()
        if row is None:
            raise RuntimeError("No active metadata publication")
        result = (int(row[0]), str(row[1]))
        _ACTIVE_PUB_CACHE["value"] = result
        _ACTIVE_PUB_CACHE["expires"] = now + _ACTIVE_PUB_TTL_SECONDS
        return result
    finally:
        if owns_conn:
            conn.close()


# ---------------------------------------------------------------------------
# Authoritative configuration hierarchy (Fybroc)
# ---------------------------------------------------------------------------
# The engineering hierarchy from the Rev0.3 Constraints / To Do ordering.
# Configuration constraints are hierarchical: a field becomes reachable only
# after every preceding APPLICABLE field is selected. This order is the single
# server-side authority for progressive gating and reset-on-upstream-change;
# the UI consumes the server's decision rather than re-deriving it.
FYBROC_FIELD_HIERARCHY: tuple[str, ...] = (
    # Primary configuration
    "ALT_SIZE", "PUMP_MATERIAL", "FLANGE_TYPE",
    # Pump Options group (horizontal)
    "SHAFT_MATERIAL", "CASING_DRAINS", "SUCTION_DISCHARGE_TAPS", "SLEEVE",
    "PUMP_ELASTOMERS", "GLAND_HARDWARE", "FLUSH", "FLUSH_MATERIAL",
    "CYCLONE_SEPERATOR", "IMPELLER_BALANCE",
    "CASING_HARDWARE", "BEARING_OPTION", "POWER_FRAME_HARDWARE",
    # Pump Options group (vertical-specific)
    "WETTED_HARDWARE", "WETTED_HARDWARE_SELECTION",
    "FLUSH_OPTIONS", "VAPOR_SEAL", "STRAINER",
    # Seal Assembly group (in order)
    "SEAL_OPTION", "SEAL_TYPE", "SEAL_MATERIALS", "SEAL_ELASTOMERS",
    "SEAL_GUARD", "SEAL_MFG",
    # Options group
    "COUPLING_OPTION", "COUPLING_GUARD", "BASEPLATE_OPTION", "BASEPLATEHARDWARE",
    "MOUNTING_PLATE_OPTION",
    # Impeller
    "IMPELLER_TRIM", "DYNAMIC_IMPELLER",
    # Vertical-specific
    "SETTING", "SETTING/LENGTH", "LENGTH", "TAILPIPE_OPTION", "TAILPIPE_LENGTH",
    # Motor group
    "MOTOR_OPTION", "MOTOR_CONTROL", "MOTOR_HP", "MOTOR_RPM",
    "MOTOR_VOLTAGE", "MOTOR_HERTZ", "FRAME_SIZE",
    "MOTOR_ENCLOSURE", "MOTOR_EFFICIENCY", "MOTOR_MFG",
    # Testing / Other
    "PERFORMANCE_TESTING", "HYDROTEST_CERTIFICATE", "VIBRATION_TESTING",
    "SOUND_LEVEL_TESTING", "NAMEPLATE", "CUSTOMER_NAMEPLATE", "PAINT_UPGRADE",
    "SHAFT_GROUNDING", "C_FACE_ADAPTOR",
)

# Fields not in the explicit hierarchy sort after it, alphabetically, so an
# unknown/new field is still ordered deterministically (never silently first).
_HIERARCHY_INDEX = {fc: i for i, fc in enumerate(FYBROC_FIELD_HIERARCHY)}


# ---------------------------------------------------------------------------
# Authoritative presentation grouping (Fybroc)
# ---------------------------------------------------------------------------
# Source: the Fybroc pump specification sheet (Rev0.4 Selections layout). This
# is PRESENTATION ONLY - it mirrors the Dean sectioned UI and does NOT change
# Part-Number assembly, parity, constraints, or pricing. Field codes are the
# real cfg.SeriesFieldOption codes (see FYBROC_FIELD_HIERARCHY).
#
# Horizontal pumps use the "Mechanical Seals" group. Vertical pumps (sump/
# cantilever series such as 5500/5530) have NO mechanical seal; for them the
# Mechanical Seals group is REPLACED by a "Vertical Pump" group that carries the
# setting/length and tailpipe fields. A field only renders if the series/current
# selections actually expose it (fields absent for a series are simply not shown
# - Fybroc has no C/F placeholders), so one grouping serves every series.
FYBROC_FIELD_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Pump Information", (
        "ALT_SIZE", "PUMP_MATERIAL", "FLANGE_TYPE", "SHAFT_MATERIAL",
        "CASING_DRAINS", "SUCTION_DISCHARGE_TAPS", "SLEEVE", "PUMP_ELASTOMERS",
        "GLAND_HARDWARE", "FLUSH", "FLUSH_MATERIAL", "FLUSH_OPTIONS",
        "CYCLONE_SEPERATOR", "IMPELLER_BALANCE",
        # vertical-specific wetted-path fields
        "WETTED_HARDWARE", "WETTED_HARDWARE_SELECTION", "VAPOR_SEAL", "STRAINER",
    )),
    ("Mechanical Seals", (
        "SEAL_OPTION", "SEAL_MFG", "SEAL_TYPE", "SEAL_MATERIALS",
        "SEAL_ELASTOMERS", "SEAL_GUARD",
    )),
    ("Options", (
        "BEARING_OPTION", "COUPLING_OPTION", "COUPLING_GUARD", "BASEPLATE_OPTION",
        "CASING_HARDWARE", "BASEPLATEHARDWARE", "POWER_FRAME_HARDWARE",
        "MOUNTING_PLATE_OPTION",
    )),
    ("Impeller", (
        "IMPELLER_TRIM", "DYNAMIC_IMPELLER",
    )),
    ("Motor", (
        "MOTOR_OPTION", "MOTOR_CONTROL", "MOTOR_HP", "MOTOR_RPM",
        "MOTOR_VOLTAGE", "MOTOR_HERTZ", "FRAME_SIZE", "MOTOR_ENCLOSURE",
        "MOTOR_EFFICIENCY", "C_FACE_ADAPTOR", "MOTOR_MFG",
    )),
    ("Testing", (
        "PERFORMANCE_TESTING", "HYDROTEST_CERTIFICATE", "VIBRATION_TESTING",
        "SOUND_LEVEL_TESTING", "NAMEPLATE", "CUSTOMER_NAMEPLATE", "PAINT_UPGRADE",
        "SHAFT_GROUNDING",
    )),
)

# Vertical pumps have no mechanical seal: the "Mechanical Seals" group is
# replaced (in place, same position) by this "Vertical Pump" group, which groups
# the setting/length and tailpipe fields together per the Vertical Pump spec.
_FYBROC_VERTICAL_GROUP = ("Vertical Pump", (
    "SETTING/LENGTH", "SETTING", "LENGTH", "TAILPIPE_OPTION", "TAILPIPE_LENGTH",
))

# A Fybroc configuration is VERTICAL when it has no mechanical seal but does
# carry a setting (the vertical sump/cantilever families). Detected from the
# fields actually present for the series/selections, so it is data-driven.
def _fybroc_is_vertical(present_fields: set[str]) -> bool:
    up = {f.upper() for f in present_fields}
    has_seal = "SEAL_OPTION" in up
    has_setting = "SETTING" in up or "SETTING/LENGTH" in up
    return (not has_seal) and has_setting


# ---------------------------------------------------------------------------
# Authoritative configuration hierarchy + grouping (Dean)
# ---------------------------------------------------------------------------
# Source: Dean Data Sheet Rev 2.xlsm — the "Smart Number" selection layout
# (B3:AL26) and the "Data Sheet" grouped spec layout (B12:I71), which agree with
# the Dean Pump Specification Sheet. This defines the UI SELECTION order and the
# 10 presentation GROUPS. It is PRESENTATION ONLY: it does not affect Part-Number
# assembly, parity, or the certified PCL v0.1 numbering (those remain owned by
# cfg.usp_AssembleConfiguredProduct + dean_identifier.py).
#
# Field codes below are the real cfg.SeriesFieldOption codes. Some authoritative
# groups (Motor beyond FRAME_SIZE, Testing & Documentation, Barrier Plan) have no
# selectable Dean field yet (external-DB / unbuilt engineering gaps); their fields
# therefore surface as Contact-Factory (C/F) placeholders rather than being hidden.
DEAN_FIELD_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Pump Information", (
        "SERIES", "ALT_SIZE", "SIZE", "PUMP_CONFIGURATION",
        "PUMP_MATERIAL", "CASING_MATERIAL", "CASING_DRAIN", "CASING_TAPS",
        "CASING_GASKET", "FLANGE_CONFIGURATION", "SPOT_FACING", "CASING_WEAR_RING",
        "TACK_WELD_WEAR_RINGS", "CASING_MOUNTING", "SEAL_CHAMBER_CONFIG",
        "SHIPPING_GASKET", "CASING_HEAT_JACKET",
    )),
    ("Impeller", (
        "IMPELLER_TRIM", "IMPELLER_BALANCE", "IMPELLER_MATERIAL",
        "IMPELLER_WEAR_RING_MATERIAL",
    )),
    ("Power Frame", (
        "SHAFT_CONFIGURATION", "SHAFT_MATERIAL", "BEARING_LUBRICATION",
        "BEARING_SEAL", "OILER_OPTIONS", "SIGHT_GLASS", "BEARING_FRAME_COOLING",
        "MAGNETIC_DRAIN", "EXPANSION_CHAMBER",
    )),
    ("Coupling", (
        "COUPLING_TYPE", "COUPLING_GUARD",
    )),
    ("Pump Seal", (
        "SEAL_OPTION", "SEAL_MANUFACTURER", "SEAL_CONFIGURATION", "SEAL_TYPE",
        "GLAND_TYPE", "GLAND_GASKET", "SHAFT_SLEEVE_MATERIAL",
        "INBOARD_ROTATING_FACE_MATERIAL", "INBOARD_STATIONARY_FACE_MATERIAL",
        "INBOARD_ELASTOMER", "INBOARD_HARDWARE_MATERIAL",
        "OUTBOARD_ROTATING_FACE_MATERIAL", "OUTBOARD_STATIONARY_FACE_MATERIAL",
        "OUTBOARD_ELASTOMERS", "OUTBOARD_HARDWARE_MATERIAL",
        "HYDROPADS", "PUMPING_RING", "THROTTLE_BUSHING", "MIN_FLO_BUSHING",
        "LANTERN_RING",
    )),
    ("Flush / Barrier / Cooling Plan", (
        "FLUSH_PLAN", "FLUSH_PLAN_ROUTING", "FLUSH_CONNECTIONS",
        "FLUSH_TEMPERATURE_RANGE", "FLUSH_COOLING_MEDIA",
        "BARRIER_PLAN", "BARRIER_PLAN_EXTRAS",
        "COOLING_PLAN", "COOLING_PLAN_PIPING", "COOLING_PLAN_EXTRAS",
    )),
    # Motor: the authoritative fields from the new "Motor Numbering.xlsm" (10
    # real selectable fields that combine into the 4-char motor code). Replaces
    # the old placeholder motor field codes (MOTOR_OPTIONS/MOTOR_HP/... were
    # never loaded as selectable Dean options). Order follows the workbook's
    # motor spec columns. FRAME_SIZE sits in its natural position.
    ("Motor", (
        "MOTOR", "MOTOR_CONTROL", "FRAME_SIZE", "RATED_SPEED", "RATED_POWER",
        "VOLTAGE", "PHASE_FREQUENCY", "ENCLOSURE", "EFFICIENCY", "BRAND",
    )),
    ("Baseplate", (
        "BASEPLATE_TYPE", "DRIP_PAN", "ALIGNMENT_LUGS", "LIFTING_LUGS",
        "LEVELLING_SCREWS", "GROUNDING_LUG", "GROUT_HOLE", "ISOLATION_PADS",
        "STILTS",
    )),
    ("Testing & Documentation", (
        "PERFORMANCE_TESTING", "HYDRO_TEST", "VIBRATION", "SOUND_LEVEL",
        "GENERAL_INSPECTION", "DOCUMENTATION_1", "DOCUMENTATION_2",
        "DOCUMENTATION_3", "DOCUMENTATION_4",
    )),
    ("Additional Options", (
        "PAINT_OPTIONS", "COATING", "AUXILLARY_NAMEPLATE", "CRATING",
    )),
)

# Flattened Dean field order (derived from the groups) + the field->group map.
DEAN_FIELD_HIERARCHY: tuple[str, ...] = tuple(
    fc for _grp, fcs in DEAN_FIELD_GROUPS for fc in fcs
)
_DEAN_HIERARCHY_INDEX = {fc: i for i, fc in enumerate(DEAN_FIELD_HIERARCHY)}


def _family_hierarchy_index(family_upper: str | None) -> dict[str, int]:
    """The field->rank index for the given family (Dean has its own; everything
    else uses the Fybroc hierarchy)."""
    if family_upper and family_upper.upper() == "DEAN":
        return _DEAN_HIERARCHY_INDEX
    return _HIERARCHY_INDEX


def _hierarchy_rank(field_code: str, family_upper: str | None = None) -> tuple[int, str]:
    fc = field_code.upper()
    idx = _family_hierarchy_index(family_upper)
    return (idx.get(fc, len(idx)), fc)


def _order_fields(field_codes, family_upper: str | None = None) -> list[str]:
    """Return field codes sorted by the authoritative hierarchy for the family.
    Fybroc (default) is byte-unchanged; Dean uses the Smart-Number order."""
    return sorted(field_codes, key=lambda fc: _hierarchy_rank(fc, family_upper))


def _fybroc_field_groups_payload(ordered_fields: list[str]) -> list[dict]:
    """Fybroc presentation grouping (mirrors the Dean sectioned UI). Includes
    ONLY the fields actually present for the series/selections (Fybroc has no
    C/F placeholders). Vertical pumps (no mechanical seal, has a setting) swap
    the Mechanical Seals group for the Vertical Pump group, in the same slot.
    A group with no present members is dropped so the UI shows no empty header.
    """
    present = set(ordered_fields)
    vertical = _fybroc_is_vertical(present)
    groups: list[dict] = []
    covered: set[str] = set()
    # SERIES is the series identifier (shown in the Series selector / lookup
    # header), not a configurable grid field - never render it as a field row.
    covered.add("SERIES")
    for grp, fcs in FYBROC_FIELD_GROUPS:
        # Vertical pumps: replace Mechanical Seals with the Vertical Pump group.
        if grp == "Mechanical Seals" and vertical:
            grp, fcs = _FYBROC_VERTICAL_GROUP
        members = []
        for fc in fcs:
            if fc in present:
                members.append({"field": fc, "placeholder": False})
                covered.add(fc)
        if members:
            groups.append({"group": grp, "fields": members})
    # Any present field not mapped to a group is surfaced under "Other" so it is
    # never silently dropped (keeps the grouping honest as fields evolve).
    leftover = [fc for fc in ordered_fields if fc not in covered]
    if leftover:
        groups.append({
            "group": "Other",
            "fields": [{"field": fc, "placeholder": False} for fc in leftover],
        })
    return groups


def _field_groups_payload(
    ordered_fields: list[str],
    family_upper: str | None,
    selections: dict | None = None,
) -> list[dict]:
    """Presentation grouping for the UI: the authoritative Dean group structure,
    in group order. Each group lists its fields in authoritative order; every
    field carries a `placeholder` flag:

      - placeholder=False -> a real, selectable cfg.SeriesFieldOption field
        (present in `ordered_fields`); the UI renders its dropdown.
      - placeholder=True  -> an authoritative field with no selectable Dean
        option yet (external-DB / unbuilt engineering gap). Per the product
        decision these are NOT hidden: the UI renders them as a disabled
        Contact-Factory (C/F) row so the spec-sheet layout stays complete.

    IMPORTANT distinction: a field can be absent from `ordered_fields` for two
    very different reasons, and only ONE of them is a C/F gap:

      1. It is UNBUILT (no Dean option exists / external-DB) -> genuine C/F
         placeholder (placeholder=True). Examples: most Motor fields, all of
         Testing & Documentation, Barrier Plan.
      2. It was deliberately EXCLUDED by the chosen PUMP_CONFIGURATION bundle
         (macro-authoritative gating of the Baseplate/Coupling/Motor component
         groups). This is the user's own choice, NOT a factory gap, so it is
         OMITTED entirely (and its group header dropped if the whole group is
         excluded) - showing "contact factory" there would be misleading.

    Fybroc has its own grouping (no C/F placeholders; vertical pumps swap the
    Mechanical Seals group for a Vertical Pump group). Returns [] for families
    with no defined grouping -> the UI then renders a flat field list."""
    fam = (family_upper or "").upper()
    if fam == "FYBROC":
        return _fybroc_field_groups_payload(ordered_fields)
    if fam != "DEAN":
        return []
    present = set(ordered_fields)
    sel = selections or {}
    # SERIES is owned by the top-of-UI Series selector, not the field grid, so it
    # is omitted here (and must not appear as a C/F placeholder - it is not a
    # factory gap). The SIZE field (ALT_SIZE / SIZE), by contrast, IS a real
    # selectable Pump-Information field: it must render so the user can pick a
    # size after choosing a series (it also scopes the size-dependent options).
    # It is therefore NOT omitted - when present in ordered_fields it renders as
    # a normal selectable field; when absent for a series it is simply not shown
    # (no C/F), because size is a configuration input, not an unbuilt component.
    identity_fields = {"SERIES"}
    size_fields = {"ALT_SIZE", "SIZE"}
    # Fields removed by the current PUMP_CONFIGURATION bundle: these are
    # intentionally-excluded, not C/F. Hide them rather than flag them.
    bundle_excluded = _dean_pump_config_excluded_fields(sel)
    # Which COMPONENT groups the bundle excludes (BASEPLATE / COUPLING / MOTOR).
    # When a whole component is excluded, its entire authoritative UI group is
    # dropped - including any unbuilt fields in it - because the component is
    # simply not part of this pump (showing C/F there would be misleading).
    excluded_components = _dean_excluded_components(sel)
    groups: list[dict] = []
    covered: set[str] = set()
    for grp, fcs in DEAN_FIELD_GROUPS:
        # Skip an entire authoritative group the bundle excludes as a component.
        if _DEAN_GROUP_TO_COMPONENT.get(grp) in excluded_components:
            continue
        members = []
        for fc in fcs:
            if fc.upper() in identity_fields:
                # SERIES is owned by the top-of-UI selector - never a grid field.
                if fc in present:
                    covered.add(fc)
                continue
            if fc in present:
                members.append({"field": fc, "placeholder": False})
                covered.add(fc)
            elif fc.upper() in size_fields:
                # Size is a configuration INPUT, not an unbuilt component: when a
                # series has no such field it is simply absent (no C/F row).
                continue
            elif fc.upper() in bundle_excluded:
                # Deliberately excluded by the bundle -> omit (not a C/F gap).
                continue
            else:
                # Authoritative but unbuilt -> Contact-Factory placeholder.
                members.append({"field": fc, "placeholder": True})
        # Drop a group that ends up with no members (e.g. a component group the
        # bundle fully excludes), so the UI doesn't show an empty header.
        if members:
            groups.append({"group": grp, "fields": members})
    # Any applicable field not mapped to an authoritative group (new/unknown
    # field) is surfaced under "Other" so it is never silently dropped.
    leftover = [fc for fc in ordered_fields if fc not in covered]
    if leftover:
        groups.append({
            "group": "Other",
            "fields": [{"field": fc, "placeholder": False} for fc in leftover],
        })
    return groups


# Fields whose option values are numeric and must be presented in ASCENDING
# NUMERIC order (not string order, which mixes "1, 1.5, 10, 100, 15, 2, ...").
NUMERIC_OPTION_FIELDS = {"MOTOR_HP", "MOTOR_RPM", "MOTOR_HERTZ", "MOTOR_VOLTAGE",
                         "IMPELLER_TRIM",
                         # Vertical-series numeric fields (5500/5530/...): these
                         # are whole-number sizes stored as strings, so SQL string
                         # order mixes 1,10,11,...,2,3. Present ascending numeric.
                         "SETTING", "LENGTH", "TAILPIPE_LENGTH"}

# DIMENSIONAL fields whose option values are compound sizes like "10x12x16"
# (suction x discharge x impeller). Plain string order mis-sorts these
# ("10x12x16" before "2x3x6" because '1' < '2'); they must sort by the tuple of
# their numeric parts so the UI shows an ascending, logical progression.
DIMENSIONAL_OPTION_FIELDS = {"ALT_SIZE"}

# ---------------------------------------------------------------------------
# Dean PUMP_CONFIGURATION applicability gating (authoritative from the Dean Data
# Sheet Rev 2 macro `Sheet1.Worksheet_Change` at Data Sheet!D8). Selecting the
# Pump Configuration bundle determines whether the Baseplate, Coupling, and Motor
# component groups are part of the pump at all. When a group is excluded, its
# fields are NOT applicable (dropped from the field set, like WETTED_HARDWARE_
# SELECTION) and therefore not priced.
#
# This is Dean-only: PUMP_CONFIGURATION with these bundle values exists only for
# Dean. Fybroc has no PUMP_CONFIGURATION field, so the gate never triggers for
# Fybroc and its applicability is unchanged.
DEAN_COMPONENT_GROUP_FIELDS = {
    "BASEPLATE": {"BASEPLATE_TYPE", "DRIP_PAN", "ALIGNMENT_LUGS", "LIFTING_LUGS",
                  "LEVELLING_SCREWS", "GROUNDING_LUG", "GROUT_HOLE",
                  "ISOLATION_PADS", "STILTS"},
    "COUPLING": {"COUPLING_TYPE", "COUPLING_GUARD"},
    # The Motor component is now the full motor spec (new Motor Numbering.xlsm),
    # not just FRAME_SIZE. All 10 motor fields belong to the MOTOR component so
    # PUMP_CONFIGURATION bundle gating drops/keeps them together.
    "MOTOR": {"MOTOR", "MOTOR_CONTROL", "FRAME_SIZE", "RATED_SPEED",
              "RATED_POWER", "VOLTAGE", "PHASE_FREQUENCY", "ENCLOSURE",
              "EFFICIENCY", "BRAND"},
}

# Pump Configuration bundle -> set of component groups INCLUDED. Any group not in
# the set is excluded (its fields drop out). Matches the 8 bundles in the Dean
# SeriesFieldOption PUMP_CONFIGURATION domain and the macro cascade.
DEAN_PUMP_CONFIG_INCLUDES = {
    "pump only": set(),
    "pump and baseplate": {"BASEPLATE"},
    "pump, baseplate, and coupling": {"BASEPLATE", "COUPLING"},
    "pump and motor": {"MOTOR"},
    "pump, baseplate, and motor": {"BASEPLATE", "MOTOR"},
    "pump, baseplate, coupling and motor": {"BASEPLATE", "COUPLING", "MOTOR"},
    "pump and coupling": {"COUPLING"},
    "pump, coupling and motor": {"COUPLING", "MOTOR"},
}


# Component groups whose fields the PUMP_CONFIGURATION bundle may still HIDE when
# excluded. Per the authoritative Pump Constraints matrix, the Baseplate fields
# (BASEPLATE_TYPE, DRIP_PAN, ALIGNMENT_LUGS, ...) and the Coupling fields
# (COUPLING_TYPE, COUPLING_GUARD) are marked STANDARD (value NONE / Not Required)
# on EVERY model - including Pump-Only models - so they are ALWAYS applicable and
# must always display + STD-seed regardless of the bundle. Only MOTOR stays
# bundle-gated (FRAME_SIZE is not a Pump-Constraints standard field; it comes from
# the motor tables and only applies when the bundle includes a motor). Dean-only.
DEAN_BUNDLE_GATED_COMPONENTS = {"MOTOR"}


@lru_cache(maxsize=1)
def _dean_pricing_profile() -> dict:
    """Engineering pricing guidance for Dean (config/pricing_profiles/dean_std_options.json):
    which Std Options fields are priced, and which values are custom or priceless."""
    path = _PRICING_ROOT / "config" / "pricing_profiles" / "dean_std_options.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _dean_pump_config_excluded_fields(selections: dict) -> set[str]:
    """Fields that are NOT applicable given the chosen PUMP_CONFIGURATION bundle.

    Only components in DEAN_BUNDLE_GATED_COMPONENTS (currently just MOTOR) are
    bundle-gated. Baseplate and Coupling are authoritative-standard on every model
    (Pump Constraints), so they are never excluded here - they always display and
    STD-seed. Empty set when PUMP_CONFIGURATION is unset or not a recognized Dean
    bundle (so non-Dean configs are unaffected).
    """
    pc = None
    for k, v in selections.items():
        if k.upper() == "PUMP_CONFIGURATION" and v is not None and str(v).strip():
            pc = str(v).strip().lower()
            break
    if pc is None or pc not in DEAN_PUMP_CONFIG_INCLUDES:
        return set()
    included = DEAN_PUMP_CONFIG_INCLUDES[pc]
    excluded = set()
    for group, fields in DEAN_COMPONENT_GROUP_FIELDS.items():
        if group in DEAN_BUNDLE_GATED_COMPONENTS and group not in included:
            excluded |= fields
    return excluded


def _dean_excluded_components(selections: dict) -> set[str]:
    """The COMPONENT groups (BASEPLATE / COUPLING / MOTOR) the chosen
    PUMP_CONFIGURATION bundle excludes. Empty set when PUMP_CONFIGURATION is
    unset or not a recognized Dean bundle. Used to drop whole authoritative UI
    groups (presentation only) - the authoritative field/pricing gating remains
    _dean_pump_config_excluded_fields."""
    pc = None
    for k, v in selections.items():
        if k.upper() == "PUMP_CONFIGURATION" and v is not None and str(v).strip():
            pc = str(v).strip().lower()
            break
    if pc is None or pc not in DEAN_PUMP_CONFIG_INCLUDES:
        return set()
    included = DEAN_PUMP_CONFIG_INCLUDES[pc]
    # Only bundle-gated components (MOTOR) can be dropped wholesale; Baseplate and
    # Coupling are authoritative-standard and always shown (see
    # DEAN_BUNDLE_GATED_COMPONENTS / _dean_pump_config_excluded_fields).
    return {g for g in DEAN_COMPONENT_GROUP_FIELDS
            if g in DEAN_BUNDLE_GATED_COMPONENTS and g not in included}


# Maps an authoritative presentation GROUP (DEAN_FIELD_GROUPS) to the component
# gate (DEAN_COMPONENT_GROUP_FIELDS key) that can exclude it wholesale via the
# PUMP_CONFIGURATION bundle. Groups not listed here are never bundle-excluded.
_DEAN_GROUP_TO_COMPONENT = {
    "Coupling": "COUPLING",
    "Baseplate": "BASEPLATE",
    "Motor": "MOTOR",
}


_DIM_SPLIT = re.compile(r"\s*x\s*", re.IGNORECASE)


def _numeric_option_key(value: str):
    """Sort key that orders numeric option strings by value, text last.

    Returns (0, number) for parseable numerics and (1, lowercased text) for
    non-numeric values, so numbers sort ascending and any stray text sorts
    after them deterministically.
    """
    try:
        return (0, float(str(value).strip()))
    except (TypeError, ValueError):
        return (1, str(value).strip().lower())


# Fields whose values are a number followed by a unit ("1.5 HP", "1800 RPM").
# Sorted ascending by the leading number (Dean motor fields; Fybroc has none).
UNIT_NUMERIC_OPTION_FIELDS = {"RATED_POWER", "RATED_SPEED"}
_LEADING_NUM = re.compile(r"^\s*(\d+(?:\.\d+)?)")


def _unit_numeric_option_key(value: str):
    """(0, number) for values that start with a number ("7.5 HP" -> 7.5), else
    (1, lowercased text) so any non-numeric value sorts last, deterministically."""
    m = _LEADING_NUM.match(str(value))
    if m:
        return (0, float(m.group(1)), str(value).strip().lower())
    return (1, 0.0, str(value).strip().lower())


def _dimensional_option_key(value: str):
    """Sort key for compound "NxNxN" sizes by their numeric parts.

    "1x1.5x6" -> (0, (1.0, 1.5, 6.0)). Values that do not parse as all-numeric
    parts sort last as (1, lowercased text), deterministically.
    """
    parts = _DIM_SPLIT.split(str(value).strip())
    try:
        return (0, tuple(float(p) for p in parts))
    except (TypeError, ValueError):
        return (1, str(value).strip().lower())


def _sort_field_options(field_code: str, options: list[str]) -> list[str]:
    """Order a field's options for presentation.

    Numeric fields (e.g. MOTOR_HP) sort ascending by numeric value; dimensional
    fields (e.g. ALT_SIZE "10x12x16") sort ascending by their numeric parts;
    all other fields keep their existing (SQL string) order. Presentation only -
    the option data itself is unchanged.
    """
    fc = field_code.upper()
    if fc in NUMERIC_OPTION_FIELDS:
        return sorted(options, key=_numeric_option_key)
    if fc in UNIT_NUMERIC_OPTION_FIELDS:
        return sorted(options, key=_unit_numeric_option_key)
    if fc in DIMENSIONAL_OPTION_FIELDS:
        return sorted(options, key=_dimensional_option_key)
    return options


def _selected_size(selections: dict) -> str | None:
    """The pump size from the current selections, if chosen (ALT_SIZE or SIZE).

    Returns None when no size is selected. Used to scope size-aware option
    projection (Dean publishes options PER (series, size); Fybroc's rows are
    series-level with SizeCode NULL).
    """
    for k, v in selections.items():
        if k.upper() in ("ALT_SIZE", "SIZE") and v is not None and str(v).strip():
            return str(v).strip()
    return None


def _dean_series_sizes(cursor, series: str) -> list[str]:
    """Authoritative valid sizes for a Dean series, from cfg.PumpModelReference
    (Series+Size -> BaseIdentifier). Dean does not store size as a
    SeriesFieldOption, so this is the source for the Dean SIZE selector. Returned
    in ascending dimensional order (e.g. 1X1.5X6 before 2X3X6). Empty if none.
    """
    rows = cursor.execute(
        "SELECT DISTINCT SizeCode FROM cfg.PumpModelReference "
        "WHERE PumpFamilyId = (SELECT PumpFamilyId FROM cfg.PumpFamily "
        "WHERE FamilyCode = 'DEAN') AND IsActive = 1 AND UPPER(SeriesCode) = ? "
        "AND SizeCode IS NOT NULL AND LTRIM(RTRIM(SizeCode)) <> ''",
        str(series).strip().upper(),
    ).fetchall()
    sizes = [r[0] for r in rows]
    return _sort_field_options("ALT_SIZE", sizes)  # dimensional ascending sort


def _size_option_clause(size: str | None) -> tuple[str, list]:
    """SQL fragment + params to scope a cfg.SeriesFieldOption read by size.

    Semantics (backward-compatible / Fybroc-safe):
      * size is None (no size chosen yet): no size filter - return the series
        union across all sizes. Fybroc rows (SizeCode NULL) are included as-is.
      * size is set: match series-level rows (SizeCode IS NULL, e.g. Fybroc and
        Dean's ungated BARRIER_PLAN) OR rows for exactly that size. So Fybroc
        (all SizeCode NULL) is unaffected, while Dean narrows to the model size.
    """
    if not size:
        return "", []
    return " AND (SizeCode IS NULL OR SizeCode = ?)", [size]


def _prune_to_prefix(
    ordered_fields: list[str],
    selections: dict[str, str],
) -> tuple[dict[str, str], set[str]]:
    """Enforce reset-on-upstream-change.

    Walk the applicable fields in hierarchy order. Keep a selection only while
    every preceding applicable field is also selected (a contiguous completed
    prefix). Once the first unselected applicable field is hit, every later
    selection is dropped - so changing/clearing an upstream step forces the
    user to re-progress from that step and cannot skip ahead.

    Returns (effective_selections, dropped_field_codes).
    """
    sel_upper = {k.upper(): v for k, v in selections.items()}
    effective: dict[str, str] = {}
    dropped: set[str] = set()
    broken = False  # becomes True at the first incomplete step
    for fc in ordered_fields:
        if broken:
            if fc in sel_upper:
                dropped.add(fc)
            continue
        if fc in sel_upper:
            effective[fc] = sel_upper[fc]
        else:
            # First incomplete applicable step: everything after is downstream.
            broken = True
    return effective, dropped


# ---------------------------------------------------------------------------
# Segment-combination lookup cache
# ---------------------------------------------------------------------------
# The PN-assembly segment lookups query cfg.vw_SegmentCombinationLookup with
# `LOWER(SelectionsJson) LIKE '%kw%'` (leading wildcard = full partition scan),
# and do progressive-fallback retries - so a single /resolve fires ~15 scans,
# and the PUMP_OPTIONS partition alone has 276K rows. On the vertical (5500)
# path this dominated resolve at ~4.3s.
#
# The combination data is STATIC per loaded import batch, so we cache each
# SegmentCode's rows in memory once per process and do the substring matching
# in Python. This preserves the exact prior semantics (all keywords must be
# substrings of lower(SelectionsJson), AND-combined, first match in the view's
# natural scan order = clustered SegmentCombinationImportId order), while
# turning ~15 DB scans per request into one-time in-memory work.
_SEGMENT_ROWS_CACHE: dict = {}   # SegmentCode -> [(selections_json_lower, segment_value), ...]
_SEGMENT_CACHE_TTL_SECONDS = 300.0
_SEGMENT_CACHE_EXPIRES: dict = {}


def _segment_rows(cursor, segment_code):
    """Return cached [(selections_json_lower, segment_value)] for a SegmentCode,
    in the view's natural (clustered id) order. Loaded once per process (short
    TTL), matching cfg.vw_SegmentCombinationLookup's active-batch filter."""
    now = time.monotonic()
    exp = _SEGMENT_CACHE_EXPIRES.get(segment_code, 0.0)
    if segment_code in _SEGMENT_ROWS_CACHE and now < exp:
        return _SEGMENT_ROWS_CACHE[segment_code]
    # Read straight from the same staging source the view uses, INCLUDING the
    # clustered key, and order by it - so the cached "first match" is exactly the
    # row the old `SELECT TOP 1 ... (no ORDER BY)` returned (scan = clustered
    # order). Ordering by SegmentValue would NOT be equivalent: OPTIONS and
    # SEAL_ASSEMBLY have duplicate SegmentValues whose scan order differs from
    # value order, so the winning row could change and break PN parity.
    rows = cursor.execute(
        "SELECT sci.SelectionsJson, sci.SegmentValue "
        "FROM stg.SegmentCombinationImport sci "
        "WHERE sci.SegmentCode = ? "
        "  AND sci.ImportBatchId IN ("
        "      SELECT ImportBatchId FROM stg.SegmentCombinationImportBatch "
        "      WHERE FamilyCode = 'FYBROC' AND Status = 'Loaded') "
        "ORDER BY sci.SegmentCombinationImportId",
        segment_code,
    ).fetchall()
    cached = [((r[0] or "").lower(), r[1]) for r in rows]
    _SEGMENT_ROWS_CACHE[segment_code] = cached
    _SEGMENT_CACHE_EXPIRES[segment_code] = now + _SEGMENT_CACHE_TTL_SECONDS
    return cached


def _seg_first_match(cursor, segment_code, patterns):
    """First SegmentValue whose lower(SelectionsJson) contains EVERY pattern in
    `patterns` (each pattern is a plain substring, already lower-cased, no % ).
    Returns None if no row matches. Mirrors the old
    `WHERE SegmentCode=? AND LOWER(SelectionsJson) LIKE '%p1%' AND ...` + TOP 1."""
    subs = [p for p in patterns if p]
    for js, val in _segment_rows(cursor, segment_code):
        if all(s in js for s in subs):
            return val
    return None


def _load_constraint_context(cursor, pub_id, family_id, series):
    """Read all the CONSTANT constraint data for a (pub, family, series) ONCE, so
    that repeated _apply_constraints calls within a single request (e.g. the
    free-edit endpoint filtering every field) do not re-query the same tables.

    Returns a dict consumed by _apply_constraints via its `ctx` argument. All the
    contained data depends only on (pub, family, series), never on the current
    selections, so it is safe to reuse across every field in one request.
    """
    # Both tables are family-scoped (PumpFamilyId): a family's constraint rules
    # and label->code map are read for THAT family only, so Dean and Fybroc
    # coexist in the same tables without cross-contaminating each other's
    # enforcement (esp. on shared labels like Seal Type / Seal Option / Shaft
    # Material). Fybroc rows are tagged family 2; Dean family 1.
    label_to_sfo = {
        r[0]: r[1] for r in cursor.execute(
            "SELECT ConstraintFieldName, SFOFieldCode FROM cfg.ConstraintFieldMap "
            "WHERE PumpFamilyId = ?", family_id
        ).fetchall()
    }
    feasible_rows = cursor.execute(
        "SELECT TableName, Option1Field, Option1Value, Option2Field, Option2Value, "
        "       Option3Field, Option3Value, Option4Field, Option4Value, "
        "       Allowed, SeriesApplicability "
        "FROM cfg.FeasibleConstraint WHERE PumpFamilyId = ?", family_id
    ).fetchall()

    scope_row = cursor.execute(
        "SELECT DISTINCT SeriesScope FROM cfg.MotorConstraint "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? "
        "AND (SeriesScope = ? OR SeriesScope LIKE ? OR SeriesScope LIKE ? "
        "     OR SeriesScope LIKE ?)",
        pub_id, family_id, series,
        f"{series} %", f"% {series}", f"% {series} %",
    ).fetchone()
    motor_scope = scope_row[0] if scope_row else None

    # All motor-constraint rows for this scope, indexed by
    # (Dimension1Field, Dimension2Field) -> {dim1_value_lower -> {dim2_value_lower}}
    # and the reverse (dim2 -> {dim1}) so both directions are O(1) lookups.
    mc_fwd: dict = {}
    mc_rev: dict = {}
    if motor_scope:
        for d1f, d1v, d2f, d2v in cursor.execute(
            "SELECT Dimension1Field, Dimension1Value, Dimension2Field, Dimension2Value "
            "FROM cfg.MotorConstraint "
            "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND SeriesScope=?",
            pub_id, family_id, motor_scope,
        ).fetchall():
            if d1v is None or d2v is None:
                continue
            k = (d1f, d2f)
            mc_fwd.setdefault(k, {}).setdefault(str(d1v).strip().lower(), set()).add(
                str(d2v).strip().lower())
            mc_rev.setdefault(k, {}).setdefault(str(d2v).strip().lower(), set()).add(
                str(d1v).strip().lower())

    # MotorHpRpm combine pairs: MotorHp value (lower) -> {allowed RPM values (lower)}
    hp_to_rpm: dict = {}
    for hp_v, rpm_v in cursor.execute(
        "SELECT cv_hp.ValueValue, cv_rpm.ValueValue "
        "FROM cfg.CombineVariable cv_hp "
        "JOIN cfg.CombineVariable cv_rpm "
        "  ON cv_rpm.MetadataPublicationId = cv_hp.MetadataPublicationId "
        " AND cv_rpm.PumpFamilyId = cv_hp.PumpFamilyId "
        " AND cv_rpm.TableName = cv_hp.TableName "
        " AND cv_rpm.KeyValue = cv_hp.KeyValue "
        "WHERE cv_hp.MetadataPublicationId = ? AND cv_hp.PumpFamilyId = ? "
        "  AND cv_hp.TableName = 'MotorHpRpm_to_HpAndRpm' "
        "  AND cv_hp.ValueField = 'MotorHp' AND cv_rpm.ValueField = 'MotorRPM'",
        pub_id, family_id,
    ).fetchall():
        if hp_v is None or rpm_v is None:
            continue
        hp_to_rpm.setdefault(str(hp_v).strip().lower(), set()).add(
            str(rpm_v).strip().lower())

    # DEAN WET-END COMBINATION ALLOW-LIST. The Wet End Numbering "combinations"
    # block (stg.SegmentCombinationImport, SegmentCode='WET_END_OPTIONS') is the
    # authoritative allow-list of buildable wet-end option combinations: a full
    # combination with no enumerated row is NOT an allowed build (and has no part
    # number). We load every combo row's SelectionsJson (field_code -> value) once
    # here, lowercased, so _apply_constraints can restrict each wet-end field to
    # values that keep at least one coded combination reachable given the other
    # wet-end picks. Dean-only; None for every other family (no-op -> Fybroc and
    # others are completely unaffected).
    # authoritative allow-list of buildable option combinations for that segment:
    # a full combination with no enumerated row is NOT an allowed build (and has
    # no part-number code). We load every combo row's SelectionsJson
    # (field_code -> value) once here, both lowercased (for case-insensitive
    # matching) and original-cased (for writing values back / snapping STD), so
    # _apply_constraints can restrict each segment field to values that keep at
    # least one coded combination reachable given the other picks in that segment.
    # Applied to the Dean WET_END and POWER_FRAME numbering segments. Dean-only;
    # empty for every other family (no-op -> Fybroc and others are unaffected).
    combo_allowlists: dict[str, dict] = {}
    fam_code_row = cursor.execute(
        "SELECT FamilyCode FROM cfg.PumpFamily WHERE PumpFamilyId = ?", family_id
    ).fetchone()
    if fam_code_row and str(fam_code_row[0]).upper() == "DEAN":
        from . import dean_identifier as _dean_id
        _bid = _dean_id._dean_batch_id(cursor)
        if _bid and _bid > 0:
            for _seg in ("WET_END_OPTIONS", "POWER_FRAME_OPTIONS", "FLUSH_PLAN",
                         "BASEPLATE_OPTIONS", "MOTOR_SPEC"):
                seg_fields = list(_dean_id.SEGMENT_FIELD_ORDER[_seg])
                rows_lc = []    # lowercased, for case-insensitive matching
                rows_orig = []  # original-cased (parallel), for writing back
                for (sj,) in cursor.execute(
                    "SELECT SelectionsJson FROM stg.SegmentCombinationImport "
                    "WHERE ImportBatchId = ? AND SegmentCode = ?", _bid, _seg
                ).fetchall():
                    try:
                        d = json.loads(sj)
                    except (ValueError, TypeError):
                        continue
                    orig = {f: str(d.get(f, "")).strip() for f in seg_fields}
                    rows_lc.append({f: orig[f].lower() for f in seg_fields})
                    rows_orig.append(orig)
                if rows_lc:
                    combo_allowlists[_seg] = {
                        "fields": seg_fields,
                        "rows": rows_lc,
                        "rows_orig": rows_orig,
                    }

    return {
        "series": series,
        "label_to_sfo": label_to_sfo,
        "feasible_rows": feasible_rows,
        "motor_scope": motor_scope,
        "mc_fwd": mc_fwd,
        "mc_rev": mc_rev,
        "hp_to_rpm": hp_to_rpm,
        "combo_allowlists": combo_allowlists,
    }


def _dean_std_combo_autoadjust(cursor, pub_id, family_id, series, selections, ctx=None):
    """STD seed auto-adjust for Dean numbering segments (currently WET_END only;
    power-frame STD snapping is deferred to the standard-fields work). If the
    STD-seeded combination for a covered segment has no enumerated (coded) row,
    snap that segment's fields to the NEAREST coded combination and mutate
    `selections` in place. Returns {field_code: new_value} for every field
    changed (empty if already coded). The segment's first field (Pump Material)
    is weighted so the snap keeps the anchoring value; ties break to the earliest
    (standard) sheet row. The chosen value is always an enumerated option, so the
    segment always resolves to a real code.

    "Nearest" = the coded combination row that agrees with the most seeded
    wet-end values, with Pump Material weighted highest (it anchors the material
    family), then the sheet's own order as a tiebreaker (lowest row = standard).
    Presentation/seed convenience only - it never invents a value outside the
    enumerated combinations, so the resulting combo always has a part-number code.
    """
    # Reuse the caller's pre-loaded constraint context when supplied (avoids a
    # second ~2s load of the 100K+ combo rows per Dean seed). Load only if the
    # caller didn't pass one. Behavior is identical either way.
    if ctx is None:
        ctx = _load_constraint_context(cursor, pub_id, family_id, series)
    allowlists = ctx.get("combo_allowlists") or {}
    # STD auto-adjust (snapping the STD seed onto a coded combination) is DEFERRED
    # for every segment until the Dean standard-fields work: the standard values
    # per series come from the authoritative standard-config source, not from
    # snapping to the nearest enumerated row (which could pick a value the series
    # does not even offer). For now we ONLY ENFORCE each segment's combinations as
    # the allow-list (in _apply_constraints); we do not rewrite the STD seed here.
    STD_AUTOADJUST_SEGMENTS = ()
    changed: dict[str, str] = {}
    for _seg, al in allowlists.items():
        if _seg not in STD_AUTOADJUST_SEGMENTS:
            continue
        seg_fields = al["fields"]
        rows = al["rows"]              # lowercased (for matching)
        rows_orig = al["rows_orig"]    # original-cased (for writing)
        if not rows:
            continue
        seeded = {f: str(selections.get(f, "")).strip().lower() for f in seg_fields}

        # Already a coded combination for this segment? (exact on every field)
        if any(all(row.get(f, "") == seeded[f] for f in seg_fields) for row in rows):
            continue

        # Score each coded row by agreement with the seeded values. The segment's
        # FIRST field (Pump Material / Shaft Configuration) anchors the family, so
        # weight it; then total matches; tie -> earliest (standard) sheet row.
        anchor = seg_fields[0]

        def _score(idx, _rows=rows, _anchor=anchor, _fields=seg_fields, _seeded=seeded):
            row = _rows[idx]
            a = 3 if row.get(_anchor, "") == _seeded.get(_anchor, "") else 0
            matches = sum(1 for f in _fields if row.get(f, "") == _seeded[f])
            return (a, matches, -idx)

        best = rows_orig[max(range(len(rows)), key=_score)]  # original-cased

        # Overwrite the seeded fields that differ, using the chosen coded row's
        # ORIGINAL-cased value (the numbering sheet is the authority for the
        # segment key's casing, so this always hashes to a real code).
        for f in seg_fields:
            target = best.get(f, "")       # original case
            if target.strip().lower() == seeded.get(f, ""):
                continue
            if target == "":
                if f in selections:
                    del selections[f]
                    changed[f] = ""
                continue
            selections[f] = target
            changed[f] = target
    return changed


def _apply_constraints(cursor, pub_id, family_id, series, selections, allowable,
                       ctx=None, std_defaults=None):
    """Apply the authoritative constraints (feasible + motor + combine HP->RPM)
    to `allowable` in place, given the current `selections` as context.

    This is the SINGLE authoritative constraint filter, shared by the linear-walk
    /evaluate endpoint and the free-edit /configurations/resolve-state endpoint.
    `selections` supplies the context (any field can be context for any other -
    the feasible-constraint rows are omni-directional per leg); `allowable` is the
    per-field option lists to filter (only fields present in `allowable` are
    filtered, so a caller wanting to constrain an already-chosen field must
    include that field in `allowable`).

    `ctx`, when provided, is a pre-loaded constraint context from
    _load_constraint_context (constant per pub/family/series). Passing it lets a
    caller that filters many fields in one request avoid re-querying the constant
    constraint tables per field. When omitted, the context is loaded here, so the
    behavior is identical whether or not a context is supplied.

    `std_defaults`, when provided, is {field_code -> STANDARD value} for the
    current (series, size) from the authoritative Pump Constraints matrix. A
    field's STD value is, by definition, part of a complete valid shippable
    configuration, so the feasible-constraint ALLOW/DENY filter must NEVER remove
    a field's own STD value. This guards against a codependency allow-list whose
    source vocabulary does not line up with the Pump Constraints offered values
    (e.g. a "Casing Mounting" sub-block that actually enumerates cooling-plan
    piping accessories), which would otherwise wrongly prune a sheet-STD value and
    surface a false STD-vs-STD conflict. Protecting STD does NOT weaken the
    constraint for any NON-STD value. None -> no STD protection (legacy
    behavior); keys upper-cased, values compared case-insensitively.
    """
    _std_norm = {k.upper(): str(v).strip().lower()
                 for k, v in (std_defaults or {}).items()}
    if ctx is None:
        ctx = _load_constraint_context(cursor, pub_id, family_id, series)

    # DEAN seal cascade (SealNumbering.xlsx): the series' Seal Reference sheet and
    # the selected Seal Type (+ other selected seal fields) decide which seal
    # options apply. Dean-only: only Dean callers pass std_defaults.
    if std_defaults is not None:
        from . import dean_seal as _dean_seal
        _dean_seal.filter_options(cursor, series, selections, allowable, std=std_defaults)

    label_to_sfo = ctx["label_to_sfo"]
    all_rows = ctx["feasible_rows"]
    motor_scope = ctx["motor_scope"]
    mc_fwd = ctx["mc_fwd"]
    mc_rev = ctx["mc_rev"]
    hp_to_rpm = ctx["hp_to_rpm"]

    import collections as _collections

    def _series_in_scope(scope: str) -> bool:
        s = (scope or "ALL_SERIES").strip().upper()
        if s == "ALL_SERIES":
            return True
        return series.upper() in s  # e.g. "5500_ONLY"

    _sel_norm = {k.upper(): str(v).strip().lower() for k, v in selections.items()}

    allowed_by = _collections.defaultdict(set)
    notallowed_by = _collections.defaultdict(set)
    # Per (table, target_field): the set of ALL target values the table mentions
    # anywhere (across every in-scope row), regardless of context match. This is
    # the target domain the table GOVERNS. An allow-list only restricts values
    # inside this governed domain - values a table never mentions are left
    # untouched. This distinguishes a full-domain allow-list (e.g. Alt Size x
    # Impeller Trim enumerates every trim per size, so unlisted trims are
    # excluded) from a DIRECTIONAL rule (e.g. Setting x Shaft Material lists only
    # wrapped-shaft materials to say "wrapped shafts only come in settings 1-4";
    # it must NOT wipe non-wrapped shaft materials it never names).
    governed_targets = _collections.defaultdict(set)

    for (tname, o1f, o1v, o2f, o2v, o3f, o3v, o4f, o4v, allowed_flag, scope) in all_rows:
        if not _series_in_scope(scope):
            continue
        legs = []
        ok = True
        for label, value in ((o1f, o1v), (o2f, o2v), (o3f, o3v), (o4f, o4v)):
            if not label:
                continue
            sfo = label_to_sfo.get(str(label).strip())
            if not sfo:
                ok = False
                break
            legs.append((sfo.upper(), str(value).strip().lower()))
        if not ok or len(legs) < 2:
            continue
        is_not_allowed = str(allowed_flag).strip().lower() == "not allowed"
        for ti in range(len(legs)):
            target_field, target_value = legs[ti]
            context = [legs[i] for i in range(len(legs)) if i != ti]
            # Every ALLOW row contributes its target value to the governed domain
            # for (table, target_field), whether or not the context matches now.
            if not is_not_allowed:
                governed_targets[(tname, target_field)].add(target_value)
            if all(_sel_norm.get(cf) == cv for cf, cv in context):
                key = (tname, target_field)
                if is_not_allowed:
                    notallowed_by[key].add(target_value)
                else:
                    allowed_by[key].add(target_value)

    _targets = set(allowed_by) | set(notallowed_by)
    for (tname, target_field) in _targets:
        if target_field not in allowable:
            continue
        allow_set = allowed_by.get((tname, target_field), set())
        deny_set = notallowed_by.get((tname, target_field), set())
        # The field's own authoritative STD value is always buildable and must
        # never be filtered out by a feasible-constraint table (see std_defaults
        # in the docstring). Non-STD values are filtered exactly as before.
        _std_v = _std_norm.get(target_field)
        if allow_set:
            # Restrict ONLY within the domain this table governs; a target value
            # the table never mentions is not constrained by this table.
            governed = governed_targets.get((tname, target_field), set())
            allowable[target_field] = [
                v for v in allowable[target_field]
                if str(v).strip().lower() == _std_v
                or ((str(v).strip().lower() not in governed
                     or str(v).strip().lower() in allow_set)
                    and str(v).strip().lower() not in deny_set)
            ]
        elif deny_set:
            allowable[target_field] = [
                v for v in allowable[target_field]
                if str(v).strip().lower() == _std_v
                or str(v).strip().lower() not in deny_set
            ]

    # DEAN NUMBERING COMBINATION ALLOW-LISTS. Each segment's enumerated-
    # combinations block (Wet End Numbering, Power Frame Numbering) is the
    # authoritative set of buildable option combinations for that segment. For
    # each UNSELECTED field in the segment, keep ONLY values that still have at
    # least one enumerated combination row consistent with the OTHER fields of
    # that segment already selected. This guarantees the configurator can never
    # reach a combination the workbook does not code (no '????' part number), and
    # it narrows dependent fields the way the sheet does (e.g. Casing Mounting =
    # 'Yoke Foot' drops once Pump Material = Ductile Iron; Coupling Guard narrows
    # once Coupling Type / Shaft Configuration are chosen). No-op for non-Dean
    # (combo_allowlists is empty), so Fybroc is unaffected. Fields are filtered
    # only WITHIN the same segment, so the two segments never cross-constrain.
    for _seg, al in (ctx.get("combo_allowlists") or {}).items():
        seg_fields = al["fields"]
        combo_rows = al["rows"]
        # PERF: only this segment's combo rows can constrain this segment's
        # fields, so skip the (potentially 50K+ row) scan entirely unless at
        # least one of this segment's fields is actually being filtered (present
        # in `allowable`). In the free-edit endpoint `allowable` holds a single
        # target field per call, so each call now scans at most ONE segment's
        # rows instead of all four. Pure short-circuit; does not change results.
        if not any(f in allowable for f in seg_fields):
            continue
        # Context = this segment's fields the user has already chosen (non-blank).
        sel_ctx = {
            f: _sel_norm[f] for f in seg_fields
            if f in _sel_norm and _sel_norm[f] != ""
        }
        # Rows consistent with every chosen field in this segment.
        matching = [
            row for row in combo_rows
            if all(row.get(f, "") == v for f, v in sel_ctx.items())
        ]
        # FAIL OPEN when the current context matches no coded combination: the
        # chosen context is already off the enumerated set (e.g. a deferred-
        # standard-fields power frame, or a value another constraint forced), so
        # narrowing the remaining fields to nothing would create a false dead end.
        # In that case we leave this segment's fields unconstrained (the config
        # simply won't resolve to a code until it's back on an enumerated combo).
        if not matching:
            continue
        # For each UNSELECTED segment field present in `allowable`, restrict to
        # the values that appear in at least one matching combination row - but
        # never prune a field to empty (fail open per-field too, so a single
        # off-sheet field can't dead-end the rest).
        for f in seg_fields:
            if f in sel_ctx or f not in allowable:
                continue
            reachable = {row.get(f, "") for row in matching}
            # A field's own authoritative STD value is always buildable and is
            # kept even if the currently-matching enumerated combinations do not
            # cover it (same STD-is-authoritative rule as the feasible filter: the
            # Pump Constraints STD matrix wins over a numbering-combination gap, so
            # the standard config never has its STD pruned to a conflict). Non-STD
            # values are still narrowed to the reachable combination set.
            _std_v = _std_norm.get(f)
            narrowed = [
                v for v in allowable[f]
                if str(v).strip().lower() in reachable
                or str(v).strip().lower() == _std_v
            ]
            if narrowed:
                allowable[f] = narrowed

    # MOTOR CONSTRAINT ENFORCEMENT (cfg.MotorConstraint - ALLOW-LISTs).
    # Uses the pre-indexed motor map (ctx) instead of per-call SQL.
    def _mc_allowed(dim1_field, dim1_value, dim2_field):
        if not motor_scope or dim1_value is None:
            return set()
        return set(mc_fwd.get((dim1_field, dim2_field), {})
                   .get(str(dim1_value).strip().lower(), set()))

    size_value = selections.get("ALT_SIZE")
    hp_sel = selections.get("MOTOR_HP")
    rpm_sel = selections.get("MOTOR_RPM")

    if size_value and "FRAME_SIZE" in allowable:
        frames = _mc_allowed("Alt_Size", size_value, "F_Frame_Size")
        if frames:
            allowable["FRAME_SIZE"] = [
                v for v in allowable["FRAME_SIZE"] if v.strip().lower() in frames
            ]

    if size_value:
        hprpm_for_size = _mc_allowed("Alt_Size", size_value, "F_MotorHpRpm")
        if hprpm_for_size:
            pairs = []
            for c in hprpm_for_size:
                if "-" in c:
                    hp_p, rpm_p = c.split("-", 1)
                    pairs.append((hp_p.strip(), rpm_p.strip()))
            allowed_hp = {hp for hp, _ in pairs}
            if allowed_hp and "MOTOR_HP" in allowable:
                allowable["MOTOR_HP"] = [
                    v for v in allowable["MOTOR_HP"]
                    if str(v).strip().lower() in allowed_hp
                ]
            if hp_sel is not None and "MOTOR_RPM" in allowable:
                hp_l = str(hp_sel).strip().lower()
                allowed_rpm = {rpm for hp, rpm in pairs if hp == hp_l}
                if allowed_rpm:
                    allowable["MOTOR_RPM"] = [
                        v for v in allowable["MOTOR_RPM"]
                        if str(v).strip().lower() in allowed_rpm
                    ]

    if hp_sel is not None and rpm_sel is not None and "FRAME_SIZE" in allowable:
        composite = f"{str(hp_sel).strip()}-{str(rpm_sel).strip()}".lower()
        # F_Frame_Size(dim1) x F_MotorHpRpm(dim2): frames whose allowed hprpm set
        # includes this composite -> reverse map dim2(composite) -> {dim1 frames}.
        frames_for_hprpm = set(
            mc_rev.get(("F_Frame_Size", "F_MotorHpRpm"), {}).get(composite, set())
        )
        if frames_for_hprpm:
            allowable["FRAME_SIZE"] = [
                v for v in allowable["FRAME_SIZE"]
                if v.strip().lower() in frames_for_hprpm
            ]

    # MOTOR Hp -> RPM (Combine Variables MotorHpRpm table).
    if "MOTOR_HP" in selections and "MOTOR_RPM" in allowable:
        hp_value = str(selections["MOTOR_HP"]).strip().lower()
        allowed_rpm_set = set(hp_to_rpm.get(hp_value, set()))
        if allowed_rpm_set:
            allowable["MOTOR_RPM"] = [
                v for v in allowable["MOTOR_RPM"]
                if str(v).strip().lower() in allowed_rpm_set
            ]

    return allowable


# ---------------------------------------------------------------------------
# Request/Response models
# ---------------------------------------------------------------------------

class ConfigurationDictionaryResponse(BaseModel):
    family: str
    publication_version: str
    publication_id: int
    cached: bool = False
    field_count: int
    fields: list[dict[str, Any]]


class EvaluateRequest(BaseModel):
    series: str
    selections: dict[str, str] = Field(default_factory=dict)


class FieldHierarchyState(BaseModel):
    field_code: str
    order: int
    status: str  # "selected" | "current" | "locked"


class EvaluateResponse(BaseModel):
    family: str
    series: str
    valid: bool
    allowable_options: dict[str, list[str]]
    # Field-code -> the STANDARD (STD) default option value for this series,
    # per Rev0.3 Selections. Additive; clients that ignore it are unaffected.
    # The configurator/UI should pre-select these when a field is unset.
    standard_defaults: dict[str, str] = Field(default_factory=dict)
    resolved_codes: dict[str, str | None]
    # Hierarchy enforcement (server is the authority):
    #  - ordered_fields: applicable fields in authoritative hierarchy order
    #  - hierarchy: per-field status (selected / current / locked)
    #  - current_field: the single next field the user may edit (or None if done)
    #  - effective_selections: selections after reset-on-upstream-change pruning
    #  - dropped_selections: selections removed because an upstream step changed
    ordered_fields: list[str] = Field(default_factory=list)
    # Presentation grouping for the UI (Dean only; empty for other families):
    # ordered [{group, fields:[...]}] over the applicable fields, per the
    # authoritative Dean Data Sheet hierarchy. Additive; flat clients ignore it.
    field_groups: list[dict[str, Any]] = Field(default_factory=list)
    hierarchy: list[FieldHierarchyState] = Field(default_factory=list)
    current_field: str | None = None
    effective_selections: dict[str, str] = Field(default_factory=dict)
    dropped_selections: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ValidateRequest(BaseModel):
    series: str
    selections: dict[str, str]


class ValidateResponse(BaseModel):
    family: str
    series: str
    valid: bool
    violations: list[dict[str, str]] = Field(default_factory=list)


class FreeConfigRequest(BaseModel):
    """Request for the free-edit /configurations/resolve-state endpoint.

    - series: the pump series (required).
    - selections: current field selections. When empty, the endpoint seeds the
      STANDARD (STD) value for every configurable field for the series.
    - changed_field: the field the user just changed (optional). Informational -
      the re-resolution is invalidation-based and does NOT depend on it, but it
      lets the endpoint prefer keeping the just-changed field and re-resolve
      everything else around it.
    """
    series: str
    selections: dict[str, str] = Field(default_factory=dict)
    changed_field: str | None = None


class FreeConfigResponse(BaseModel):
    """Response for the free-edit /configurations/resolve-state endpoint.

    Unlike EvaluateResponse (linear-walk, one current field), this exposes a
    COMPLETE configuration: every configurable field has a value (STD-seeded)
    and its own constraint-correct allowable option list computed against every
    OTHER selection (omni-directional). Upstream corrections are non-destructive:
    still-valid selections are kept; only invalidated fields are re-resolved
    (auto-reset to STD when STD is valid, else dropped) and reported.
    """
    family: str
    series: str
    valid: bool
    # Final selection value for every configurable field (STD-seeded / kept /
    # reset / minus any dropped field).
    selections: dict[str, str] = Field(default_factory=dict)
    # Per-field constraint-correct allowable options, computed for EVERY field
    # given all the OTHER current selections (omni-directional, not top-down).
    allowable_options: dict[str, list[str]] = Field(default_factory=dict)
    # Field-code -> STANDARD default option value for this series (all fields).
    standard_defaults: dict[str, str] = Field(default_factory=dict)
    # Fields whose incoming value was invalidated by another selection and was
    # AUTO-RESET to the STD value (field_code -> new STD value). Only used for
    # fields dropped by conditional-applicability (see below); user-made
    # selections are NEVER silently reset - they are reported in `conflicts`.
    reset_fields: dict[str, str] = Field(default_factory=dict)
    # Fields removed because they no longer APPLY to the configuration (e.g.
    # WETTED_HARDWARE_SELECTION when the wetted-hardware mode is not custom).
    # This is applicability, not incompatibility - distinct from `conflicts`.
    dropped_fields: list[str] = Field(default_factory=list)
    # Non-destructive conflict report. When a selection the user made is not
    # compatible with the other current selections, its value is KEPT (never
    # silently changed) and a conflict entry is emitted so the UI can flag the
    # field and recommend valid alternatives. Each entry:
    #   { "field": <field_code>,
    #     "value": <the kept, incompatible value>,
    #     "conflicts_with": [<other field codes that make it invalid>],
    #     "recommended": [<up to N compatible option values for this field
    #                      given the OTHER selections>] }
    conflicts: list[dict] = Field(default_factory=list)
    # Fields applicable in authoritative hierarchy order (for stable UI layout).
    ordered_fields: list[str] = Field(default_factory=list)
    # Authoritative presentation grouping (Dean only): ordered list of
    # {group, fields:[...]} so the UI can render group headers. Empty for
    # families without a defined grouping (e.g. Fybroc).
    field_groups: list[dict[str, Any]] = Field(default_factory=list)
    # Identifier (PN segment) code for each final selection.
    resolved_codes: dict[str, str | None] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class ResolveRequest(BaseModel):
    series: str
    selections: dict[str, str]
    segment_codes: dict[str, str] = Field(default_factory=dict)
    requested_by: str | None = None


class ResolveResponse(BaseModel):
    family: str
    part_number: str
    sku: str
    configuration_signature: str
    existing_configuration: bool
    configured_product_id: int | None = None


class SkuLookupResponse(BaseModel):
    """Result of a SKU lookup against cfg.ConfiguredProduct: the stored product
    identity plus the exact configured field values it was built from. Lets the
    UI show "what is this pump" and optionally load it as a starting config.
    Family-agnostic (works for Dean and Fybroc)."""
    found: bool
    sku: str
    family: str | None = None
    series: str | None = None
    part_number: str | None = None
    configuration_signature: str | None = None
    configured_product_id: int | None = None
    created_at: str | None = None
    # The stored configured field values (field_code -> value), parsed from the
    # product's CanonicalConfiguration. Normalized to a flat {field: value} map
    # regardless of the stored JSON shape.
    selections: dict[str, str] = Field(default_factory=dict)
    # Authoritative presentation grouping for the family (Dean only; [] for
    # Fybroc) so the UI can render the lookup result in the same sectioned
    # layout as the configurator.
    field_groups: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router_v2.get(
    "/families/{family}/configuration-dictionary",
    response_model=ConfigurationDictionaryResponse,
)
async def get_configuration_dictionary(family: str, request: Request):
    """
    Returns the complete configuration dictionary for a pump family.
    Cached in-memory — same publication serves identical responses.
    """
    conn_str = _get_conn_str(request)
    pub_id, pub_version = _get_active_publication(conn_str)

    cache_key = f"dict:{family}:{pub_id}"
    cached = _cache.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        return cached

    # Build from SQL
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        cursor = conn.cursor()
        family_id = cursor.execute(
            "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode = ?",
            family.upper(),
        ).fetchone()
        if family_id is None:
            raise RuntimeError(f"Family {family} not found")
        family_id = family_id[0]

        # Get all fields + options grouped by series, SCOPED TO THIS FAMILY.
        # SeriesFieldOption is a shared table holding BOTH families' rows under
        # the same active publication; without the PumpFamilyId filter the
        # dictionary (and therefore the UI series dropdown) leaks the other
        # family's series (e.g. Dean showing Fybroc series and vice-versa).
        rows = cursor.execute(
            "SELECT FieldCode, SeriesCode, OptionValue "
            "FROM cfg.SeriesFieldOption "
            "WHERE MetadataPublicationId = ? AND PumpFamilyId = ? "
            "ORDER BY FieldCode, SeriesCode, OptionValue",
            pub_id, family_id,
        ).fetchall()

        fields_map: dict[str, dict[str, list[str]]] = {}
        for field_code, series_code, option_value in rows:
            fields_map.setdefault(field_code, {}).setdefault(series_code, []).append(option_value)

        fields = [
            {"field_code": fc, "series_options": so}
            for fc, so in sorted(fields_map.items())
        ]

        response = ConfigurationDictionaryResponse(
            family=family.upper(),
            publication_version=pub_version,
            publication_id=pub_id,
            cached=False,
            field_count=len(fields),
            fields=fields,
        )

        # Cache the response
        _cache.set(cache_key, response.model_dump())
        return response
    finally:
        conn.close()


@router_v2.post(
    "/families/{family}/configurations/evaluate",
    response_model=EvaluateResponse,
)
async def evaluate_configuration(family: str, body: EvaluateRequest, request: Request):
    """
    Evaluate a configuration state: given the current selections, return
    ONLY the allowable options for every remaining field.

    This is the primary interaction endpoint for both Excel and React:
    
    EXCEL FLOW:
      1. User changes a cell (e.g., selects Series = 1500)
      2. VBA collects all current cell values as selections dict
      3. VBA calls POST /evaluate with {series, selections}
      4. Response contains allowable_options for every unfilled field
      5. VBA writes allowable options into data-validation lists for remaining cells
    
    REACT FLOW:
      1. User selects a value from a dropdown (e.g., Series = 1500)
      2. React collects current form state as selections dict
      3. React calls POST /evaluate with {series, selections}
      4. Response contains allowable_options for every unfilled dropdown
      5. React re-renders remaining dropdowns with only valid choices
    
    BOTH CLIENTS GET IDENTICAL RESPONSES. The API is client-agnostic.
    
    Constraint enforcement:
      - Only options valid for the selected series are returned
      - If a selection constrains another field (via FieldOptionDependency),
        the constrained field's options are filtered accordingly
      - Fields already selected are excluded from allowable_options
      - resolved_codes maps each selection to its Part Number segment code
    
    NOT cached (input-dependent).
    """
    conn_str = _get_conn_str(request)

    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        # Reuse this connection for the publication lookup (no second handshake).
        pub_id, _ = _get_active_publication(conn_str, conn)
        cursor = conn.cursor()
        family_upper = family.upper()

        family_row = cursor.execute(
            "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode = ?",
            family_upper,
        ).fetchone()
        if family_row is None:
            raise RuntimeError(f"Family {family} not found")
        family_id = family_row[0]

        # Get ALL options for this series, scoped to the selected size when one is
        # chosen (Dean options are per (series, size); Fybroc rows are SizeCode
        # NULL and therefore unaffected by the size clause).
        _size = _selected_size(body.selections)
        _size_sql, _size_params = _size_option_clause(_size)
        rows = cursor.execute(
            "SELECT FieldCode, OptionValue, IsStandard FROM cfg.SeriesFieldOption "
            "WHERE MetadataPublicationId = ? AND SeriesCode = ?" + _size_sql +
            " ORDER BY FieldCode, OptionValue",
            pub_id, body.series, *_size_params,
        ).fetchall()

        if not rows:
            # No options found — family may not have metadata loaded
            return EvaluateResponse(
                family=family_upper,
                series=body.series,
                valid=False,
                allowable_options={},
                standard_defaults={},
                resolved_codes={},
                errors=[f"No configuration options found for {family_upper} series {body.series}. Metadata may not be loaded for this family."],
            )

        all_options: dict[str, list[str]] = {}
        # Field-code -> STANDARD (STD) default option value for this series.
        standard_defaults: dict[str, str] = {}
        _seen_opt: set[tuple[str, str]] = set()
        for field_code, option_value, is_standard in rows:
            # De-duplicate values: when no size is selected the query unions every
            # size's rows for the series, so the same option value can repeat.
            if (field_code, option_value) not in _seen_opt:
                _seen_opt.add((field_code, option_value))
                all_options.setdefault(field_code, []).append(option_value)
            if is_standard:
                standard_defaults[field_code] = option_value

        # Present numeric-valued fields (MOTOR_HP, etc.) in ascending numeric
        # order rather than the SQL string order (which mixes 1, 1.5, 10, 100,
        # 15, 2, ...). Value data is unchanged - this is presentation ordering.
        for field_code in all_options:
            all_options[field_code] = _sort_field_options(
                field_code, all_options[field_code]
            )

        # HIERARCHY ENFORCEMENT (server is the authority).
        # Applicable fields for this series, in authoritative hierarchy order
        # (family-aware: Dean uses the Smart-Number order, Fybroc its own).
        ordered_fields = _order_fields(all_options.keys(), family_upper)
        # CONDITIONAL FIELD APPLICABILITY (Rev0.3 dependent fields).
        # Some fields apply only when a controlling field holds a specific value.
        # WETTED_HARDWARE_SELECTION applies ONLY when WETTED_HARDWARE ==
        # "select material". When WETTED_HARDWARE == "match shaft material" the
        # wetted hardware inherits the already-chosen Shaft Material, so there is
        # no separate material to pick - the selection field must be SKIPPED (not
        # shown as an empty dead-end step). Removing it from ordered_fields drops
        # it from the required-step walk, current-field computation, pruning, and
        # the returned field set. If WETTED_HARDWARE is not yet chosen we leave
        # the selection field in place (hierarchy gating hides it until then).
        _sel_upper_raw = {k.upper(): str(v).strip().lower()
                          for k, v in body.selections.items()}
        _wh = _sel_upper_raw.get("WETTED_HARDWARE")
        if _wh is not None and _wh != "select material":
            ordered_fields = [fc for fc in ordered_fields
                              if fc != "WETTED_HARDWARE_SELECTION"]
            all_options.pop("WETTED_HARDWARE_SELECTION", None)
        # Dean PUMP_CONFIGURATION gating (macro-authoritative): drop the
        # Baseplate/Coupling/Motor fields the chosen bundle excludes, so they are
        # neither shown nor priced. Dean-only (no-op when PUMP_CONFIGURATION unset
        # or non-Dean), so Fybroc applicability is unchanged.
        _pc_excluded = _dean_pump_config_excluded_fields(body.selections)
        if _pc_excluded:
            ordered_fields = [fc for fc in ordered_fields
                              if fc.upper() not in _pc_excluded]
            for _fc in _pc_excluded:
                all_options.pop(_fc, None)
        # Reset-on-upstream-change: keep only the contiguous completed prefix of
        # selections. Any selection after the first incomplete step is dropped,
        # so changing/clearing an earlier step forces re-progression and never
        # skips ahead. Constraint enforcement then runs on the effective set.
        effective_selections, dropped = _prune_to_prefix(ordered_fields, body.selections)
        selected_upper = set(effective_selections)
        # The current step = first applicable field not yet selected.
        current_field = next(
            (fc for fc in ordered_fields if fc not in selected_upper),
            None,
        )

        # Filter out fields already selected — return only what's still chooseable
        allowable = {
            fc: opts for fc, opts in all_options.items()
            if fc.upper() not in selected_upper
        }

        # FEASIBLE-CONSTRAINT ENFORCEMENT (Rev0.3 Feasible Constraints sheet).
        # cfg.FeasibleConstraint holds "Not Allowed" combinations across 2 or 3
        # fields (e.g. Alt Size + Non Sparking Coupling Guard; Casing Drains
        # Supplied + VR-1V Pump Material; Alt Size + Pump Material + Length).
        # A row's fields are its "legs". Rule: if EVERY leg except one is already
        # selected and matches (case-insensitive, exact), the remaining leg's
        # value is illegal in that context and is removed from its allowable
        # options. This handles pairs BIDIRECTIONALLY (either field selected
        # first blocks the other) and TRIPLES (two selected -> filter the third),
        # and it makes invalid options fail closed. cfg.ConstraintFieldMap bridges
        # the constraint field LABELS to SFO FieldCodes.
        #
        # Series scoping: SeriesApplicability is 'ALL_SERIES' or a series-scoped
        # marker (e.g. '5500_ONLY'). A scoped row applies only when the requested
        # series matches.

        # The tables come in three shapes and this logic handles all three,
        # data-driven, per table + per selected context:
        #   NOT-ALLOWED (e.g. Alt Size x Coupling Guard): remove the listed
        #       target values.
        #   ALLOW-LIST  (e.g. Alt Size x Impeller Trim): only the listed target
        #       values are valid for that context -> keep ONLY those.
        #   MIXED       (e.g. Wetted Hardware x Selection): keep the Allowed set
        #       and drop the Not-Allowed set.
        # For a given constraint table, a given target field, and a given fully-
        # selected+matched context, we collect that context's Allowed and
        # Not-Allowed target values. If there is at least one Allowed row, the
        # target is restricted to (Allowed - NotAllowed); otherwise the
        # Not-Allowed values are removed. When the current context has NO rows in
        # a table, that table does not constrain the target (no filtering), so
        # unrelated sizes are never blanked.

        # FEASIBLE + MOTOR + COMBINE constraint enforcement (single authoritative
        # implementation, shared with /configurations/resolve-state). Filters the
        # unselected fields' options in `allowable` given the effective (pruned)
        # selections. See _apply_constraints for the full data-driven semantics
        # (feasible allow/deny per table, motor allow-lists, HP->RPM pairs).
        # STD protection is DEAN-ONLY: it guards against the Dean Codependencies-
        # vs-Pump-Constraints vocabulary mismatch pruning a sheet-STD value. Fybroc
        # has no such mismatch and its constraints may legitimately prune a field's
        # default in context (e.g. CT20 MotorControl x ShaftGrounding), so Fybroc
        # passes std_defaults=None -> byte-for-byte unchanged behavior.
        _apply_constraints(
            cursor, pub_id, family_id, body.series, effective_selections, allowable,
            std_defaults=(standard_defaults if family_upper == "DEAN" else None),
        )

        # Resolve identifier codes for the effective (pruned) selections.
        resolved = {}
        for field, value in effective_selections.items():
            code_row = cursor.execute(
                "SELECT cfg.fn_LookupIdentifierCode(?, ?, ?, ?)",
                pub_id, family_id, field.upper(), value,
            ).fetchone()
            resolved[field] = code_row[0] if code_row and code_row[0] else None

        # Expose STD default only for the CURRENT field (the one the user may
        # edit now) where the default survived constraint filtering. Downstream
        # fields are locked, so their defaults are not surfaced yet.
        exposed_defaults = {}
        if current_field and current_field in allowable:
            dv = standard_defaults.get(current_field)
            if dv and dv in allowable[current_field]:
                exposed_defaults[current_field] = dv

        # Build per-field hierarchy status:
        #   selected -> already chosen (in the effective/pruned prefix)
        #   current  -> the single next field the user may edit
        #   locked   -> a later field, gated until its predecessors are chosen
        hierarchy_state: list[FieldHierarchyState] = []
        for i, fc in enumerate(ordered_fields):
            if fc in selected_upper:
                status = "selected"
            elif fc == current_field:
                status = "current"
            else:
                status = "locked"
            hierarchy_state.append(
                FieldHierarchyState(field_code=fc, order=i, status=status)
            )

        return EvaluateResponse(
            family=family_upper,
            series=body.series,
            valid=True,
            allowable_options=allowable,
            standard_defaults=exposed_defaults,
            resolved_codes=resolved,
            ordered_fields=ordered_fields,
            field_groups=_field_groups_payload(
                ordered_fields, family_upper, body.selections),
            hierarchy=hierarchy_state,
            current_field=current_field,
            effective_selections=effective_selections,
            dropped_selections=sorted(dropped),
        )
    finally:
        conn.close()


@router_v2.post(
    "/families/{family}/configurations/resolve-state",
    response_model=FreeConfigResponse,
)
async def resolve_configuration_state(
    family: str, body: FreeConfigRequest, request: Request
):
    """
    FREE-EDIT configuration state (omni-directional, non-destructive).

    Unlike /configurations/evaluate (a strict top-down linear walk with a single
    "current" field and blanket prefix pruning), this endpoint powers a UI where
    EVERY configurable field is an editable dropdown at all times:

      (a) STD auto-populate: when `selections` is empty, every configurable field
          for the series is seeded with its STANDARD (STD) value, producing a
          complete, valid starting configuration.

      (b) Omni-directional allowable options: for EACH field, the allowable
          option list is computed against every OTHER current selection (not just
          upstream ones). This means a downstream selection can legitimately
          narrow an upstream field's options, and an upstream field can still be
          corrected after downstream picks - as long as the correction agrees
          with the authoritative constraints given everything else selected.

      (c) Non-destructive re-resolution: still-valid selections are ALWAYS kept.
          Only fields whose value is invalidated by the current combination are
          re-resolved - auto-reset to the STD value when STD is valid, otherwise
          dropped. Both are reported (reset_fields / dropped_fields). The loop
          iterates to a fixpoint because one reset can change what is valid for
          another field.

    The authoritative constraint filter (_apply_constraints: feasible + motor +
    combine HP->RPM) is the SAME one /evaluate uses, so this endpoint can never
    admit a combination the linear walk would reject.

    NOT cached (input-dependent). The existing /evaluate endpoint is unchanged.
    """
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        pub_id, _ = _get_active_publication(conn_str, conn)
        cursor = conn.cursor()
        family_upper = family.upper()

        family_row = cursor.execute(
            "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode = ?",
            family_upper,
        ).fetchone()
        if family_row is None:
            raise RuntimeError(f"Family {family} not found")
        family_id = family_row[0]

        # Size-scoped option projection (Dean per (series, size); Fybroc SizeCode
        # NULL -> unaffected). Before a size is chosen, the series union is shown.
        _size = _selected_size(body.selections)
        _size_sql, _size_params = _size_option_clause(_size)
        rows = cursor.execute(
            "SELECT FieldCode, OptionValue, IsStandard FROM cfg.SeriesFieldOption "
            "WHERE MetadataPublicationId = ? AND SeriesCode = ?" + _size_sql +
            " ORDER BY FieldCode, OptionValue",
            pub_id, body.series, *_size_params,
        ).fetchall()

        if not rows:
            return FreeConfigResponse(
                family=family_upper,
                series=body.series,
                valid=False,
                errors=[
                    f"No configuration options found for {family_upper} series "
                    f"{body.series}. Metadata may not be loaded for this family."
                ],
            )

        # Base option catalog + STD defaults for the series.
        all_options: dict[str, list[str]] = {}
        standard_defaults: dict[str, str] = {}
        _seen_opt: set[tuple[str, str]] = set()
        for field_code, option_value, is_standard in rows:
            # De-duplicate: the no-size series union can repeat a value across
            # sizes. Keep one entry per (field, value).
            if (field_code, option_value) not in _seen_opt:
                _seen_opt.add((field_code, option_value))
                all_options.setdefault(field_code, []).append(option_value)
            if is_standard:
                standard_defaults[field_code] = option_value
        for field_code in all_options:
            all_options[field_code] = _sort_field_options(
                field_code, all_options[field_code]
            )

        # DEAN SIZE field injection. Unlike Fybroc (whose size is the ALT_SIZE
        # SeriesFieldOption), Dean does NOT store size as a SeriesFieldOption -
        # the authoritative valid sizes per series live in cfg.PumpModelReference
        # (Series+Size -> BaseIdentifier). So the Dean SIZE selector would never
        # appear from the SeriesFieldOption read alone. Inject it here as a real
        # selectable field (options = the series' PumpModelReference sizes) so the
        # user can pick a size after choosing a series; the chosen SIZE then scopes
        # the size-dependent options via _selected_size (already honored below).
        # Dean-only: no-op for Fybroc (its size is ALT_SIZE, already present).
        if family_upper == "DEAN" and "SIZE" not in all_options and "ALT_SIZE" not in all_options:
            dean_sizes = _dean_series_sizes(cursor, body.series)
            if dean_sizes:
                all_options["SIZE"] = dean_sizes
                standard_defaults["SIZE"] = dean_sizes[0]

        # Normalize incoming selections onto known field codes (upper-cased keys,
        # keep only fields that exist for this series). SERIES pseudo-field is
        # not a configurable option field, so it is ignored here.
        incoming = {
            k.upper(): v
            for k, v in body.selections.items()
            if k.upper() in all_options
        }

        # Load the constant constraint data ONCE for this request (constant per
        # pub/family/series) and reuse it everywhere below: the STD combo
        # auto-adjust AND every per-field filter. Loaded here (before the seed
        # block) so the Dean seed's auto-adjust doesn't trigger a second ~2s load
        # of the 100K+ combo rows. Behavior unchanged; this is purely to load once.
        constraint_ctx = _load_constraint_context(
            cursor, pub_id, family_id, body.series
        )

        # (a) STD seed when nothing selected: start every field at its STD.
        std_combo_adjusted: dict[str, str] = {}
        if not incoming:
            selections = {
                fc: standard_defaults[fc]
                for fc in all_options
                if fc in standard_defaults
            }
            # STD COMBINATION AUTO-ADJUST (Dean). The Pump Constraints STD markers
            # can seed a WET-END or POWER-FRAME combination the numbering sheet
            # does not code (e.g. RA3146 seeds Casing Mounting='Yoke Foot' with
            # Ductile Iron, which the sheet only codes with stainless). Since each
            # segment's combinations block is the allow-list, such an STD is not a
            # buildable combo. When that happens, snap the seeded fields to the
            # NEAREST coded combination (keeping the anchoring value + as many
            # seeded values as possible), so a freshly-seeded config is always
            # numberable. Changed fields are reported in reset_fields. Dean-only.
            if family_upper == "DEAN":
                std_combo_adjusted = _dean_std_combo_autoadjust(
                    cursor, pub_id, family_id, body.series, selections,
                    ctx=constraint_ctx,
                )
                # Seal STD seeds that are not one permutation on the series' Seal
                # Reference sheet are dropped (never seed an unbuildable seal).
                from . import dean_seal as _dean_seal
                std_combo_adjusted.update(
                    _dean_seal.prune_seed(cursor, body.series, selections))
        else:
            selections = dict(incoming)

        # DERIVE the SETTING/LENGTH mode from what the user just changed.
        # SETTING/LENGTH is a mode pseudo-field: "standard setting" gates the
        # SETTING field (ConstraintTable23), "custom length" gates the LENGTH
        # field (ConstraintTable22) - the two are mutually exclusive. Rather than
        # make the user flip the mode by hand (which otherwise surfaces as a
        # confusing conflict), we set it automatically: choosing a LENGTH implies
        # custom-length mode; choosing a SETTING implies standard-setting mode.
        # The now-inapplicable sibling is then dropped by _applicable_fields.
        _changed_fc = body.changed_field.upper() if body.changed_field else None
        if "SETTING/LENGTH" in all_options:
            def _has(fc):
                v = selections.get(fc)
                return v is not None and str(v).strip() != ""
            if _changed_fc == "LENGTH" and _has("LENGTH"):
                selections["SETTING/LENGTH"] = "custom length"
                selections.pop("SETTING", None)
            elif _changed_fc == "SETTING" and _has("SETTING"):
                selections["SETTING/LENGTH"] = "standard setting"
                selections.pop("LENGTH", None)
            elif _changed_fc == "SETTING/LENGTH":
                # User set the mode directly: clear the sibling that no longer applies.
                mode = str(selections.get("SETTING/LENGTH", "")).strip().lower()
                if mode == "custom length":
                    selections.pop("SETTING", None)
                elif mode == "standard setting":
                    selections.pop("LENGTH", None)

        def _applicable_fields(sel: dict[str, str]) -> list[str]:
            """Fields applicable in hierarchy order, honoring conditional
            applicability:
              - WETTED_HARDWARE_SELECTION applies ONLY when WETTED_HARDWARE ==
                'select material'.
              - SETTING/LENGTH mode gates the LENGTH vs SETTING pair: in
                'custom length' mode only LENGTH applies; in 'standard setting'
                mode only SETTING applies (the other is not shown).
              - TAILPIPE_LENGTH applies ONLY when TAILPIPE_OPTION ==
                'supplied by fybroc' (Rev0.4 ConstraintTable24: every allowed
                (Tailpipe Option, Tailpipe Length) row is 'Supplied by Fybroc';
                if the tailpipe is not supplied there is no length to pick, so
                the field is not applicable - not merely unconstrained)."""
            fields = _order_fields(all_options.keys(), family_upper)
            wh = sel.get("WETTED_HARDWARE")
            if wh is not None and str(wh).strip().lower() != "select material":
                fields = [fc for fc in fields if fc != "WETTED_HARDWARE_SELECTION"]
            tp = sel.get("TAILPIPE_OPTION")
            if tp is not None and str(tp).strip().lower() != "supplied by fybroc":
                fields = [fc for fc in fields if fc != "TAILPIPE_LENGTH"]
            mode = str(sel.get("SETTING/LENGTH", "")).strip().lower()
            if mode == "custom length":
                fields = [fc for fc in fields if fc != "SETTING"]
            elif mode == "standard setting":
                fields = [fc for fc in fields if fc != "LENGTH"]
            # Dean PUMP_CONFIGURATION gating (macro-authoritative): drop the
            # Baseplate/Coupling/Motor fields the chosen bundle excludes.
            excluded = _dean_pump_config_excluded_fields(sel)
            if excluded:
                fields = [fc for fc in fields if fc.upper() not in excluded]
            return fields

        # (constraint_ctx was loaded once above, before the STD seed, and is
        # reused by every per-field filter below.)

        def _allowable_for(target: str, sel: dict[str, str]) -> list[str]:
            """Constraint-correct options for `target` given every OTHER
            selection as context (omni-directional)."""
            context = {k: v for k, v in sel.items() if k != target}
            box = {target: list(all_options.get(target, []))}
            # STD protection is DEAN-ONLY (see /evaluate note): Fybroc passes
            # std_defaults=None so its constraint behavior is byte-for-byte
            # unchanged; only Dean guards its sheet-STD values from the
            # Codependencies-vocabulary-mismatch pruning.
            _apply_constraints(
                cursor, pub_id, family_id, body.series, context, box,
                ctx=constraint_ctx,
                std_defaults=(standard_defaults if family_upper == "DEAN" else None),
            )
            return box.get(target, [])

        def _norm(v):
            return str(v).strip().lower()

        def _conflicting_context_fields(target: str, sel: dict[str, str]) -> list[str]:
            """Which OTHER selected fields actually participate in making
            `target`'s current value incompatible. We test each other selected
            field in isolation: if removing it from the context makes target's
            value valid again, that field is (part of) the conflict. This gives
            the user a precise "conflicts with X, Y" explanation."""
            cur = sel.get(target)
            if cur is None:
                return []
            culprits = []
            others = [k for k in sel if k != target]
            for k in others:
                reduced = {kk: vv for kk, vv in sel.items() if kk != k and kk != target}
                allowed_without = _allowable_for(target, {**reduced, target: cur})
                if any(_norm(cur) == _norm(a) for a in allowed_without):
                    # Dropping k restores validity -> k participates in the conflict.
                    culprits.append(k)
            return culprits

        reset_fields: dict[str, str] = {}
        dropped_fields: set[str] = set()

        # Seed-time combination auto-adjust (Dean): report any wet-end / power-
        # frame fields the STD seed snapped to a coded combination so the UI flags
        # what changed.
        for _f, _v in std_combo_adjusted.items():
            if _v == "":
                dropped_fields.add(_f)
            else:
                reset_fields[_f] = _v

        # (c) NON-DESTRUCTIVE re-resolution. The user's explicit selections are
        # NEVER silently changed. We only:
        #   1. Drop fields that no longer APPLY (conditional applicability, e.g.
        #      WETTED_HARDWARE_SELECTION when the wetted-hardware mode is not
        #      custom) - this is applicability, not incompatibility.
        #   2. Detect INCOMPATIBLE selections (a value not allowed given the other
        #      current selections), KEEP the value, and report a conflict with the
        #      fields it clashes with plus recommended compatible options. The UI
        #      surfaces this so the user can correct it deliberately - instead of
        #      the config silently resetting their upstream choices.
        # Dean MOTOR: a Pump Configuration that includes a motor always has the
        # motor included - Motor is auto-selected 'Included' (reported in
        # reset_fields) whenever the chosen bundle includes MOTOR and Motor is
        # unset. Bundles without a motor drop the motor fields via applicability.
        if family_upper == "DEAN":
            _pc = str(selections.get("PUMP_CONFIGURATION") or "").strip().lower()
            if ("MOTOR" in DEAN_PUMP_CONFIG_INCLUDES.get(_pc, set())
                    and not str(selections.get("MOTOR") or "").strip()
                    and "Included" in (all_options.get("MOTOR") or [])):
                selections["MOTOR"] = "Included"
                reset_fields["MOTOR"] = "Included"

        applicable = set(_applicable_fields(selections))
        for fc in list(selections):
            if fc not in applicable:
                del selections[fc]
                dropped_fields.add(fc)

        # Dean seal: a seal field still holding its Pump Constraints STD default that
        # no longer fits the chosen Seal Configuration / Seal Type (or a changed seal
        # field) is CLEARED and reported in dropped_fields - it was a default, not a
        # user choice, so it is not surfaced as a conflict.
        if family_upper == "DEAN":
            from . import dean_seal as _dean_seal
            for _sf in _dean_seal.stale_defaults(cursor, body.series, selections,
                                                 standard_defaults):
                selections.pop(_sf, None)
                dropped_fields.add(_sf)

        conflicts: list[dict] = []
        for fc in list(selections):
            allowed = _allowable_for(fc, selections)
            cur_val = selections[fc]
            if any(_norm(cur_val) == _norm(a) for a in allowed):
                continue  # compatible - keep as-is
            # Incompatible: keep the value, report the conflict + recommendations.
            culprits = _conflicting_context_fields(fc, selections)
            conflicts.append({
                "field": fc,
                "value": cur_val,
                "conflicts_with": culprits,
                "recommended": allowed[:12],
            })

        # Applicable field order for the (unchanged) selections.
        ordered_fields = _applicable_fields(selections)

        # Per-field allowable options for ALL applicable fields (omni-directional).
        # For a field in conflict we still surface its current (kept) value as a
        # selectable option so the UI shows it as chosen, alongside the compatible
        # recommendations - the value is flagged via `conflicts`, not hidden.
        conflict_fields = {c["field"] for c in conflicts}
        allowable_options = {}
        for fc in ordered_fields:
            allowed = _allowable_for(fc, selections)
            if fc in conflict_fields and fc in selections:
                cur = selections[fc]
                if not any(_norm(cur) == _norm(a) for a in allowed):
                    allowed = [cur] + allowed
            allowable_options[fc] = allowed

        # STD defaults limited to applicable fields (so the UI can offer a reset).
        std_out = {
            fc: standard_defaults[fc]
            for fc in ordered_fields
            if fc in standard_defaults
        }

        # Resolve identifier (PN segment) codes for the final selections.
        resolved = {}
        for field, value in selections.items():
            code_row = cursor.execute(
                "SELECT cfg.fn_LookupIdentifierCode(?, ?, ?, ?)",
                pub_id, family_id, field.upper(), value,
            ).fetchone()
            resolved[field] = code_row[0] if code_row and code_row[0] else None

        return FreeConfigResponse(
            family=family_upper,
            series=body.series,
            # The response is always a usable state to render; conflicts are
            # reported in `conflicts` (not via valid=False, which the UI treats
            # as a hard error). The config simply isn't resolvable to a PN until
            # the user clears the conflicts.
            valid=True,
            selections=selections,
            allowable_options=allowable_options,
            standard_defaults=std_out,
            reset_fields=reset_fields,
            dropped_fields=sorted(dropped_fields),
            conflicts=conflicts,
            ordered_fields=ordered_fields,
            field_groups=_field_groups_payload(
                ordered_fields, family_upper, selections),
            resolved_codes=resolved,
        )
    finally:
        conn.close()


@router_v2.get(
    "/configured-products/by-sku/{sku}",
    response_model=SkuLookupResponse,
)
async def lookup_configured_product_by_sku(sku: str, request: Request):
    """
    SKU LOOKUP (family-agnostic). Given a SKU, return the stored configured
    product's identity (family, series, part number, signature) and the EXACT
    configured field values it was built from, parsed from the product's
    CanonicalConfiguration.

    This is a read-only lookup against cfg.ConfiguredProduct (SKUCode is UNIQUE),
    so it reflects a configuration that was actually resolved/persisted - letting
    the UI show "what is this pump" and optionally load it as the starting point
    for a new configuration/quote. NOT cached (input-dependent).
    """
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        cursor = conn.cursor()
        sku_norm = (sku or "").strip()
        row = cursor.execute(
            "SELECT pf.FamilyCode, ps.SeriesCode, cp.PartNumber, cp.SKUCode, "
            "       cp.ConfigurationSignature, cp.ConfiguredProductId, "
            "       cp.CanonicalConfiguration, cp.CreatedAt "
            "FROM cfg.ConfiguredProduct cp "
            "JOIN cfg.PumpFamily pf ON pf.PumpFamilyId = cp.PumpFamilyId "
            "LEFT JOIN cfg.PumpSeries ps ON ps.PumpSeriesId = cp.PumpSeriesId "
            "WHERE cp.SKUCode = ?",
            sku_norm,
        ).fetchone()

        if row is None:
            return SkuLookupResponse(
                found=False,
                sku=sku_norm,
                errors=[f"No configured product found for SKU '{sku_norm}'."],
            )

        family_code = row[0]
        series_code = row[1]
        part_number = row[2]
        sku_code = row[3]
        signature = row[4]
        cp_id = row[5]
        canonical_raw = row[6] or "{}"
        created_at = row[7]

        # Parse the stored configuration into a flat {FIELD: value} map. It is
        # normally a JSON object; tolerate the array-of-pairs shape just in case.
        selections: dict[str, str] = {}
        try:
            parsed = json.loads(canonical_raw)
            if isinstance(parsed, dict):
                selections = {
                    str(k).upper(): ("" if v is None else str(v))
                    for k, v in parsed.items()
                }
            elif isinstance(parsed, list):
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    fc = item.get("fieldCode") or item.get("field") or item.get("f")
                    val = (item.get("value") if "value" in item
                           else item.get("optionCode") or item.get("v"))
                    if fc is not None:
                        selections[str(fc).upper()] = "" if val is None else str(val)
        except (ValueError, TypeError):
            return SkuLookupResponse(
                found=True, sku=sku_code, family=family_code,
                series=series_code, part_number=part_number,
                configuration_signature=signature, configured_product_id=cp_id,
                errors=["Stored configuration could not be parsed as JSON."],
            )

        # Derive series when the product row didn't carry one (series is often
        # stored only inside the configuration JSON as the SERIES field).
        if not series_code:
            series_code = selections.get("SERIES") or None

        # Grouped presentation for the family (Dean grouped; Fybroc flat -> []).
        family_upper = (family_code or "").upper()
        ordered = _order_fields(selections.keys(), family_upper)
        field_groups = _field_groups_payload(ordered, family_upper, selections)

        return SkuLookupResponse(
            found=True,
            sku=sku_code,
            family=family_code,
            series=series_code,
            part_number=part_number,
            configuration_signature=signature,
            configured_product_id=cp_id,
            created_at=str(created_at) if created_at is not None else None,
            selections=selections,
            field_groups=field_groups,
        )
    finally:
        conn.close()


@router_v2.post(
    "/families/{family}/configurations/validate",
    response_model=ValidateResponse,
)
async def validate_configuration(family: str, body: ValidateRequest, request: Request):
    """
    Validate a complete configuration against all constraints.
    NOT cached (input-dependent).
    """
    conn_str = _get_conn_str(request)

    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        pub_id, _ = _get_active_publication(conn_str, conn)
        cursor = conn.cursor()
        violations = []

        # Check each selection is valid for the series, scoped to the selected
        # size when one is chosen (Dean options are per (series, size); Fybroc
        # rows are SizeCode NULL so the clause never excludes them).
        _size = _selected_size(body.selections)
        _size_sql, _size_params = _size_option_clause(_size)
        for field, value in body.selections.items():
            exists = cursor.execute(
                "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
                "WHERE MetadataPublicationId = ? AND SeriesCode = ? "
                "AND FieldCode = ? AND OptionValue = ?" + _size_sql,
                pub_id, body.series, field, value, *_size_params,
            ).fetchone()[0]
            if exists == 0:
                violations.append({
                    "field": field,
                    "value": value,
                    "reason": f"'{value}' is not a valid option for {field} in series {body.series}",
                })

        return ValidateResponse(
            family=family.upper(),
            series=body.series,
            valid=len(violations) == 0,
            violations=violations,
        )
    finally:
        conn.close()


@router_v2.post(
    "/families/{family}/configured-products/resolve",
)
async def resolve_configured_product(family: str, body: ResolveRequest, request: Request):
    """
    Resolve a complete configuration into a Part Number, SKU, and
    configured product (with reuse detection). Also returns pricing.
    NOT cached (creates side effects).
    """
    conn_str = _get_conn_str(request)

    # Build the CANONICAL configuration JSON for SQL procedures.
    #
    # This JSON is the single source of the configuration signature (hashed here
    # AND in SQL, which must match), and the signature is what drives reuse and
    # the SKU. It MUST be a deterministic function of the configuration CONTENT
    # only: the same pump configuration has to produce the same bytes (and thus
    # the same signature / SKU / reused Part Number) no matter what order the
    # client happened to assemble the selections in.
    #
    # sort_keys=True + fixed separators canonicalize the JSON so identical
    # selections always hash identically. (Before this, key order leaked into
    # the signature: the same config sent with a different key order produced a
    # different signature, missed reuse, and then collided with the existing
    # row's UNIQUE(PartNumber) - surfacing as a spurious HTTP 503. See F160.)
    config_json = json.dumps(
        {
            **body.selections,
            **{f"{k}_CODE": v for k, v in body.segment_codes.items()},
        },
        sort_keys=True,
        separators=(",", ":"),
    )

    # Generate signature (Python parity oracle; SQL recomputes over the SAME
    # canonical bytes via HASHBYTES so the two signatures always agree).
    signature = hashlib.sha256(config_json.encode()).hexdigest().upper()

    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        cursor = conn.cursor()
        pub_id, _ = _get_active_publication(conn_str, conn)
        family_upper = family.upper()

        family_row = cursor.execute(
            "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode = ?", family_upper
        ).fetchone()
        if family_row is None:
            raise RuntimeError(f"Family {family} not found")
        family_id = family_row[0]

        # ------------------------------------------------------------------
        # D130 - DEAN identifier resolve (family-gated, additive). The Dean PN
        # has a different segment structure from Fybroc. Resolve the Dean segment
        # codes (dean_identifier), hand them to the SAME SQL assembler with
        # @FamilyCode='DEAN' (authoritative), keep the parity oracle. The Fybroc
        # block below is unchanged, guarded by the family.
        # ------------------------------------------------------------------
        if family_upper == "DEAN":
            from . import dean_identifier as _dean_id
            _dean_series = body.selections.get("SERIES", body.series)
            _dean_size = (body.selections.get("ALT_SIZE")
                          or body.selections.get("SIZE") or "")
            dean_payload, dean_debug = _dean_id.resolve_segments(
                cursor, _dean_series, _dean_size, body.selections)
            py_pn = dean_debug["py_pn"]
            segment_debug = dean_debug
            is_vertical = False
            segments_payload = json.dumps(dean_payload)
            sql_row = cursor.execute(
                "EXEC cfg.usp_AssembleConfiguredProduct "
                "@FamilyCode=?, @SeriesCode=?, @IsVertical=0, "
                "@SegmentsJson=?, @CanonicalJson=?, @RequestedBy=?, @Persist=1;",
                family_upper, body.series, segments_payload, config_json,
                body.requested_by,
            ).fetchone()
            pn = sql_row[0]
            sku = sql_row[1]
            signature = sql_row[2]
            parity_ok = (py_pn == pn)
            if not parity_ok:
                import logging
                logging.getLogger("uvicorn.error").warning(
                    "D130 PN parity divergence: python=%r sql=%r (series=%s)",
                    py_pn, pn, body.series)
            sku_token_expected = (
                hashlib.sha256(pn.encode()).hexdigest().upper()[:8] if pn else "")
            sku_pn_ok = bool(sku) and (sku_token_expected in sku)
            if not sku_pn_ok:
                import logging
                logging.getLogger("uvicorn.error").warning(
                    "D130 SKU<->PN divergence: pn=%r token=%r sku=%r (series=%s)",
                    pn, sku_token_expected, sku, body.series)

        # Build Part Number from resolved attribute codes
        if family_upper != "DEAN":
            brand = "F" if family_upper == "FYBROC" else "D"

            # Look up each identifier code.
            #
            # The identifier table (cfg.AttributeValue) stores STANDARD/DEFAULT
            # option values with a trailing '*' marker (e.g. the standard material
            # "VR-1" is stored as "VR-1*"). Selections coming off the configuration
            # walk carry the plain value ("vr-1"), so an exact lookup misses the
            # standard row and the segment resolves to '?'. We therefore try the
            # value as-is and, if that misses, the '*'-suffixed (standard) form. This
            # keeps the Python parity oracle faithful to how identity treats
            # standard defaults; it does not change any authoritative value.
            def lookup(field, value):
                if not value:
                    return None
                for candidate in (value, f"{value}*"):
                    row = cursor.execute(
                        "SELECT cfg.fn_LookupIdentifierCode(?, ?, ?, ?)",
                        pub_id, family_id, field, candidate
                    ).fetchone()
                    if row and row[0]:
                        return row[0]
                return None

            series_val = body.selections.get("SERIES", body.series)
            flange_val = body.selections.get("FLANGE_TYPE", "")
        
            # Map FLANGE_TYPE option values to the short codes used in SERIES AttributeValue
            flange_map = {"ansi flange": "ANSI", "din/iso flange": "Din", "jis flange": "JIS", "ansi": "ANSI", "din": "Din", "jis": "JIS"}
            flange_short = flange_map.get(flange_val.lower(), "ANSI") if flange_val else "ANSI"
        
            series_key = f"{series_val} ({flange_short})"
            series_code = lookup("SERIES", series_key) or lookup("SERIES", series_val) or "?"

            size_code = lookup("SIZE", body.selections.get("ALT_SIZE", body.selections.get("SIZE", ""))) or "?"
            material_code = lookup("PUMP_MATERIAL", body.selections.get("PUMP_MATERIAL", "")) or "?"
            trim_code = lookup("IMPELLER_TRIM", body.selections.get("IMPELLER_TRIM", "")) or "??"

            # Composite segment codes — build exact combination key and match
            # The combination key = all field values joined by '|' in fixed order
            # Values include '*' suffix for standard/default values
        
            PUMP_OPTIONS_FIELDS = [
                "CASING_DRAINS", "SUCTION_DISCHARGE", "SHAFT_MATERIAL", "IMPELLER_SLEEVE",
                "CASING_HARDWARE", "PUMP_ELASTOMERS", "BEARING_OPTION", "POWER_FRAME_HARDWARE",
                "GLAND_HARDWARE", "FLUSH", "CYCLONE_SEPARATOR", "DYNAMIC_IMPELLER",
            ]
            # SFO field code -> combo field code mapping (some differ)
            SFO_TO_COMBO_FIELD = {
                "CASING_DRAINS": "CASING_DRAINS",
                "SUCTION_DISCHARGE_TAPS": "SUCTION_DISCHARGE",
                "SHAFT_MATERIAL": "SHAFT_MATERIAL",
                "SLEEVE": "IMPELLER_SLEEVE",
                "CASING_HARDWARE": "CASING_HARDWARE",
                "PUMP_ELASTOMERS": "PUMP_ELASTOMERS",
                "BEARING_OPTION": "BEARING_OPTION",
                "POWER_FRAME_HARDWARE": "POWER_FRAME_HARDWARE",
                "GLAND_HARDWARE": "GLAND_HARDWARE",
                "FLUSH": "FLUSH",
                "CYCLONE_SEPERATOR": "CYCLONE_SEPARATOR",
                "IMPELLER_BALANCE": "DYNAMIC_IMPELLER",
            }
        
            def translate_to_combo_with_star(field_code, sfo_value):
                """Translate SFO value to combo value (with * if it's the standard/default)."""
                if not sfo_value:
                    return None
                combo_field = SFO_TO_COMBO_FIELD.get(field_code, field_code)
                row = cursor.execute(
                    "SELECT ComboValue FROM cfg.VocabularyMap WHERE FieldCode = ? AND LOWER(SFOValue) LIKE ?",
                    combo_field, f"%{sfo_value.lower().strip()}%"
                ).fetchone()
                return row[0] if row else None
        
            def lookup_segment_by_key(segment_code, field_order, sfo_field_map):
                """Look up hex code by matching SFO values directly against re-indexed SelectionsJson."""
                keywords = []
                for combo_field in field_order:
                    # Find which SFO field maps to this combo field
                    sfo_field = None
                    for sf, cf in SFO_TO_COMBO_FIELD.items():
                        if cf == combo_field:
                            sfo_field = sf
                            break
                
                    sfo_val = body.selections.get(sfo_field, "") if sfo_field else ""
                    if sfo_val and len(sfo_val) > 2:
                        keywords.append(sfo_val.lower().strip())
            
                if not keywords:
                    return None
            
                # Direct match — SelectionsJson is now in SFO vocabulary. Match in
                # Python against the cached segment rows (same semantics as the old
                # `LIKE '%kw%'` AND-combined TOP 1, capped at 4 keywords).
                try:
                    return _seg_first_match(cursor, segment_code,
                                            [kw for kw in keywords[:4]])
                except Exception:
                    return None

            # PUMP_OPTIONS lookup - use vertical table for vertical series
            VERTICAL_SERIES = {"5500", "5530", "6000", "7500", "7530", "8500"}
            is_vertical = body.series in VERTICAL_SERIES
        
            if is_vertical:
                # Vertical combo table fields: SHAFT_MATERIAL, IMPELLER_SLEEVE, WETTED_HARDWARE,
                # PUMP_ELASTOMERS, FLUSH, FLUSH_OPTIONS, IMPELLER_BALANCE, VAPOR_PROTECTION, STRAINER
                # SFO field → vertical combo field mapping:
                VERTICAL_SFO_TO_COMBO = {
                    "SHAFT_MATERIAL": "SHAFT_MATERIAL",
                    "SLEEVE": "IMPELLER_SLEEVE",
                    "WETTED_HARDWARE": "WETTED_HARDWARE",
                    "WETTED_HARDWARE_SELECTION": "WETTED_HARDWARE",
                    "PUMP_ELASTOMERS": "PUMP_ELASTOMERS",
                    "FLUSH": "FLUSH",
                    "FLUSH_OPTIONS": "FLUSH_OPTIONS",
                    "IMPELLER_BALANCE": "IMPELLER_BALANCE",
                    "VAPOR_SEAL": "VAPOR_PROTECTION",
                    "STRAINER": "STRAINER",
                }
            
                # Collect keywords from vertical SFO fields
                vert_keywords = []
                for sfo_field, combo_field in VERTICAL_SFO_TO_COMBO.items():
                    sfo_val = body.selections.get(sfo_field, "")
                    if sfo_val and len(sfo_val) > 2:
                        vert_keywords.append(sfo_val.lower().strip())
            
                if vert_keywords:
                    # Progressive matching for vertical pump options (in-memory).
                    pump_opts = None
                    for n in range(len(vert_keywords), 0, -1):
                        try:
                            match = _seg_first_match(
                                cursor, "PUMP_OPTIONS_VERTICAL", vert_keywords[:n])
                        except Exception:
                            match = None
                        if match is not None:
                            pump_opts = match
                            break
                    pump_opts = pump_opts or "0000"  # Default: standard vertical pump options
                else:
                    # No vertical pump option fields available for this series — use default
                    pump_opts = "0000"
            else:
                pump_opts = lookup_segment_by_key("PUMP_OPTIONS", PUMP_OPTIONS_FIELDS, SFO_TO_COMBO_FIELD) or body.segment_codes.get("PUMP_OPTIONS", "????")

            # Seal Mfg code (S/F/J/C) — still from VocabularyMap
            seal_mfg_val = body.selections.get("SEAL_MFG", "")
            if seal_mfg_val:
                mfg_row = cursor.execute(
                    "SELECT SFOValue FROM cfg.VocabularyMap WHERE FieldCode='SEAL_MFG' AND LOWER(ComboValue) LIKE ?",
                    f"%{seal_mfg_val.lower().strip()}%"
                ).fetchone()
                seal_mfg = mfg_row[0] if mfg_row else "S"
            else:
                seal_mfg = body.segment_codes.get("SEAL_MFG", "S")

            # Seal Assembly hex — multi-field match against re-indexed SelectionsJson
            # Combo fields: SEAL_OPTION, SEAL_TYPE, SEAL_MATERIALS, SEAL_ELASTOMERS, SEAL_GUARD
            seal_option_val = body.selections.get("SEAL_OPTION", "")
            seal_type_val = body.selections.get("SEAL_TYPE", "")
            seal_materials_val = body.selections.get("SEAL_MATERIALS", "")
            seal_elastomers_val = body.selections.get("SEAL_ELASTOMERS", "")
            seal_guard_val = body.selections.get("SEAL_GUARD", "")
            seal_assy = "??"
        
            # Check if this series even HAS seal configuration fields
            # If not, the seal segment should be a standard default (noseal)
            has_seal_fields = cursor.execute(
                "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
                "WHERE MetadataPublicationId=? AND SeriesCode=? AND FieldCode IN ('SEAL_OPTION','SEAL_TYPE')",
                pub_id, body.series
            ).fetchone()[0] > 0
        
            if not has_seal_fields and not is_vertical:
                # Series has no seal configuration — use noseal default code
                # Look up the "noseal nosealgland" + "not supplied by fybroc" combo
                try:
                    match = _seg_first_match(cursor, "SEAL_ASSEMBLY",
                                             ["noseal nosealgland", "not supplied by fybroc"])
                    seal_assy = match if match is not None else "0X"  # 0X = noseal default
                except Exception:
                    seal_assy = "0X"
                seal_mfg = "S"  # Standard offering for no-seal
            elif not has_seal_fields and is_vertical:
                seal_assy = "N/A"  # Will be omitted from PN anyway
            else:
                # Build search keywords from all seal fields
                seal_keywords = []
            
                if seal_option_val:
                    seal_opt_search = seal_option_val.lower()
                    # Normalize synonym
                    if "supplied by fybroc" in seal_opt_search:
                        seal_opt_search = "installed by fybroc"
                    seal_keywords.append(seal_opt_search)
            
                if seal_type_val:
                    seal_keywords.append(seal_type_val.lower())
            
                if seal_materials_val:
                    seal_keywords.append(seal_materials_val.lower())
            
                if seal_elastomers_val:
                    seal_keywords.append(seal_elastomers_val.lower())
            
                if seal_guard_val:
                    # SEAL_GUARD SFO values: "supplied by fybroc" / "not supplied by fybroc"
                    seal_keywords.append(seal_guard_val.lower())

                if seal_keywords:
                    try:
                        match = _seg_first_match(cursor, "SEAL_ASSEMBLY", seal_keywords)
                        if match is not None:
                            seal_assy = match
                    except Exception:
                        pass
                
                    # Fallback 1: option + type only
                    if seal_assy == "??" and seal_type_val and seal_option_val:
                        try:
                            match = _seg_first_match(cursor, "SEAL_ASSEMBLY", seal_keywords[:2])
                            if match is not None:
                                seal_assy = match
                        except Exception:
                            pass
                
                    # Fallback 2: option alone (for noseal/customer supplied which have type="-")
                    if seal_assy == "??" and seal_option_val:
                        try:
                            match = _seg_first_match(cursor, "SEAL_ASSEMBLY", [seal_keywords[0]])
                            if match is not None:
                                seal_assy = match
                        except Exception:
                            pass

            # OPTIONS — direct match
            opt_keywords = [v.lower() for k in ["COUPLING_OPTION", "BASEPLATE_OPTION"]
                           if (v := body.selections.get(k, "")) and len(v) > 2]
            if opt_keywords:
                try:
                    match = _seg_first_match(cursor, "OPTIONS", opt_keywords)
                    options_code = match if match is not None else "00"
                except Exception:
                    options_code = "00"
            else:
                # No coupling/baseplate fields selected — check if series even has them
                has_options_fields = cursor.execute(
                    "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
                    "WHERE MetadataPublicationId=? AND SeriesCode=? AND FieldCode IN ('COUPLING_OPTION','BASEPLATE_OPTION')",
                    pub_id, body.series
                ).fetchone()[0] > 0
                options_code = body.segment_codes.get("OPTIONS", "00") if not has_options_fields else "??"

            # MOTOR_ASSEMBLY — multi-field lookup (same pattern as PUMP_OPTIONS)
            # The combo table has 11 fields: MOTOR_OPTION, MOTOR_CLASS, MOTOR_ORIENTATION,
            # MOTOR_HORSEPOWER, MOTOR_RPM, MOTOR_VOLTAGE, MOTOR_HERTZ, MOTOR_FRAME,
            # MOTOR_ENCLOSURE, MOTOR_EFFICIENCY, MOTOR_MANUFACTURER
            # SFO field → combo JSON field mapping:
            MOTOR_SFO_TO_COMBO = {
                "MOTOR_OPTION": "MOTOR_OPTION",
                "MOTOR_HP": "MOTOR_HORSEPOWER",
                "MOTOR_RPM": "MOTOR_RPM",
                "MOTOR_VOLTAGE": "MOTOR_VOLTAGE",
                "MOTOR_HERTZ": "MOTOR_HERTZ",
                "FRAME_SIZE": "MOTOR_FRAME",
                "MOTOR_ENCLOSURE": "MOTOR_ENCLOSURE",
                "MOTOR_EFFICIENCY": "MOTOR_EFFICIENCY",
                "MOTOR_MFG": "MOTOR_MANUFACTURER",
            }

            motor_keywords = []
            motor_opt_val = body.selections.get("MOTOR_OPTION", "")
            if motor_opt_val:
                # Handle synonym: "supplied by fybroc" = "installed by fybroc" for motor
                motor_search = motor_opt_val.lower()
                if "supplied by fybroc" in motor_search:
                    motor_search = "installed by fybroc"
                motor_keywords.append(motor_search)

            # Add other motor fields for more precise matching
            for sfo_field, combo_field in MOTOR_SFO_TO_COMBO.items():
                if sfo_field == "MOTOR_OPTION":
                    continue  # Already handled above
                val = body.selections.get(sfo_field, "")
                if val and len(val) >= 1:
                    # Normalize: SFO "3ph - 60 hz" → combo has "/3/60"; SFO "143t" → combo "143"
                    search_val = val.lower().strip()
                    # Frame size: strip 't' suffix (SFO="143t", combo="143")
                    if sfo_field == "FRAME_SIZE":
                        search_val = search_val.rstrip("t").strip()
                    # Hertz: SFO="3ph - 60 hz" → combo="/3/60"; SFO="3ph - 50 hz" → combo="/3/50"
                    elif sfo_field == "MOTOR_HERTZ":
                        if "60" in search_val:
                            search_val = "3/60"
                        elif "50" in search_val:
                            search_val = "3/50"
                    # HP: SFO="1.5" → combo="1.5 hp"; SFO="7.5" → combo="7.5 hp"
                    # Use quote boundary: combo JSON has "MOTOR_HORSEPOWER": "5 hp"
                    # So search for '"5 hp"' to avoid matching "1.5 hp" or "25 hp"
                    elif sfo_field == "MOTOR_HP":
                        search_val = f'": "{search_val} hp"'  # matches the JSON value exactly
                    # MFG: SFO="standard offering" → combo="fybroc choice"
                    elif sfo_field == "MOTOR_MFG":
                        if "standard" in search_val:
                            search_val = "fybroc choice"
                    motor_keywords.append(search_val)

            if motor_keywords:
                # Progressive matching: try all keywords first, then progressively reduce
                # Priority order: motor_option, hp, rpm, voltage, hertz, frame, enclosure, efficiency, mfg
                motor_assy = "???"
            
                # Try full match first (in-memory against cached rows).
                try:
                    match = _seg_first_match(cursor, "MOTOR_ASSEMBLY", motor_keywords)
                    if match is not None:
                        motor_assy = match
                except Exception:
                    pass
            
                # Progressive fallback: remove keywords from the end (least important)
                if motor_assy == "???":
                    for n in range(len(motor_keywords) - 1, 0, -1):
                        try:
                            match = _seg_first_match(
                                cursor, "MOTOR_ASSEMBLY", motor_keywords[:n])
                        except Exception:
                            match = None
                        if match is not None:
                            motor_assy = match
                            break
            else:
                # No motor keywords formed — check if series even has motor configuration
                has_motor_fields = cursor.execute(
                    "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
                    "WHERE MetadataPublicationId=? AND SeriesCode=? AND FieldCode='MOTOR_OPTION'",
                    pub_id, body.series
                ).fetchone()[0] > 0
                if has_motor_fields:
                    motor_assy = body.segment_codes.get("MOTOR_ASSY", "???")
                else:
                    # No motor fields for this series — default to "no motor" (code 001)
                    motor_assy = "001"
        
            motor_mods = body.segment_codes.get("MOTOR_MODS", "XXX")
        
            # Motor Modifications — build 3-char code from individual mod selections
            mod1 = body.selections.get("MOTOR_MOD_1", "")
            mod2 = body.selections.get("MOTOR_MOD_2", "")
            mod3 = body.selections.get("MOTOR_MOD_3", "")
            if mod1 or mod2 or mod3:
                def get_mod_code(mod_val):
                    if not mod_val or "no modification" in mod_val.lower():
                        return "X"
                    row = cursor.execute(
                        "SELECT SFOValue FROM cfg.VocabularyMap WHERE FieldCode='MOTOR_MOD' AND LOWER(ComboValue)=?",
                        mod_val.lower().strip()
                    ).fetchone()
                    return row[0] if row else "X"
                motor_mods = get_mod_code(mod1) + get_mod_code(mod2) + get_mod_code(mod3)

            # Testing — lookup the 2-char base-36 code from the V6 Testing table
            # (cfg.vw_SegmentCombinationLookup SegmentCode='TESTING', 60 rows). This
            # code is the testing segment of the part number.
            #
            # The stored SelectionsJson uses the workbook's PREFIXED test tokens and
            # 'none' for "no test", e.g.:
            #   {"PERFORMANCE_TESTING":"1d-wit perf test","HYDROTEST":"none",
            #    "VIBRATION":"none","SOUND_LEVEL":"4b-sound level test"}
            # The user's selections come from cfg.SeriesFieldOption in a DIFFERENT
            # vocabulary (no numeric prefix; "not included" instead of "none";
            # "certificate"/"testing" suffixes). Prior code matched with fuzzy LIKE
            # and skipped "not included", so almost every combination failed and the
            # code defaulted to "00" - which is why testing never appeared in the
            # part number. We normalize each selection to the stored token and match
            # all four fields EXACTLY.
            testing = "00"

            def _norm_test(field_code: str) -> str:
                raw = str(body.selections.get(field_code, "")).strip().lower()
                # No selection / explicit not-included -> the stored "none" token.
                if raw in ("", "none", "not included", "not supplied by fybroc"):
                    return "none"
                # Vibration and Sound Level have a single non-none token regardless
                # of witnessed/non-witnessed in the V6 Testing table.
                if field_code == "VIBRATION_TESTING":
                    return "5b-vibration test"
                if field_code == "SOUND_LEVEL_TESTING":
                    return "4b-sound level test"
                # Performance / Hydrotest: map the SFO wording to the prefixed token.
                core = raw.replace(" certificate", "").replace(" testing", " test").strip()
                perf_map = {
                    "non-wit perf test": "1c-non-wit perf test",
                    "wit perf test": "1d-wit perf test",
                    "non-wit perf test npshr": "1e-non-wit perf test npshr",
                    "wit perf test npshr": "1f-wit perf test npshr",
                }
                hydro_map = {
                    "non-wit hydro test": "2a-non-wit hydro test",
                    "wit hydro test": "2b-wit hydro test",
                }
                if field_code == "PERFORMANCE_TESTING":
                    return perf_map.get(core, "none")
                if field_code == "HYDROTEST_CERTIFICATE":
                    return hydro_map.get(core, "none")
                return "none"

            perf_t = _norm_test("PERFORMANCE_TESTING")
            hydro_t = _norm_test("HYDROTEST_CERTIFICATE")
            vib_t = _norm_test("VIBRATION_TESTING")
            sound_t = _norm_test("SOUND_LEVEL_TESTING")
            # Exact per-field match against the stored JSON tokens (JSON keys are
            # PERFORMANCE_TESTING / HYDROTEST / VIBRATION / SOUND_LEVEL).
            try:
                match = _seg_first_match(cursor, "TESTING", [
                    f'"performance_testing": "{perf_t}"',
                    f'"hydrotest": "{hydro_t}"',
                    f'"vibration": "{vib_t}"',
                    f'"sound_level": "{sound_t}"',
                ])
                if match is not None:
                    testing = match
            except Exception:
                pass

            # Frame size from selection
            import re
            frame_val = body.selections.get("FRAME_SIZE", "")
            if frame_val:
                digits = re.sub(r'[^0-9]', '', frame_val)
                frame_size = digits[:2] if len(digits) >= 2 else "??"
            else:
                frame_size = body.segment_codes.get("FRAME_SIZE", "??")

            # Build Part Number (vertical series omit seal segment)
            if is_vertical:
                pn = f"{brand}{series_code}{size_code}{material_code}{trim_code}-{pump_opts}-{options_code}-{frame_size}{motor_assy}-{motor_mods}-{testing}"
            else:
                pn = f"{brand}{series_code}{size_code}{material_code}{trim_code}-{pump_opts}-{seal_mfg}{seal_assy}-{options_code}-{frame_size}{motor_assy}-{motor_mods}-{testing}"

            # Debug info for segment resolution
            # For vertical series, seal_assy "??" is expected (no seal assembly segment)
            failed = [k for k, v in {
                "seal_assy": seal_assy, "motor_assy": motor_assy,
                "pump_options": pump_opts, "options": options_code,
            }.items() if "?" in str(v)]
        
            # Remove seal_assy from failed list for vertical series (expected behavior)
            if is_vertical and "seal_assy" in failed:
                failed.remove("seal_assy")
        
            segment_debug = {
                "brand": brand,
                "series_code": series_code,
                "size_code": size_code,
                "material_code": material_code,
                "trim_code": trim_code,
                "pump_options": pump_opts,
                "seal_mfg": seal_mfg,
                "seal_assy": seal_assy if not is_vertical else "N/A (vertical)",
                "options": options_code,
                "frame_size": frame_size,
                "motor_assy": motor_assy,
                "motor_mods": motor_mods,
                "testing": testing,
                "is_vertical": is_vertical,
                "failed_segments": failed,
            }

            # SQL-AUTHORITATIVE IDENTITY (F150, Option B).
            # SQL now owns the authoritative assembly, signature, SKU, reuse, and
            # persistence. The Python-assembled `pn` above is retained only as a
            # PARITY ORACLE: we resolve the composite segments in Python (which
            # respects all constraint corrections), hand the resolved segment codes
            # to cfg.usp_AssembleConfiguredProduct, and use SQL's returned values as
            # authoritative. If Python's PN diverges from SQL's, we log it (a signal
            # the two assemblers disagree) but SQL wins.
            segments_payload = json.dumps({
                "brand": brand,
                "series_code": series_code,
                "size_code": size_code,
                "material_code": material_code,
                "trim_code": trim_code,
                "pump_options": pump_opts,
                "seal_mfg": seal_mfg,
                "seal_assy": seal_assy,
                "options": options_code,
                "frame_size": frame_size,
                "motor_assy": motor_assy,
                "motor_mods": motor_mods,
                "testing": testing,
            })
            py_pn = pn  # Python parity-oracle assembly (computed above)

            sql_row = cursor.execute(
                "EXEC cfg.usp_AssembleConfiguredProduct "
                "@FamilyCode=?, @SeriesCode=?, @IsVertical=?, "
                "@SegmentsJson=?, @CanonicalJson=?, @RequestedBy=?, @Persist=1;",
                family_upper, body.series, 1 if is_vertical else 0,
                segments_payload, config_json, body.requested_by,
            ).fetchone()

            # SQL is authoritative for PN, SKU, signature, and reuse.
            pn = sql_row[0]
            sku = sql_row[1]
            signature = sql_row[2]

            # Parity check: Python assembly vs SQL assembly must agree on the PN.
            parity_ok = (py_pn == pn)
            if not parity_ok:
                import logging
                logging.getLogger("uvicorn.error").warning(
                    "F150 PN parity divergence: python=%r sql=%r (series=%s)",
                    py_pn, pn, body.series,
                )

            # SKU<->PN 1:1 invariant (independent of the Python PN oracle): the SKU
            # must carry the PN-derived token = first 8 hex of SHA-256(PartNumber).
            # SQL derives the SKU from the PN; we recompute and expose the check so a
            # divergence is visible even though SQL is authoritative for the SKU.
            sku_token_expected = hashlib.sha256(pn.encode()).hexdigest().upper()[:8] if pn else ""
            sku_pn_ok = bool(sku) and (sku_token_expected in sku)
            if not sku_pn_ok:
                import logging
                logging.getLogger("uvicorn.error").warning(
                    "SKU<->PN divergence: pn=%r expected_token=%r sku=%r (series=%s)",
                    pn, sku_token_expected, sku, body.series,
                )

        # Pricing lookup
        pricing = []
        # component_pricing is a COMPLETE per-component breakdown for tracking:
        # every component this configuration actually selects appears here, with
        # either its price (status 'found') or "C/F" (Contact Factory) when no
        # current price rule matched. Unlike `pricing` (which only lists priced
        # components and drives total_price / the quote engine), this list is
        # additive and exists so the UI can show, per config, exactly which
        # components are priced vs still C/F. Order follows configuration flow.
        component_pricing: list[dict] = []

        def _add_component(label, selection_value, amount=None, detail=None):
            """Record a component in the tracking breakdown. amount=None => C/F
            (price determined by an application engineer). selection_value is
            what the user chose for this component (shown so a reviewer can see
            which selection drives the price / C/F)."""
            component_pricing.append({
                "component": label,
                "selection": (str(selection_value)
                              if selection_value not in (None, "") else None),
                "amount": (float(amount) if amount is not None else None),
                "status": ("found" if amount is not None else "C/F"),
                "detail": detail,
            })

        def _record(label, selection_value, hit):
            """Record a lookup result `hit` = (amount, detail, kind) or None.
            kind: 'found' (priced; 0 = STD / no charge) or 'cf' (C/F row).
            None = no rule => C/F."""
            if hit is None:
                _add_component(label, selection_value, None)
                return
            amount, detail, kind = hit
            if kind == "found":
                pricing.append({"component": label, "amount": amount, "detail": detail})
                _add_component(label, selection_value, amount, detail)
            else:
                _add_component(label, selection_value, None, detail)

        def _hit(row):
            """(Amount, SourceOptionValue, PricingStatus, ...) -> hit. A
            call_for_price row is stored with Amount 0, so status decides."""
            if row is None:
                return None
            if row[2] == "found" and row[0] is not None:
                return float(row[0]), row[1], "found"
            return None, row[1], "cf"

        size_val = body.selections.get("ALT_SIZE") or body.selections.get("SIZE") or ""
        size_upper = size_val.upper()

        # ---- Multi-condition price lookup (Fybroc Rev0.4 tables) ----
        # A Rev0.4 price table is keyed by several selection fields at once,
        # stored as one price.PriceCondition row per field. A rule prices the
        # config only if EVERY one of its conditions is satisfied by the resolved
        # selections. Selection values are expanded with their pricing
        # equivalence group (config/runtime_profiles/<family>_value_equivalences
        # .json), so e.g. 'no coupling' matches the table's 'By_Others' row.
        _equiv_map = _value_equivalence_map(family_upper)

        def _norm(v) -> str:
            return str(v or "").strip().lower().replace("_", " ")

        def _equivalents(field_code: str, value) -> set[str]:
            """Normalized value + every member of its equivalence group."""
            out = {_norm(value)}
            fm = _equiv_map.get(_EQUIV_FIELD_ALIAS.get(field_code, field_code), {})
            nsel = _norm_equiv(value)
            members = fm.get(nsel)
            if not members:
                for k, vs in fm.items():
                    if k.startswith("prefix:") and nsel.startswith(k[len("prefix:"):]):
                        members = vs
                        break
            for m in (members or ()):
                out.add(_norm(str(m).rstrip("*")))
            return out

        def _derived_selection(field_code: str) -> str | None:
            """Resolve a condition FieldCode to a value from the selections,
            including derived fields the price tables use."""
            sels = body.selections
            fc = field_code.upper()
            if fc == "SIZE":
                return sels.get("ALT_SIZE") or sels.get("SIZE")
            if fc in ("F_MOTORHPRPM",):
                hp = sels.get("MOTOR_HP"); rpm = sels.get("MOTOR_RPM")
                return f"{hp}-{rpm}" if hp and rpm else None
            if fc in ("F_FRAME_SIZE",):
                return sels.get("FRAME_SIZE")
            if fc in ("F_COUPLING_OPTION",):
                return sels.get("COUPLING_OPTION")
            # 5500 (Rev0.4 '5500 Pricing'): the setting group ('1-4', '5-9', ...)
            # of the chosen size + setting (or custom length), from the
            # SETTING_GROUP lookup rows compiled from the base-price block.
            if fc == "SETTING_GROUP":
                if "SETTING_GROUP" not in _derived_cache:
                    hit = _price_multi_condition("SETTING_GROUP", _setting_or_length_fields(["SIZE"]))
                    _derived_cache["SETTING_GROUP"] = hit[1] if hit else None
                return _derived_cache["SETTING_GROUP"]
            # Wetted hardware: 'match shaft material' means the wetted hardware is
            # the shaft material; 'select material' uses the chosen material.
            _matches_shaft = str(sels.get("WETTED_HARDWARE", "")).strip().lower() == "match shaft material"
            if fc == "SHAFT_WETTED_HARDWARE":
                return sels.get("SHAFT_MATERIAL")
            if fc == "WETTED_HARDWARE_SELECTION":
                return sels.get("SHAFT_MATERIAL") if _matches_shaft else sels.get(fc)
            if fc == "TAILPIPE_WETTED_MATERIAL":
                return sels.get("SHAFT_MATERIAL") if _matches_shaft else sels.get("WETTED_HARDWARE_SELECTION")
            # default: same-named selection field
            return sels.get(fc)

        _derived_cache: dict = {}

        def _setting_or_length_fields(prefix: list[str]) -> list[str]:
            """5500 setting/length key: 'custom length' mode keys on LENGTH,
            otherwise on SETTING (standard setting)."""
            mode = str(body.selections.get("SETTING/LENGTH", "")).strip().lower()
            if mode == "custom length" or not body.selections.get("SETTING"):
                return prefix + ["LENGTH"]
            return prefix + ["SETTING"]

        def _price_multi_condition(component_code: str, cond_fields: list[str]):
            """Find a current PriceRule for this component+series whose EVERY
            condition matches the resolved selections. Returns a hit
            (amount, detail, kind) - see _record - or None if no rule matches.

            The match is done entirely in SQL (no per-rule IN list, which would
            overflow the 2100-parameter limit for large tables like TAILPIPE).
            The resolved (field, normalized-value) pairs are passed as a JSON
            array; a rule matches iff it has NO condition whose normalized value
            is absent from that array. A priced row wins over a C/F row."""
            sel_pairs = []
            for fc in cond_fields:
                v = _derived_selection(fc)
                if v is None or str(v).strip() == "":
                    # A required condition field has no selection value -> this
                    # component cannot be priced for this config.
                    return None
                for ev in _equivalents(fc.upper(), v):
                    sel_pairs.append({"f": fc.upper(), "v": ev})
            sel_json = json.dumps(sel_pairs)
            size_v = (body.selections.get("ALT_SIZE") or body.selections.get("SIZE") or "").upper()
            row = cursor.execute("""
                SELECT TOP 1 pr.Amount, pr.SourceOptionValue, pr.PricingStatus, pr.SourcePriceValue
                FROM price.PriceRule pr
                JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                WHERE pr.ComponentCode = ? AND pr.IsActive = 1
                  AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                  AND (pr.SourceSizeValue IS NULL OR UPPER(pr.SourceSizeValue) = ? OR UPPER(pr.SourceSizeValue) LIKE ?)
                  AND NOT EXISTS (
                      SELECT 1 FROM price.PriceCondition pc
                      WHERE pc.PriceRuleId = pr.PriceRuleId
                        AND NOT EXISTS (
                            SELECT 1 FROM OPENJSON(?) WITH (f varchar(100) '$.f', v nvarchar(400) '$.v') s
                            WHERE s.f = UPPER(pc.FieldCode)
                              AND s.v = LOWER(REPLACE(LTRIM(RTRIM(pc.ComparisonValue)), '_', ' '))
                        )
                  )
                ORDER BY CASE WHEN pr.PricingStatus = 'found' THEN 0 ELSE 1 END, pr.Priority
            """, component_code, body.series, f"{body.series}%",
                 size_v, f"{size_v}%", sel_json).fetchone()
            return _hit(row)

        material_display = body.selections.get("PUMP_MATERIAL", "").lower()

        # Normalize material for matching against price.PriceRule SourceOptionValue.
        # SFO material values (selection): "vr-1", "vr-1a", "vr-1v", "ey-2",
        #   "vr-1 bpo/dma", "vr-1a bpo/dma", "vr-1v bpo/dma".
        # Published pricing SourceOptionValue (Rev0.4 base-price table, per size):
        #   "VR-1 (Standard)", "VR-1A", "VR-1V", "EY-2",
        #   "VR-1 BPO/DMA", "VR-1A BPO/DMA", "VR-1V BPO/DMA".
        # These are DISTINCT materials with DISTINCT prices (e.g. for 1x1.5x6:
        # VR-1=4987, VR-1A=8666, VR-1V=13870), so the match MUST be exact per
        # material. A previous broad "%vr-1%" pattern (tried first) wrongly matched
        # VR-1A / VR-1V / BPO-DMA rows for a plain "vr-1" selection and overpriced
        # the base pump. We now build EXACT-anchored patterns per material and try
        # the most specific first; the broad direct pattern is only a last resort.
        #
        # Rev0.4 '1500 Pricing' B:E (base + material price) publishes the sheet's
        # own material labels ("VR-1", "VR-1A", "VR-1_BPO/DMA", ...). Those are
        # matched FIRST by exact normalized equality (case-insensitive, '_' == ' ').
        mat_patterns = []
        if material_display:
            md = material_display.strip().replace("_", " ")
            is_bpo = "bpo/dma" in md
            mat_patterns.append(md)                              # exact (Rev0.4 labels)
            # Map the SFO material to its exact published SourceOptionValue LIKE.
            # LIKE is case-insensitive here; '(' / '/' are literals in LIKE.
            if md == "vr-1":
                mat_patterns.append("vr-1 (standard)")          # exact 4987-class row
            elif md == "vr-1a":
                mat_patterns.append("vr-1a")                     # exact, NOT vr-1
            elif md == "vr-1v":
                mat_patterns.append("vr-1v")
            elif md == "ey-2":
                mat_patterns.append("ey-2")
            elif md == "vr-1 bpo/dma":
                mat_patterns.append("vr-1 bpo/dma")
            elif md == "vr-1a bpo/dma":
                mat_patterns.append("vr-1a bpo/dma")
            elif md == "vr-1v bpo/dma":
                mat_patterns.append("vr-1v bpo/dma")
            # Generic last-resort fallbacks (only used if no exact row exists):
            # keep them AFTER the exact pattern so they never shadow it, and make
            # them as specific as the selection allows.
            if md == "vr-1" and not is_bpo:
                # plain VR-1: allow the "(standard)" variant but explicitly avoid
                # VR-1A / VR-1V by not adding a bare "%vr-1%".
                mat_patterns.append("%vr-1 (%")
            else:
                mat_patterns.append(f"%{md.replace(' ', '%')}%")

        # Base pump price - try each material pattern until one matches. A matched
        # C/F row is final (no fallback to another material's price).
        base_row = None
        # 5500 (Rev0.4 '5500 Pricing' F:L): base price = size + setting (or
        # custom length) + pump material. A matched C/F row is final.
        _is_setting_priced = family_upper != "DEAN" and bool(
            body.selections.get("SETTING") or body.selections.get("LENGTH"))
        if _is_setting_priced:
            # No fallback to a material-only lookup: that would ignore the setting.
            _record("Base Pump", size_val, _price_multi_condition(
                "BASE_PUMP", _setting_or_length_fields(["SIZE", "PUMP_MATERIAL"])))
            mat_patterns = []
        for mat_pattern in mat_patterns:
            base_row = cursor.execute("""
                SELECT TOP 1 pr.Amount, pr.SourceOptionValue, pr.PricingStatus, pr.SourcePriceValue
                FROM price.PriceRule pr
                JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                WHERE pr.ComponentCode = 'BASE_PUMP' AND pr.IsActive = 1
                  AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                  AND UPPER(pr.SourceSizeValue) LIKE ?
                  AND LOWER(REPLACE(pr.SourceOptionValue, '_', ' ')) LIKE ?
                ORDER BY pr.Priority
            """, body.series, f"{body.series}%", f"{size_upper}%", mat_pattern).fetchone()
            if base_row:
                break

        if _is_setting_priced:
            pass  # recorded above
        elif base_row:
            _record("Base Pump", size_val, _hit(base_row))
        else:
            # Fallback: any price for this size in this series family
            base_row2 = cursor.execute("""
                SELECT TOP 1 pr.Amount, pr.SourceOptionValue
                FROM price.PriceRule pr
                JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                WHERE pr.ComponentCode = 'BASE_PUMP' AND pr.IsActive = 1
                  AND pr.PricingStatus = 'found'
                  AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                  AND UPPER(pr.SourceSizeValue) LIKE ?
                ORDER BY pr.Priority
            """, body.series, f"{body.series}%", f"{size_upper}%").fetchone()
            if base_row2:
                pricing.append({"component": "Base Pump (std material)", "amount": float(base_row2[0]), "detail": base_row2[1]})
                _add_component("Base Pump (std material)", size_val, float(base_row2[0]), base_row2[1])
            else:
                _add_component("Base Pump", size_val, None)

        # Seal pricing. Rev0.4 '1500 Pricing' BJ:BP keys the seal price by size +
        # Seal Mfg + Seal Option + Seal Type + Seal Materials + Seal Elastomers
        # (0 = no charge, C/F = application engineer). Series still on the
        # retained Price-Estimator rows use the legacy single-value lookup.
        seal_type = body.selections.get("SEAL_TYPE", "")
        _seal_hit = None
        if seal_type and family_upper != "DEAN":
            _seal_hit = _price_multi_condition("SEAL", [
                "SIZE", "SEAL_MFG", "SEAL_OPTION", "SEAL_TYPE",
                "SEAL_MATERIALS", "SEAL_ELASTOMERS"])
            if _seal_hit is not None:
                _record("Seal", seal_type, _seal_hit)
        # Dean seal is priced from cfg.DeanSealSpec in the Dean branch below.
        if seal_type and family_upper != "DEAN" and _seal_hit is None:
            seal_pattern = f"%{seal_type[:10]}%"
            seal_row = cursor.execute("""
                SELECT TOP 1 pr.Amount, pr.SourceOptionValue
                FROM price.PriceRule pr
                JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                WHERE pr.ComponentCode = 'SEAL' AND pr.IsActive = 1
                  AND pr.PricingStatus = 'found'
                  AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                  AND LOWER(pr.SourceOptionValue) LIKE ?
                ORDER BY pr.Priority
            """, body.series, f"{body.series}%", seal_pattern).fetchone()
            if seal_row:
                pricing.append({"component": "Seal", "amount": float(seal_row[0]), "detail": seal_row[1]})
                _add_component("Seal", seal_type, float(seal_row[0]), seal_row[1])
            else:
                _add_component("Seal", seal_type, None)

        # ====================================================================
        # DEAN pricing resolve path (D120). Dean's Matrix pricebook uses its own
        # component-code vocabulary (OPTION_ADDER / COUPLING / BASEPLATE /
        # SHAFT_CONFIG), NOT the Fybroc ADDER_COMPONENTS/MULTI_COMPONENTS field
        # codes below. So for DEAN we price via a dedicated branch and SKIP the
        # Fybroc blocks (they would only add spurious C/F entries). The Fybroc
        # path is byte-for-byte unchanged (this branch is family-gated).
        #
        # Composition (macro/formula-authoritative, docs/evidence/D100/
        # DEAN_DATASHEET_VBA_LOGIC.md): total = base list + Σ|option adder| (only
        # for selected options) + coupling + baseplate + shaft config, gated by
        # Pump Configuration presence. Adder sign ignored (abs). List price only;
        # discount is a per-line sales input (default 0).
        # ====================================================================
        if family_upper == "DEAN":
            _dean_excluded = _dean_pump_config_excluded_fields(body.selections)

            def _dean_price_by_conditions(component_code, require_field=None,
                                          require_value=None, overrides=None):
                """Look up the Dean PriceRule of `component_code` whose PriceConditions
                ALL match the current selections (plus SIZE, plus `overrides` that
                map a configurator value onto the pricing vocabulary). With
                `require_field`, the rule must also carry a condition on exactly that
                field=value, so an option only returns its own rule.
                Returns (amount, detail, status) with status 'found' or 'cf', or None."""
                merged = {fc.upper(): v for fc, v in body.selections.items()}
                if size_val:
                    merged["SIZE"] = size_val
                merged.update(overrides or {})
                sel_pairs = [{"f": fc, "v": str(v).strip().lower().replace("_", " ")}
                             for fc, v in merged.items()
                             if v is not None and str(v).strip() != ""]
                sql = ["""
                    SELECT TOP 1 pr.Amount, pr.SourceOptionValue, pr.PricingStatus
                    FROM price.PriceRule pr
                    JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                    WHERE pr.ComponentCode = ? AND pr.IsActive = 1
                      AND pr.PricingStatus IN ('found', 'call_for_price')
                      AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                      AND NOT EXISTS (
                          SELECT 1 FROM price.PriceCondition pc
                          WHERE pc.PriceRuleId = pr.PriceRuleId
                            AND NOT EXISTS (
                                SELECT 1 FROM OPENJSON(?) WITH (f varchar(100) '$.f', v nvarchar(400) '$.v') s
                                WHERE s.f = UPPER(pc.FieldCode)
                                  AND s.v = LOWER(REPLACE(LTRIM(RTRIM(pc.ComparisonValue)), '_', ' '))
                            )
                      )"""]
                params = [component_code, body.series, f"{body.series}%", json.dumps(sel_pairs)]
                if require_field is not None:
                    sql.append("""
                      AND EXISTS (
                          SELECT 1 FROM price.PriceCondition pc2
                          WHERE pc2.PriceRuleId = pr.PriceRuleId
                            AND UPPER(pc2.FieldCode) = ?
                            AND LOWER(REPLACE(LTRIM(RTRIM(pc2.ComparisonValue)), '_', ' ')) = ?
                      )""")
                    params += [require_field.upper(),
                               str(require_value).strip().lower().replace("_", " ")]
                sql.append(" ORDER BY pr.Priority")
                row = cursor.execute("".join(sql), *params).fetchone()
                if row is None:
                    return None
                if row[2] == "found" and row[0] is not None:
                    return float(row[0]), row[1], "found"
                return None, row[1], "cf"

            def _dean_is_standard(field_code, value):
                """True when `value` is the model STD for this series + size."""
                return cursor.execute(
                    "SELECT TOP 1 1 FROM cfg.SeriesFieldOption "
                    "WHERE MetadataPublicationId = ? AND SeriesCode = ? AND FieldCode = ? "
                    "AND OptionValue = ? AND IsStandard = 1"
                    + _size_option_clause(_selected_size(body.selections))[0],
                    pub_id, body.series, field_code, value,
                    *_size_option_clause(_selected_size(body.selections))[1]).fetchone() is not None

            def _dean_value_in(mapping, field_code, value):
                wanted = _norm(value)
                return any(_norm(v) == wanted
                           for v in mapping.get("*", []) + mapping.get(field_code, []))

            def _dean_add_line(label, value, amount, detail):
                """Priced line (amount may be negative for an OPTION_CREDIT)."""
                pricing.append({"component": label, "amount": amount, "detail": detail})
                _add_component(label, value, amount, detail)

            _dean_profile = _dean_pricing_profile()

            # One read of this model's Std Options rules (SIZE + PUMP_MATERIAL + one
            # option field=value), keyed (component, FIELD, normalized value).
            _dean_option_rules = {}
            for _rc, _rf, _rv, _ra, _rd, _rs in cursor.execute("""
                SELECT pr.ComponentCode, pc3.FieldCode, pc3.ComparisonValue,
                       pr.Amount, pr.SourceOptionValue, pr.PricingStatus
                FROM price.PriceRule pr
                JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                JOIN price.PriceCondition pc3 ON pc3.PriceRuleId = pr.PriceRuleId
                     AND UPPER(pc3.FieldCode) NOT IN ('SIZE', 'PUMP_MATERIAL')
                WHERE pr.ComponentCode IN ('OPTION_ADDER', 'OPTION_CREDIT') AND pr.IsActive = 1
                  AND pr.PricingStatus IN ('found', 'call_for_price')
                  AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                  AND EXISTS (SELECT 1 FROM price.PriceCondition c1 WHERE c1.PriceRuleId = pr.PriceRuleId
                              AND UPPER(c1.FieldCode) = 'SIZE'
                              AND LOWER(REPLACE(LTRIM(RTRIM(c1.ComparisonValue)), '_', ' ')) = ?)
                  AND EXISTS (SELECT 1 FROM price.PriceCondition c2 WHERE c2.PriceRuleId = pr.PriceRuleId
                              AND UPPER(c2.FieldCode) = 'PUMP_MATERIAL'
                              AND LOWER(REPLACE(LTRIM(RTRIM(c2.ComparisonValue)), '_', ' ')) = ?)
                """, body.series, f"{body.series}%", _norm(size_val),
                    _norm(body.selections.get("PUMP_MATERIAL"))).fetchall():
                _dean_option_rules[(_rc, _rf.upper(), _norm(_rv))] = (_ra, _rd, _rs)

            def _dean_option_hit(component_code, field_code, value):
                row = _dean_option_rules.get((component_code, field_code, _norm(value)))
                if row is None:
                    return None
                if row[2] == "found" and row[0] is not None:
                    return float(row[0]), row[1], "found"
                return None, row[1], "cf"

            # (1) Std Options (Dean Pricing Matrix): price of each selected option.
            # Order: custom value -> C/F; matrix rule (number / X = $0 / C/F);
            # OPTION_CREDIT (a priced 'None' removes the item: list - None price);
            # priceless value -> $0; model STD -> $0; otherwise C/F (not in matrix).
            for group_label, fcu in _dean_profile["std_options_fields"].items():
                val = body.selections.get(fcu)
                if fcu in _dean_excluded or val is None or str(val).strip() == "":
                    continue
                if _dean_value_in(_dean_profile["custom_values"], fcu, val):
                    _add_component(group_label, val, None, "custom option: price set by an application engineer")
                    continue
                hit = _dean_option_hit("OPTION_ADDER", fcu, val)
                if hit is not None:
                    _record(group_label, val, hit)
                    continue
                credit = _dean_option_hit("OPTION_CREDIT", fcu, val)
                if credit is not None and credit[2] == "found":
                    _dean_add_line(group_label, val, -credit[0], f"{credit[1]} (credit: option removed)")
                    continue
                if (_dean_value_in(_dean_profile["priceless_values"], fcu, val)
                        or _dean_is_standard(fcu, val)):
                    _dean_add_line(group_label, val, 0.0, "STD / not a price adder")
                    continue
                _add_component(group_label, val, None, "not in price matrix")

            # (2) Coupling / Baseplate / Shaft Configuration (their own sheets).
            _dean_overrides = {}
            _baseplate_type = _norm(body.selections.get("BASEPLATE_TYPE"))
            if _baseplate_type == "economy":
                _dean_overrides["BASEPLATE_TYPE"] = "Formed"  # engineering: Economy == Formed
            if not body.selections.get("DRIP_PAN"):
                _dean_overrides["DRIP_PAN"] = "NONE"
            _dean_components = [
                ("COUPLING", "Coupling", "COUPLING", "COUPLING_TYPE"),
                ("BASEPLATE", "Baseplate", "BASEPLATE", "BASEPLATE_TYPE"),
                ("SHAFT_CONFIG", "Shaft Configuration", "SHAFT", "SHAFT_CONFIGURATION"),
            ]
            for comp_code, label, group, driver_field in _dean_components:
                # A component group gated out by Pump Configuration is not part of the pump.
                grp_fields = DEAN_COMPONENT_GROUP_FIELDS.get(group, set())
                if grp_fields and grp_fields <= _dean_excluded:
                    continue
                driver_value = body.selections.get(driver_field)
                if driver_value and _dean_value_in(_dean_profile["custom_values"], driver_field, driver_value):
                    _add_component(label, driver_value, None, "custom option: price set by an application engineer")
                    continue
                if comp_code in ("COUPLING", "BASEPLATE") and _norm(driver_value) == "none":
                    _dean_add_line(label, driver_value, 0.0, f"no {label.lower()}")
                    continue
                component_hit = _dean_price_by_conditions(comp_code, overrides=_dean_overrides)
                if component_hit is None:
                    _add_component(label, driver_value, None, "not in price matrix")
                else:
                    _record(label, driver_value, component_hit)

            # Baseplate lugs (Base Plates I:Y): Not Required = STD ($0), Required = C/F.
            for lug_label, lug_field in _dean_profile["baseplate_lug_fields"].items():
                lug_value = body.selections.get(lug_field)
                if lug_field in _dean_excluded or not lug_value:
                    continue
                if _norm(lug_value) == "required":
                    _add_component(lug_label, lug_value, None, "price set by an application engineer")
                else:
                    _dean_add_line(lug_label, lug_value, 0.0, "STD / not required")

            # MOTOR price (Motor Numbering.xlsm): price the resolved motor by its
            # 4-char Combined Alphanumeric Code via price.DeanMotorPrice. The
            # workbook gives a numeric price for 491 combinations and 'C.F.'
            # (Contact Factory) for 33,593 - so this is numeric where present and
            # an honest C/F line otherwise. A non-enumerated motor (code '0000',
            # e.g. no frame chosen yet) is not priced (C/F). Seal stays C/F.
            _motor_code = (dean_payload.get("motor") or "").strip()
            _motor_label_val = body.selections.get("FRAME_SIZE") or _motor_code
            if _motor_code and _motor_code != "0000":
                mrow = cursor.execute(
                    "SELECT Amount, IsContactFactory FROM price.DeanMotorPrice "
                    "WHERE MotorCode = ?", _motor_code).fetchone()
                if mrow is not None and mrow[0] is not None and not mrow[1]:
                    _m_amt = float(mrow[0])
                    pricing.append({"component": "Motor", "amount": _m_amt,
                                    "detail": _motor_code})
                    _add_component("Motor", _motor_label_val, _m_amt, _motor_code)
                else:
                    # enumerated but Contact-Factory (or no numeric price)
                    _add_component("Motor", _motor_label_val, None)
            else:
                # motor not fully specified / not enumerated -> C/F
                _add_component("Motor", _motor_label_val, None)

            # SEAL price (SealNumbering.xlsx): the series' Seal Reference sheet maps
            # the seal selections to a code + price (cfg.DeanSealSpec_<sheet>). The seal line is\n            # charged only when Seal Option = Included (pricing only; the PN never uses it). A numeric
            # price is charged; 'C.F.'/'TBD'/blank (or a seal that cannot be
            # resolved yet) is an honest C/F line - engineering determines it when
            # the quote is submitted for review. No seal (not Included) -> no line.
            _seal_spec = (segment_debug or {}).get("seal_spec") or {}
            if _seal_spec.get("status") in ("resolved", "pending") and _seal_spec.get("supplied"):
                _seal_lbl = body.selections.get("SEAL_TYPE") or _seal_spec.get("code")
                if (_seal_spec.get("status") == "resolved"
                        and _seal_spec.get("price_status") == "PRICED"
                        and _seal_spec.get("price_amount") is not None):
                    _s_amt = float(_seal_spec["price_amount"])
                    pricing.append({"component": "Seal", "amount": _s_amt,
                                    "detail": _seal_spec["code"]})
                    _add_component("Seal", _seal_lbl, _s_amt, _seal_spec["code"])
                else:
                    _add_component("Seal", _seal_lbl, None)

            total = sum(p["amount"] for p in pricing)
            # Skip the Fybroc-specific adder/multi blocks below for Dean.
            _dean_priced = True
        else:
            _dean_priced = False

        # ---- Fybroc Rev0.4 single-value adders ----
        # Each adder table is keyed by series + size + one driving selection; the
        # published PriceRule denormalizes that value into SourceOptionValue.
        # A 0 amount is the STD / no-charge option (included in the base price).
        # A C/F row (or no row) shows C/F. 'n/a' combinations are not priced and
        # not selectable (PricingNA_1500_* feasible constraints).
        #
        # (component_code, display label, selection field(s) - first present wins)
        ADDER_COMPONENTS = [
            ("SLEEVE", "Sleeve", ("SLEEVE", "IMPELLER_SLEEVE")),
            ("SHAFT_MATERIAL", "Shaft Material", ("SHAFT_MATERIAL",)),
            ("GLAND_HARDWARE", "Gland Hardware", ("GLAND_HARDWARE",)),
            ("POWER_FRAME_HARDWARE", "Power Frame Hardware", ("POWER_FRAME_HARDWARE",)),
            ("BEARING_OPTION", "Bearing Option", ("BEARING_OPTION",)),
            ("CASING_HARDWARE", "Casing Hardware", ("CASING_HARDWARE",)),
            ("COUPLING_GUARD", "Coupling Guard", ("COUPLING_GUARD",)),
            ("BASEPLATE_HARDWARE", "Baseplate Hardware",
             ("BASEPLATEHARDWARE", "BASEPLATE_HARDWARE", "FRAME_HARDWARE")),
            ("FLANGE_TYPE", "Flange Type", ("FLANGE_TYPE",)),
            ("CYCLONE_SEPARATOR", "Cyclone Separator", ("CYCLONE_SEPERATOR", "CYCLONE_SEPARATOR")),
            ("CASING_DRAINS", "Casing Drains", ("CASING_DRAINS",)),
            ("SUCTION_DISCHARGE_TAPS", "Suction/Discharge Taps", ("SUCTION_DISCHARGE_TAPS",)),
            ("SEAL_GUARD", "Seal Guard", ("SEAL_GUARD",)),
            ("PERFORMANCE_TESTING", "Performance Testing", ("PERFORMANCE_TESTING",)),
            ("VIBRATION_TESTING", "Vibration Testing", ("VIBRATION_TESTING",)),
            ("SOUND_LEVEL_TESTING", "Sound Level Testing", ("SOUND_LEVEL_TESTING",)),
            ("C_FACE_ADAPTOR", "C-Face Adaptor", ("C_FACE_ADAPTOR",)),
            ("MOUNTING_PLATE", "Mounting Plate", ("MOUNTING_PLATE_OPTION",)),
            ("PUMP_ELASTOMERS", "Pump Elastomers", ("PUMP_ELASTOMERS",)),
            ("HYDROTEST_CERTIFICATE", "Hydrotest Certificate", ("HYDROTEST_CERTIFICATE",)),
            ("IMPELLER_BALANCE", "Impeller Balance", ("IMPELLER_BALANCE",)),
        ]

        # Adders whose table on some series is keyed by several selections.
        MULTI_KEYED_ADDERS = {
            "SHAFT_MATERIAL": ["SIZE", "SETTING_GROUP", "SHAFT_MATERIAL", "SLEEVE"],
        }

        def _price_component(component_code: str, selection_value: str,
                             field_code: str | None = None):
            """Return a hit (amount, detail, kind) for a component priced by
            series + size + one value, or None if no rule matches. Matches on the
            denormalized SourceOptionValue (case-insensitive, '_' == ' ').

            The selectable vocabulary can differ from the pricing vocabulary
            (e.g. selection 'no suction discharge taps' vs priced
            'Not_Supplied_by_Fybroc'), so the raw selection AND every member of
            its equivalence group are tried. A priced row wins over C/F."""
            if not selection_value:
                return None
            candidates = [selection_value] + sorted(
                v for v in _equivalents(field_code or "", selection_value)
                if v != _norm(selection_value))
            for cand in candidates:
                v = str(cand).strip().lower()
                patterns = [v, v.replace(" ", "%"), v.replace("_", "%").replace(" ", "%")]
                for pat in patterns:
                    row = cursor.execute("""
                        SELECT TOP 1 pr.Amount, pr.SourceOptionValue, pr.PricingStatus, pr.SourcePriceValue
                        FROM price.PriceRule pr
                        JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId = pr.PriceBookVersionId AND pbv.IsCurrent = 1
                        WHERE pr.ComponentCode = ? AND pr.IsActive = 1
                          AND (pr.SeriesCode = ? OR pr.SeriesCode LIKE ?)
                          AND UPPER(pr.SourceSizeValue) LIKE ?
                          AND LOWER(REPLACE(pr.SourceOptionValue,'_',' ')) LIKE ?
                        ORDER BY CASE WHEN pr.PricingStatus = 'found' THEN 0 ELSE 1 END, pr.Priority
                    """, component_code, body.series, f"{body.series}%",
                         f"{size_upper}%", pat.replace("_", " ")).fetchone()
                    if row is not None:
                        return _hit(row)
            return None

        for comp_code, label, sel_fields in (ADDER_COMPONENTS if not _dean_priced else []):
            sel_field = next((f for f in sel_fields if body.selections.get(f)), None)
            if sel_field is None:
                # The config does not select this component -> not applicable,
                # so it is not part of this configuration's breakdown at all.
                continue
            sel_val = body.selections[sel_field]
            # Some adders are keyed by more than one selection on a series'
            # sheet (5500 shaft material: size + setting group + shaft + sleeve).
            # The multi-condition lookup needs every key field, so it returns
            # None on series whose table has the single-value shape.
            multi_fields = MULTI_KEYED_ADDERS.get(comp_code)
            hit = _price_multi_condition(comp_code, multi_fields) if multi_fields else None
            if hit is None and multi_fields and all(_derived_selection(f) for f in multi_fields):
                # Every key is selected but no row matches: not an allowed
                # combination on this sheet -> C/F, never a single-value guess.
                _record(label, sel_val, None)
                continue
            _record(label, sel_val, hit if hit is not None
                    else _price_component(comp_code, sel_val, field_code=sel_field))

        # ---- Fybroc Rev0.4 multi-condition components ----
        # (component, label, driver field, [condition field sets to try]).
        # The DRIVER field decides applicability: no driver selection => the
        # component is not part of this configuration and gets no line (e.g. no
        # Tailpipe line on a horizontal pump, no Motor line when the motor is by
        # others). Some components have more than one condition shape
        # (COUPLING: horizontal vs 5500).
        MULTI_COMPONENTS = [
            ("MOTOR", "Motor", "MOTOR_HP", [[
                "MOTOR_ENCLOSURE", "MOTOR_EFFICIENCY", "MOTOR_VOLTAGE", "MOTOR_HERTZ",
                "MOTOR_HP", "MOTOR_RPM", "FRAME_SIZE", "MOTOR_MFG",
                "SHAFT_GROUNDING", "PAINT_UPGRADE",
            ]]),
            ("COUPLING", "Coupling", "COUPLING_OPTION", [
                ["SIZE", "F_MOTORHPRPM", "FRAME_SIZE", "COUPLING_OPTION"],       # horizontal
                ["SIZE", "F_MOTORHPRPM", "F_FRAME_SIZE", "F_COUPLING_OPTION"],   # 5500
            ]),
            ("BASEPLATE", "Baseplate", "BASEPLATE_OPTION", [["SIZE", "FRAME_SIZE", "BASEPLATE_OPTION"]]),
            ("FLUSH", "Flush", "FLUSH", [["SIZE", "FLUSH_MATERIAL", "FLUSH"]]),
            ("TAILPIPE", "Tailpipe", "TAILPIPE_LENGTH",
             [["SIZE", "PUMP_MATERIAL", "TAILPIPE_WETTED_MATERIAL", "TAILPIPE_LENGTH"]]),
            ("WETTED_HARDWARE", "Wetted Hardware", "WETTED_HARDWARE",
             [["SIZE", "WETTED_HARDWARE", "SHAFT_WETTED_HARDWARE", "WETTED_HARDWARE_SELECTION"]]),
        ]
        # Rev0.4: every 'By_Others' Coupling / Baseplate row is 0 (verified by
        # scripts/audit_fybroc_pricing.py), so a by-others choice is a $0 line
        # even when the motor / frame fields it would be keyed by are not chosen.
        BY_OTHERS_ZERO = {"COUPLING": "COUPLING_OPTION", "BASEPLATE": "BASEPLATE_OPTION"}

        for comp_code, label, driver, field_sets in (MULTI_COMPONENTS if not _dean_priced else []):
            driver_val = body.selections.get(driver)
            if not driver_val:
                continue
            if comp_code == "MOTOR":
                _sel_display = f"{body.selections.get('MOTOR_HP')}-{body.selections.get('MOTOR_RPM')}"
            else:
                _sel_display = driver_val
            hit = None
            for cond_fields in field_sets:
                hit = _price_multi_condition(comp_code, cond_fields)
                if hit is not None:
                    break
            if (hit is None and comp_code in BY_OTHERS_ZERO
                    and "by others" in _equivalents(BY_OTHERS_ZERO[comp_code], driver_val)):
                hit = (0.0, "By_Others", "found")
            _record(label, _sel_display, hit)

        # For DEAN, `total` was already summed in the Dean branch above; recompute
        # for Fybroc (and harmlessly re-affirm for Dean) from the priced lines.
        total = sum(p["amount"] for p in pricing)

        # ---- U130: BOM generation (grounded, deterministic from configuration) ----
        # The BOM is the physical-build identity: same BOM -> same PN -> same SKU.
        # We generate it in SQL from the resolved segments, merging the priced
        # components (BASE_PUMP, SEAL) we just looked up (real cost + lineage).
        # The BOM signature is computed over STRUCTURAL line identity only
        # (component code + attributes + qty + uom), price EXCLUDED. Python
        # recomputes the same signature as a parity oracle.
        configured_product_id = sql_row[4]
        bom = None
        if family_upper != "DEAN":

            # Priced lines for SQL to merge onto matching structural lines.
            priced_payload = []
            for p in pricing:
                comp = p.get("component", "")
                if comp.startswith("Base Pump"):
                    code = "BASE_PUMP"
                elif comp == "Seal":
                    code = "SEAL"
                else:
                    continue
                priced_payload.append({
                    "component_code": code,
                    "unit_cost": p.get("amount"),
                    "source_reference": str(p.get("detail") or "")[:200],
                })

            # Structural lines (must mirror cfg.usp_GenerateBOM exactly).
            def _line(code, attrs, desc, qty=1, uom="EA"):
                return {"component_code": code, "attributes": attrs,
                        "description": desc, "quantity": qty, "uom": uom}
            bom_lines = [
                _line("PUMP_ASSEMBLY", f"{series_code}{size_code}{material_code}{trim_code}",
                      f"Pump assembly {series_code}{size_code}{material_code}{trim_code}"),
                _line("PUMP_OPTIONS", pump_opts, f"Pump options {pump_opts}"),
            ]
            if not is_vertical:
                bom_lines.append(_line("SEAL_ASSEMBLY", f"{seal_mfg}{seal_assy}",
                                       f"Seal assembly {seal_mfg}{seal_assy}"))
            bom_lines += [
                _line("OPTIONS", options_code, f"Options {options_code}"),
                _line("MOTOR_ASSEMBLY", f"{frame_size}{motor_assy}",
                      f"Motor assembly {frame_size}{motor_assy}"),
                _line("MOTOR_MODS", motor_mods, f"Motor modifications {motor_mods}"),
                _line("TESTING", testing, f"Testing {testing}"),
            ]
            # Canonical BOM signature (parity oracle): sorted lower('code|attrs|qty|uom'),
            # joined by newline, SHA-256 hex upper. Must match cfg.usp_GenerateBOM.
            def _fmt_qty(q):
                return f"{q:.3f}"
            line_keys = sorted(
                f"{l['component_code']}|{l['attributes']}|{_fmt_qty(l['quantity'])}|{l['uom']}".lower()
                for l in bom_lines
            )
            py_bom_signature = hashlib.sha256("\n".join(line_keys).encode()).hexdigest().upper()

            bom = None
            if configured_product_id is not None:
                try:
                    bom_row = cursor.execute(
                        "EXEC cfg.usp_GenerateBOM @ConfiguredProductId=?, @IsVertical=?, "
                        "@SegmentsJson=?, @PricedJson=?, @CreatedBy=?;",
                        configured_product_id, 1 if is_vertical else 0,
                        segments_payload, json.dumps(priced_payload), body.requested_by,
                    ).fetchone()
                    sql_bom_signature = bom_row[1]
                    bom_parity_ok = (py_bom_signature == sql_bom_signature)
                    if not bom_parity_ok:
                        import logging
                        logging.getLogger("uvicorn.error").warning(
                            "BOM signature parity divergence: py=%r sql=%r (pn=%s)",
                            py_bom_signature, sql_bom_signature, pn,
                        )
                    bom = {
                        "bom_header_id": bom_row[0],
                        "bom_signature": sql_bom_signature,
                        "existing_bom": bool(bom_row[2]),
                        "line_count": bom_row[3],
                        "bom_parity_ok": bom_parity_ok,
                        "lines": bom_lines,
                    }
                except Exception as e:
                    import logging
                    logging.getLogger("uvicorn.error").warning("BOM generation failed: %s", e)

        return {
            "family": family_upper,
            "part_number": pn,
            "sku": sku,
            "configuration_signature": signature,
            "existing_configuration": bool(sql_row[3]),
            "configured_product_id": sql_row[4],
            "identity_authority": "sql",
            "parity_ok": parity_ok,
            "sku_pn_ok": sku_pn_ok,
            "bom": bom,
            "pricing": pricing,
            "component_pricing": component_pricing,
            "total_price": total,
            "segment_debug": segment_debug,
        }
    finally:
        conn.close()


# ===========================================================================
# U140 - QUOTE ENGINE
# ---------------------------------------------------------------------------
# A quote is a header + lines. Each line is anchored to a configured product
# (cfg.ConfiguredProduct) and its Active BOM (cfg.BOMHeader), and persists
# everything needed to reproduce the quote (PN, SKU, ConfigurationJson, BOM
# signature, qty, unit/extended price, pricing + publication lineage).
#
# The add-line endpoint reuses resolve_configured_product so the line's
# identity, BOM, and price all come from the one authoritative resolve flow.
# Unit price = the base+seal total we can price today; PricingStatus records
# whether the line is fully priced, partial, or call_for_price (honest about
# the components not yet priced). Rendering is a deterministic structured
# document (Excel formal-quote template is a later milestone).
# ===========================================================================


class CreateQuoteRequest(BaseModel):
    site_code: str
    customer_name: str | None = None
    customer_account: str | None = None
    currency_code: str = "USD"
    created_by: str | None = None
    quote_number: str | None = None


class AddQuoteLineRequest(BaseModel):
    series: str
    selections: dict[str, str]
    segment_codes: dict[str, str] = Field(default_factory=dict)
    quantity: int = 1
    requested_by: str | None = None


class QuotePartyRequest(BaseModel):
    """U4: one customer party (CONTACT or SHIP_TO) on a quote."""
    company_name: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    address1: str | None = None
    address2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    phone: str | None = None
    email: str | None = None


async def require_quote_authoring(request: Request):
    """U4 guard dependency: allow create/author of a quote for a caller who may
    quote. This mirrors the ENTITLEMENT rule surfaced in /me capabilities, so it
    must not be stricter than the UI:
      - staff `create_quote` (admin/pricing/configurator) — static permission, OR
      - `author_quote` (engineer self-serve, admin) — static permission, OR
      - a DISTRIBUTOR whose account is APPROVED (dynamic entitlement granted by
        account status, NOT by the static role map — same as _capabilities()).
    In dev-mock the default user is admin. 403 otherwise."""
    from fastapi import HTTPException
    from src.api.auth import ROLE_DISTRIBUTOR, get_current_user

    user = await get_current_user(request)
    if user.has_permission("author_quote") or user.has_permission("create_quote"):
        return user

    # Distributor path: approved account unlocks create_quote dynamically.
    if ROLE_DISTRIBUTOR in user.roles:
        try:
            from src.api.acct_routes import _get_my_account, _resolve_app_user
            app_user = _resolve_app_user(request, user)
            account = _get_my_account(request, app_user["AppUserId"])
            if account and account.get("Status") == "APPROVED":
                return user
        except Exception:
            pass  # fall through to 403

    raise HTTPException(
        status_code=403,
        detail="Quote authoring requires an approved account (distributor) or create_quote/author_quote.",
    )


def _party_row_to_dict(row) -> dict:
    cols = [
        "quote_party_id", "quote_header_id", "kind", "company_name",
        "first_name", "last_name", "address1", "address2", "city", "state",
        "postal_code", "country", "phone", "email", "updated_at",
    ]
    d = dict(zip(cols, row))
    d["updated_at"] = str(d["updated_at"]) if d.get("updated_at") is not None else None
    return d


def _pricing_status(pricing: list[dict], selections: dict[str, str], is_vertical: bool) -> str:
    """Honest pricing status for a line given the components we can price today.

    We price BASE_PUMP always (pump identity) and SEAL when a mechanical seal is
    configured. 'found' = all expected priceable components resolved; 'partial' =
    some resolved but at least one expected component is missing; 'call_for_price'
    = nothing priced. Full component pricing is a later milestone, so a fully
    resolved base(+seal) is reported as 'found' for what is currently priceable.
    """
    have_base = any(p.get("component", "").startswith("Base Pump") for p in pricing)
    seal_expected = bool(selections.get("SEAL_TYPE")) and not is_vertical
    have_seal = any(p.get("component") == "Seal" for p in pricing)
    if not have_base and not have_seal:
        return "call_for_price"
    if seal_expected and not have_seal:
        return "partial"
    if not have_base:
        return "partial"
    return "found"


@router_v2.post("/families/{family}/quotes")
async def create_quote(
    family: str, body: CreateQuoteRequest, request: Request,
    _auth=Depends(require_quote_authoring),
):
    """Create a quote header. Returns the quote id + number.

    U4: guarded by `create_quote` OR `author_quote` (engineer self-serve)."""
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        row = conn.cursor().execute(
            "EXEC quote.usp_CreateQuote @SiteCode=?, @CustomerName=?, "
            "@CustomerAccount=?, @CurrencyCode=?, @CreatedBy=?, @QuoteNumber=?;",
            body.site_code, body.customer_name, body.customer_account,
            body.currency_code, body.created_by, body.quote_number,
        ).fetchone()
        result = {
            "quote_header_id": row[0], "quote_number": row[1], "site_code": row[2],
            "currency_code": row[3], "status": row[4], "created_at": str(row[5]),
        }
    finally:
        conn.close()

    try:
        from src.api.audit import log_audit_event  # optional; best-effort
        from src.api.auth import AuthenticatedUser
        _who = body.created_by or "system"
        log_audit_event(
            connection_string=conn_str,
            user=AuthenticatedUser(user_id=_who, display_name=_who, email="", roles=[]),
            action="create_quote", resource_type="quote",
            resource_id=str(result["quote_header_id"]),
            details={"quote_number": result["quote_number"], "site": body.site_code},
        )
    except Exception:
        pass
    return result


@router_v2.post("/families/{family}/quotes/{quote_header_id}/lines")
async def add_quote_line(family: str, quote_header_id: int,
                         body: AddQuoteLineRequest, request: Request,
                         _auth=Depends(require_quote_authoring)):
    """Add a line to a quote from a configuration.

    Resolves the configuration through the authoritative resolve flow (identity +
    BOM + pricing), then persists a quote line anchored to the configured product
    and its Active BOM, with unit price = the base+seal total and an honest
    pricing status.
    """
    conn_str = _get_conn_str(request)

    # Reuse the one authoritative resolve flow.
    resolve_body = ResolveRequest(
        series=body.series, selections=body.selections,
        segment_codes=body.segment_codes, requested_by=body.requested_by,
    )
    resolved = await resolve_configured_product(family, resolve_body, request)

    configured_product_id = resolved.get("configured_product_id")
    unit_price = float(resolved.get("total_price") or 0.0)
    pricing = resolved.get("pricing", [])
    is_vertical = bool((resolved.get("segment_debug") or {}).get("is_vertical"))
    status = _pricing_status(pricing, body.selections, is_vertical)

    # Pricing + publication lineage persisted with the line for reproducibility.
    pricing_lineage = json.dumps({
        "components": pricing,
        "total_price": unit_price,
        "configuration_signature": resolved.get("configuration_signature"),
        "bom_signature": (resolved.get("bom") or {}).get("bom_signature"),
    }, sort_keys=True, separators=(",", ":"))

    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        pub_id, pub_version = _get_active_publication(conn_str, conn)
        row = conn.cursor().execute(
            "EXEC quote.usp_AddQuoteLine @QuoteHeaderId=?, @ConfiguredProductId=?, "
            "@SKU=?, @Quantity=?, @UnitPrice=?, @PricingStatus=?, @PricingLineage=?, "
            "@PublicationVersion=?, @PriceBookVersion=?;",
            quote_header_id, configured_product_id, resolved.get("sku"),
            body.quantity, unit_price, status, pricing_lineage,
            str(pub_version), None,
        ).fetchone()
        line = {
            "quote_line_id": row[0], "line_number": row[1], "part_number": row[2],
            "sku": row[3], "bom_header_id": row[4], "bom_signature": row[5],
            "quantity": row[6], "unit_price": float(row[7]),
            "extended_price": float(row[8]), "pricing_status": row[9],
        }
    finally:
        conn.close()

    try:
        from src.api.audit import log_audit_event
        from src.api.auth import AuthenticatedUser
        _who = body.requested_by or "system"
        log_audit_event(
            connection_string=conn_str,
            user=AuthenticatedUser(user_id=_who, display_name=_who, email="", roles=[]),
            action="add_quote_line", resource_type="quote_line",
            resource_id=str(line["quote_line_id"]),
            details={"quote": quote_header_id, "sku": line["sku"], "pn": line["part_number"]},
        )
    except Exception:
        pass
    return line


@router_v2.put("/families/{family}/quotes/{quote_header_id}/lines/{quote_line_id}")
async def update_quote_line(family: str, quote_header_id: int, quote_line_id: int,
                            body: AddQuoteLineRequest, request: Request):
    """A1: edit a DRAFT quote line in place.

    Re-resolves the (edited) configuration through the SAME authoritative resolve
    flow as add-line, then writes the refreshed PN/SKU/BOM/pricing back to the
    EXISTING line via quote.usp_UpdateQuoteLine (no duplicate line, no new quote).
    Draft-only (the proc enforces it); submitted/approved revisions are immutable.
    """
    conn_str = _get_conn_str(request)

    resolve_body = ResolveRequest(
        series=body.series, selections=body.selections,
        segment_codes=body.segment_codes, requested_by=body.requested_by,
    )
    resolved = await resolve_configured_product(family, resolve_body, request)

    configured_product_id = resolved.get("configured_product_id")
    unit_price = float(resolved.get("total_price") or 0.0)
    pricing = resolved.get("pricing", [])
    is_vertical = bool((resolved.get("segment_debug") or {}).get("is_vertical"))
    status = _pricing_status(pricing, body.selections, is_vertical)
    pricing_lineage = json.dumps({
        "components": pricing,
        "total_price": unit_price,
        "configuration_signature": resolved.get("configuration_signature"),
        "bom_signature": (resolved.get("bom") or {}).get("bom_signature"),
    }, sort_keys=True, separators=(",", ":"))

    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        pub_id, pub_version = _get_active_publication(conn_str, conn)
        try:
            row = conn.cursor().execute(
                "EXEC quote.usp_UpdateQuoteLine @QuoteLineId=?, @ConfiguredProductId=?, "
                "@SKU=?, @Quantity=?, @UnitPrice=?, @PricingStatus=?, @PricingLineage=?, "
                "@PublicationVersion=?, @PriceBookVersion=?;",
                quote_line_id, configured_product_id, resolved.get("sku"),
                body.quantity, unit_price, status, pricing_lineage,
                str(pub_version), None,
            ).fetchone()
        except pyodbc.Error as exc:
            from fastapi import HTTPException
            msg = str(exc).lower()
            if "only draft" in msg:
                raise HTTPException(status_code=409, detail="Only draft quote lines can be edited.") from exc
            if "not found" in msg:
                raise HTTPException(status_code=404, detail="Quote line not found.") from exc
            raise
        line = {
            "quote_line_id": row[0], "line_number": row[1], "part_number": row[2],
            "sku": row[3], "bom_header_id": row[4], "bom_signature": row[5],
            "quantity": row[6], "unit_price": float(row[7]),
            "extended_price": float(row[8]), "pricing_status": row[9],
        }
    finally:
        conn.close()

    try:
        from src.api.audit import log_audit_event
        from src.api.auth import AuthenticatedUser
        _who = body.requested_by or "system"
        log_audit_event(
            connection_string=conn_str,
            user=AuthenticatedUser(user_id=_who, display_name=_who, email="", roles=[]),
            action="update_quote_line", resource_type="quote_line",
            resource_id=str(line["quote_line_id"]),
            details={"quote": quote_header_id, "sku": line["sku"], "pn": line["part_number"]},
        )
    except Exception:
        pass
    return line


@router_v2.get("/families/{family}/quotes/{quote_header_id}/lines/{quote_line_id}/config")
async def get_quote_line_config(family: str, quote_header_id: int, quote_line_id: int,
                                request: Request):
    """A1: the saved configuration of a quote line, for 'Edit Configuration'.

    Returns the line's family, series, and the selections it was built from
    (parsed from the stored ConfigurationJson), so the SPA can reopen the
    configurator seeded with the exact saved selections. Additive, read-only.
    """
    del family, quote_header_id
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        row = conn.cursor().execute(
            "SELECT FamilyCode, ConfigurationJson, Quantity, PartNumber, SKU "
            "FROM quote.QuoteLine WHERE QuoteLineId = ?",
            quote_line_id,
        ).fetchone()
        if row is None:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Quote line not found.")
        family_code, config_raw, quantity, pn, sku = row
        selections: dict[str, str] = {}
        series = None
        try:
            parsed = json.loads(config_raw or "{}")
            if isinstance(parsed, dict):
                # Canonical JSON holds field->value plus "<FIELD>_CODE" entries;
                # strip the _CODE helpers and surface the plain selections.
                for k, v in parsed.items():
                    if k.endswith("_CODE"):
                        continue
                    selections[str(k)] = "" if v is None else str(v)
                series = selections.get("SERIES")
        except (ValueError, TypeError):
            pass
        return {
            "quote_line_id": quote_line_id,
            "family": family_code,
            "series": series,
            "selections": selections,
            "quantity": quantity,
            "part_number": pn,
            "sku": sku,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# A4 - governed per-grouping custom-code mirror (never edits the real PN)
# ---------------------------------------------------------------------------

class CustomCodeRequest(BaseModel):
    segment_code: str          # grouping, e.g. WET_END_OPTIONS
    spec_text: str             # the engineer's custom spec for the grouping
    selections_json: str | None = None


@router_v2.post("/families/{family}/custom-segment-codes")
async def mint_custom_segment_code(family: str, body: CustomCodeRequest, request: Request):
    """A4: mint-or-reuse a governed per-grouping custom code for a custom spec.

    The code MIRRORS the authoritative numbering (same base-36 width) but lives
    in cfg.CustomSegmentCode - it never edits the real PN or stg data. Reuse is
    family-wide by spec; minting is next-after-max(real union custom), fail-closed
    if the grouping's width space is exhausted. The spec-key is the SHA-256 of the
    normalized spec text so the same spec always resolves to the same code.
    """
    from fastapi import HTTPException
    spec_norm = " ".join((body.spec_text or "").split()).lower()
    spec_key = hashlib.sha256(spec_norm.encode()).hexdigest().upper()
    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        try:
            row = conn.cursor().execute(
                "EXEC cfg.usp_GetOrCreateCustomSegmentCode @FamilyCode=?, @SegmentCode=?, "
                "@SpecKey=?, @SpecText=?, @SelectionsJson=?, @CreatedByAppUserId=?;",
                family.upper(), body.segment_code.upper(), spec_key,
                body.spec_text, body.selections_json, None,
            ).fetchone()
        except pyodbc.Error as exc:
            msg = str(exc).lower()
            if "exhausted" in msg:
                raise HTTPException(
                    status_code=409,
                    detail=(f"The {body.segment_code} custom-code space is full at its "
                            f"numbering width; a custom code cannot be minted for this grouping."),
                ) from exc
            if "no authoritative width" in msg:
                raise HTTPException(status_code=404, detail="Unknown family/grouping for custom codes.") from exc
            raise
        return {
            "family": family.upper(),
            "segment_code": row[2],
            "spec_key": spec_key,
            "custom_code": row[0],
            "was_existing": bool(row[1]),
        }
    finally:
        conn.close()


class ResolveCustomSpecRequest(BaseModel):
    segment_code: str                 # grouping, e.g. WET_END_OPTIONS
    spec_text: str                    # the engineer's resolved custom spec
    customization_id: int | None = None   # optional A2 QuoteLineCustomization row to stamp
    selections_json: str | None = None
    app_user_id: int | None = None


@router_v2.post("/families/{family}/custom-segment-codes/resolve")
async def resolve_custom_spec(family: str, body: ResolveCustomSpecRequest, request: Request):
    """D-R2b: engineer resolves a grouping's custom spec -> mints-or-reuses the
    governed per-grouping custom code (family-wide reuse by spec) and stamps it
    onto the A2 customization row (if supplied). The returned custom_code then
    occupies the grouping's PN segment slot at its native width (D-R2a) for this
    and every identical custom build (reuse). Same spec-key normalization as the
    mint endpoint, so a spec resolved here reuses a code minted anywhere."""
    from fastapi import HTTPException
    spec_norm = " ".join((body.spec_text or "").split()).lower()
    spec_key = hashlib.sha256(spec_norm.encode()).hexdigest().upper()
    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        try:
            row = conn.cursor().execute(
                "EXEC cfg.usp_ResolveCustomSpec @FamilyCode=?, @SegmentCode=?, @SpecKey=?, "
                "@SpecText=?, @SelectionsJson=?, @CustomizationId=?, @AppUserId=?;",
                family.upper(), body.segment_code.upper(), spec_key, body.spec_text,
                body.selections_json, body.customization_id, body.app_user_id,
            ).fetchone()
        except pyodbc.Error as exc:
            msg = str(exc).lower()
            if "exhausted" in msg:
                raise HTTPException(
                    status_code=409,
                    detail=(f"The {body.segment_code} custom-code space is full at its "
                            f"numbering width; a custom code cannot be minted for this grouping."),
                ) from exc
            if "no authoritative width" in msg:
                raise HTTPException(
                    status_code=409,
                    detail=(f"{body.segment_code} has no numbering width yet (e.g. seal, "
                            f"pending engineering); the custom spec is captured but a reusable "
                            f"code cannot be minted until the grouping is numbered."),
                ) from exc
            raise
        return {
            "family": family.upper(),
            "segment_code": row[2],
            "spec_key": spec_key,
            "custom_code": row[0],
            "was_existing": bool(row[1]),
            "customization_id": body.customization_id,
        }
    finally:
        conn.close()


@router_v2.get("/families/{family}/custom-segment-codes")
async def list_custom_segment_codes(family: str, request: Request, segment_code: str | None = None):
    """A4: the custom-code library for a family (optionally one grouping)."""
    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(
            "EXEC cfg.usp_ListCustomSegmentCodes @FamilyCode=?, @SegmentCode=?;",
            family.upper(), segment_code.upper() if segment_code else None,
        )
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()
    return {"custom_codes": [
        {"custom_segment_code_id": r["CustomSegmentCodeId"], "family": r["FamilyCode"],
         "segment_code": r["SegmentCode"], "width": r["Width"], "custom_code": r["SegmentValue"],
         "spec_text": r["SpecText"], "first_seen_at": str(r["FirstSeenAt"])}
        for r in rows]}


# ---------------------------------------------------------------------------
# A3 - unresolved items: C/F lines + customization requests force review
# ---------------------------------------------------------------------------

@router_v2.get("/families/{family}/quotes/{quote_header_id}/unresolved")
async def quote_unresolved_items(family: str, quote_header_id: int, request: Request):
    """A3: the explicit list of items that REQUIRE engineering review.

    An unresolved item is any quote line whose pricing_status is not 'found'
    (i.e. partial / call_for_price / not_found - a Contact-Factory value that must
    NOT be treated as a completed value or an approved $0), plus every
    per-grouping customization request on the quote. The response drives the
    pre-submit warning and the 'needs review' gate; it never prices a C/F item.
    """
    del family
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        quote = _fetch_quote(conn, quote_header_id)
        if not quote:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Quote not found")
        cur = conn.cursor()
        cur.execute("EXEC quote.usp_ListQuoteCustomizations @QuoteHeaderId=?;", quote_header_id)
        ccols = [c[0] for c in cur.description]
        customs = [dict(zip(ccols, r)) for r in cur.fetchall()]
    finally:
        conn.close()

    items: list[dict] = []
    for ln in quote["lines"]:
        status = (ln.get("PricingStatus") or "").lower()
        if status and status != "found":
            items.append({
                "kind": "pricing",
                "line_number": ln.get("LineNumber"),
                "quote_line_id": ln.get("QuoteLineId"),
                "part_number": ln.get("PartNumber"),
                "pricing_status": ln.get("PricingStatus"),
                "detail": "Contact-Factory / unpriced component — requires engineering review.",
            })
    for c in customs:
        items.append({
            "kind": "customization",
            "line_number": c.get("LineNumber"),
            "quote_line_id": c.get("QuoteLineId"),
            "grouping": c.get("Grouping"),
            "field_code": c.get("FieldCode"),
            "requested_change": c.get("RequestedChange"),
            "detail": "Customization request — requires engineering review.",
        })

    return {
        "quote_header_id": quote_header_id,
        "requires_review": len(items) > 0,
        "unresolved_count": len(items),
        "items": items,
    }


# ---------------------------------------------------------------------------
# A2 - per-grouping customization requests on a draft quote line
# ---------------------------------------------------------------------------

class CustomizationRequest(BaseModel):
    grouping: str
    field_code: str | None = None
    current_value: str | None = None
    requested_change: str
    notes: str | None = None


def _customization_row(row) -> dict:
    return {
        "customization_id": row[0], "quote_line_id": row[1], "grouping": row[2],
        "field_code": row[3], "current_value": row[4], "requested_change": row[5],
        "notes": row[6], "revision_no": row[7], "created_at": str(row[8]),
        # Present only on the list procs (sql/37); Add/Update return 9 columns.
        "resolved_custom_code": row[9] if len(row) > 9 else None,
        "resolved_at": str(row[11]) if len(row) > 11 and row[11] is not None else None,
    }


@router_v2.get("/families/{family}/quotes/{quote_header_id}/customizations")
async def list_quote_customizations(family: str, quote_header_id: int, request: Request):
    """A2: all customization requests across a quote's lines."""
    del family
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("EXEC quote.usp_ListQuoteCustomizations @QuoteHeaderId=?;", quote_header_id)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()
    return {"customizations": [
        {"customization_id": r["CustomizationId"], "quote_line_id": r["QuoteLineId"],
         "line_number": r["LineNumber"], "grouping": r["Grouping"], "field_code": r["FieldCode"],
         "current_value": r["CurrentValue"], "requested_change": r["RequestedChange"],
         "notes": r["Notes"], "revision_no": r["RevisionNo"], "created_at": str(r["CreatedAt"]),
         "resolved_custom_code": r.get("ResolvedCustomCode"),
         "resolved_at": str(r["ResolvedAt"]) if r.get("ResolvedAt") is not None else None}
        for r in rows]}


@router_v2.get("/families/{family}/quotes/{quote_header_id}/lines/{quote_line_id}/customizations")
async def list_line_customizations(family: str, quote_header_id: int, quote_line_id: int,
                                   request: Request):
    """A2: customization requests for a single line."""
    del family, quote_header_id
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        rows = conn.cursor().execute(
            "EXEC quote.usp_ListQuoteLineCustomizations @QuoteLineId=?;", quote_line_id
        ).fetchall()
        return {"customizations": [_customization_row(r) for r in rows]}
    finally:
        conn.close()


def _run_customization(request, proc_sql, params):
    from fastapi import HTTPException
    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        try:
            return conn.cursor().execute(proc_sql, *params).fetchone()
        except pyodbc.Error as exc:
            msg = str(exc).lower()
            if "only" in msg and "draft" in msg:
                raise HTTPException(status_code=409, detail="Customizations can only be edited on a draft quote.") from exc
            if "not found" in msg:
                raise HTTPException(status_code=404, detail="Not found.") from exc
            raise
    finally:
        conn.close()


@router_v2.post("/families/{family}/quotes/{quote_header_id}/lines/{quote_line_id}/customizations",
                status_code=201)
async def add_line_customization(family: str, quote_header_id: int, quote_line_id: int,
                                 body: CustomizationRequest, request: Request):
    """A2: add a customization request to a draft line (supports many per grouping)."""
    del family, quote_header_id
    row = _run_customization(
        request,
        "EXEC quote.usp_AddQuoteLineCustomization @QuoteLineId=?, @Grouping=?, "
        "@FieldCode=?, @CurrentValue=?, @RequestedChange=?, @Notes=?;",
        (quote_line_id, body.grouping, body.field_code, body.current_value,
         body.requested_change, body.notes),
    )
    return _customization_row(row)


@router_v2.put("/families/{family}/quotes/{quote_header_id}/customizations/{customization_id}")
async def update_line_customization(family: str, quote_header_id: int, customization_id: int,
                                    body: CustomizationRequest, request: Request):
    """A2: edit a customization request (draft-only)."""
    del family, quote_header_id
    row = _run_customization(
        request,
        "EXEC quote.usp_UpdateQuoteLineCustomization @CustomizationId=?, @Grouping=?, "
        "@FieldCode=?, @CurrentValue=?, @RequestedChange=?, @Notes=?;",
        (customization_id, body.grouping, body.field_code, body.current_value,
         body.requested_change, body.notes),
    )
    return _customization_row(row)


@router_v2.delete("/families/{family}/quotes/{quote_header_id}/customizations/{customization_id}")
async def remove_line_customization(family: str, quote_header_id: int, customization_id: int,
                                    request: Request):
    """A2: remove a customization request (draft-only)."""
    del family, quote_header_id
    row = _run_customization(
        request,
        "EXEC quote.usp_RemoveQuoteLineCustomization @CustomizationId=?;",
        (customization_id,),
    )
    return {"quote_line_id": row[0], "remaining": row[1]}


@router_v2.delete("/families/{family}/quotes/{quote_header_id}/lines/{quote_line_id}")
async def remove_quote_line(family: str, quote_header_id: int, quote_line_id: int,
                            request: Request):
    """A1: remove a DRAFT quote line (and compact line numbers). Draft-only."""
    del family, quote_header_id
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        try:
            row = conn.cursor().execute(
                "EXEC quote.usp_RemoveQuoteLine @QuoteLineId=?;", quote_line_id
            ).fetchone()
        except pyodbc.Error as exc:
            from fastapi import HTTPException
            msg = str(exc).lower()
            if "only draft" in msg:
                raise HTTPException(status_code=409, detail="Only draft quote lines can be removed.") from exc
            if "not found" in msg:
                raise HTTPException(status_code=404, detail="Quote line not found.") from exc
            raise
        return {"quote_header_id": row[0], "remaining_lines": row[1]}
    finally:
        conn.close()


def _fetch_quote(conn, quote_header_id: int) -> dict:
    """Fetch a quote (header + lines) via quote.usp_GetQuote into a dict."""
    cur = conn.cursor()
    cur.execute("EXEC quote.usp_GetQuote @QuoteHeaderId=?;", quote_header_id)
    hcols = [c[0] for c in cur.description]
    hrow = cur.fetchone()
    if hrow is None:
        return {}
    header = dict(zip(hcols, hrow))
    cur.nextset()
    lcols = [c[0] for c in cur.description]
    lines = [dict(zip(lcols, r)) for r in cur.fetchall()]
    return {"header": header, "lines": lines}


def _quote_to_document(quote: dict) -> dict:
    """Build the deterministic, reproducible quote document (structured + text).

    Same persisted quote -> same document. No Excel/COM. The Excel formal-quote
    template render is a later milestone.
    """
    h = quote["header"]
    currency = h.get("CurrencyCode") or "USD"
    lines_out = []
    total = 0.0
    for ln in quote["lines"]:
        ext = float(ln.get("ExtendedPrice") or 0.0)
        total += ext
        lines_out.append({
            "quote_line_id": ln.get("QuoteLineId"),
            "line_number": ln.get("LineNumber"),
            "part_number": ln.get("PartNumber"),
            "sku": ln.get("SKU"),
            "family": ln.get("FamilyCode"),
            "quantity": ln.get("Quantity"),
            "unit_price": float(ln.get("UnitPrice") or 0.0),
            "extended_price": ext,
            "pricing_status": ln.get("PricingStatus"),
            "bom_signature": ln.get("BOMSignature"),
            "publication_version": ln.get("PublicationVersion"),
        })

    doc = {
        "quote_number": h.get("QuoteNumber"),
        "customer_name": h.get("CustomerName"),
        "customer_account": h.get("CustomerAccount"),
        "site_code": h.get("SiteCode"),
        "currency": currency,
        "status": h.get("Status"),
        "lines": lines_out,
        "total_price": total,
        "line_count": len(lines_out),
    }

    # Deterministic plain-text rendering (stable field order, no timestamps).
    txt = []
    txt.append(f"QUOTE {doc['quote_number']}   Site: {doc['site_code']}   Currency: {currency}")
    if doc["customer_name"]:
        txt.append(f"Customer: {doc['customer_name']}"
                   + (f" ({doc['customer_account']})" if doc["customer_account"] else ""))
    txt.append("-" * 72)
    txt.append(f"{'#':>2}  {'Part Number':<34} {'Qty':>4} {'Unit':>12} {'Ext':>12}  Status")
    for l in lines_out:
        txt.append(f"{l['line_number']:>2}  {l['part_number']:<34} {l['quantity']:>4} "
                   f"{l['unit_price']:>12.2f} {l['extended_price']:>12.2f}  {l['pricing_status']}")
    txt.append("-" * 72)
    txt.append(f"{'TOTAL':>54} {total:>12.2f} {currency}")
    doc["rendered_text"] = "\n".join(txt)
    return doc


@router_v2.get("/families/{family}/quotes/{quote_header_id}")
async def get_quote(family: str, quote_header_id: int, request: Request):
    """Return the persisted quote as a structured, rendered document."""
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        quote = _fetch_quote(conn, quote_header_id)
    finally:
        conn.close()
    if not quote:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Quote not found")
    return _quote_to_document(quote)


@router_v2.get("/families/{family}/quotes")
async def list_quotes(family: str, request: Request):
    """List persisted quotes (header + line_count + total), newest first.

    Phase C (CPQ Quotes UI). Additive, read-only: backed by the new
    quote.usp_ListQuotes proc over the existing quote tables. Quotes are not
    family-scoped in the schema (a quote can carry lines from either family), so
    the `family` path segment is accepted for URL consistency with the other
    endpoints but does not filter - the full quote list is returned. No existing
    endpoint or response shape changes.
    """
    conn_str = _get_conn_str(request)
    conn = pyodbc.connect(conn_str, autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("EXEC quote.usp_ListQuotes;")
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()
    quotes = [
        {
            "quote_header_id": r.get("QuoteHeaderId"),
            "quote_number": r.get("QuoteNumber"),
            "customer_name": r.get("CustomerName"),
            "customer_account": r.get("CustomerAccount"),
            "site_code": r.get("SiteCode"),
            "currency_code": r.get("CurrencyCode"),
            "status": r.get("Status"),
            "created_at": str(r.get("CreatedAt")) if r.get("CreatedAt") is not None else None,
            "created_by": r.get("CreatedBy"),
            "line_count": int(r.get("LineCount") or 0),
            "total_price": float(r.get("TotalPrice") or 0.0),
        }
        for r in rows
    ]
    return {"quotes": quotes, "count": len(quotes)}


# ---------------------------------------------------------------------------
# U4 — Quote customer party (contact + ship-to)
# ---------------------------------------------------------------------------

@router_v2.put("/quotes/{quote_header_id}/parties/{kind}")
async def upsert_quote_party(
    quote_header_id: int, kind: str, body: QuotePartyRequest, request: Request,
    _auth=Depends(require_quote_authoring),
):
    """U4: upsert ONE customer party (CONTACT or SHIP_TO) on a quote. Draft-only
    (the proc enforces it). Guarded by create_quote OR author_quote."""
    from fastapi import HTTPException

    kind_u = (kind or "").upper()
    if kind_u not in ("CONTACT", "SHIP_TO"):
        raise HTTPException(status_code=400, detail="kind must be CONTACT or SHIP_TO.")

    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        try:
            row = conn.cursor().execute(
                "EXEC quote.usp_UpsertQuoteParty @QuoteHeaderId=?, @Kind=?, "
                "@CompanyName=?, @FirstName=?, @LastName=?, @Address1=?, @Address2=?, "
                "@City=?, @State=?, @PostalCode=?, @Country=?, @Phone=?, @Email=?;",
                quote_header_id, kind_u, body.company_name, body.first_name,
                body.last_name, body.address1, body.address2, body.city, body.state,
                body.postal_code, body.country, body.phone, body.email,
            ).fetchone()
        except pyodbc.Error as exc:
            msg = str(exc).lower()
            if "quote not found" in msg:
                raise HTTPException(status_code=404, detail="Quote not found.") from exc
            if "only draft" in msg:
                raise HTTPException(
                    status_code=409,
                    detail="Only draft quotes can have their customer party edited.",
                ) from exc
            raise
        return _party_row_to_dict(row)
    finally:
        conn.close()


@router_v2.get("/quotes/{quote_header_id}/parties")
async def get_quote_parties(quote_header_id: int, request: Request):
    """U4: the 0-2 customer party rows (CONTACT, SHIP_TO) for a quote."""
    conn = pyodbc.connect(_get_conn_str(request), autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("EXEC quote.usp_GetQuoteParties @QuoteHeaderId=?;", quote_header_id)
        rows = cur.fetchall()
    finally:
        conn.close()
    return {"parties": [_party_row_to_dict(r) for r in rows]}
