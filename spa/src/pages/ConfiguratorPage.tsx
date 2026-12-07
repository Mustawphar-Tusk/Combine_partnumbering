import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type {
  FieldGroup,
  Me,
  QuoteListItem,
  ResolveResponse,
  ResolveStateResponse,
} from "../api/types";
import { money, titleize } from "../format";
import {
  setDraft,
  getDraft,
  getEditContext,
  setEditContext,
  getSeedContext,
  setSeedContext,
  type EditContext,
  type PendingCustom,
} from "../draft";
import { CustomRequestModal } from "../components/CustomRequestModal";
import { PendingCustomModal } from "../components/PendingCustomModal";

const FAMILIES = ["FYBROC", "DEAN"] as const;

// Dean numbering-segment -> its member fields (mirror of SEGMENT_FIELD_ORDER in
// src/api/dean_identifier.py). Used to flag the owning segment custom when a
// field's Custom (C/F) option is chosen, and to find the grouping for the
// customization pop-up. Seal fields map to SEAL_TYPE (no numbering width yet ->
// the engineer resolve returns 409 "code deferred", spec still captured).
const SEGMENT_FIELDS: Record<string, string[]> = {
  WET_END_OPTIONS: [
    "PUMP_MATERIAL", "CASING_MATERIAL", "CASING_DRAIN", "CASING_TAPS",
    "CASING_GASKET", "FLANGE_CONFIGURATION", "SPOT_FACING", "CASING_WEAR_RING",
    "CASING_MOUNTING", "SEAL_CHAMBER_CONFIG",
  ],
  IMPELLER_OPTIONS: ["IMPELLER_BALANCE", "IMPELLER_MATERIAL", "IMPELLER_WEAR_RING_MATERIAL"],
  POWER_FRAME_OPTIONS: [
    "SHAFT_CONFIGURATION", "SHAFT_MATERIAL", "BEARING_LUBRICATION", "BEARING_SEAL",
    "OILER_OPTIONS", "SIGHT_GLASS", "BEARING_FRAME_COOLING", "MAGNETIC_DRAIN",
    "EXPANSION_CHAMBER", "COUPLING_TYPE", "COUPLING_GUARD",
  ],
  BASEPLATE_OPTIONS: [
    "BASEPLATE_TYPE", "DRIP_PAN", "ALIGNMENT_LUGS", "LIFTING_LUGS",
    "LEVELLING_SCREWS", "GROUNDING_LUG", "GROUT_HOLE", "ISOLATION_PADS", "STILTS",
  ],
  FLUSH_PLAN: [
    "FLUSH_PLAN", "FLUSH_PLAN_ROUTING", "FLUSH_CONNECTIONS",
    "FLUSH_TEMPERATURE_RANGE", "FLUSH_COOLING_MEDIA",
  ],
  SEAL_TYPE: [
    "SEAL_OPTION", "SEAL_MANUFACTURER", "SEAL_CONFIGURATION", "SEAL_TYPE",
    "GLAND_TYPE", "SHAFT_SLEEVE_MATERIAL",
    "INBOARD_ROTATING_FACE_MATERIAL", "INBOARD_STATIONARY_FACE_MATERIAL",
    "INBOARD_ELASTOMER", "INBOARD_HARDWARE_MATERIAL",
    "OUTBOARD_ROTATING_FACE_MATERIAL", "OUTBOARD_STATIONARY_FACE_MATERIAL",
    "OUTBOARD_ELASTOMERS", "OUTBOARD_HARDWARE_MATERIAL",
  ],
};
const SEGMENT_FOR_FIELD: Record<string, string> = Object.fromEntries(
  Object.entries(SEGMENT_FIELDS).flatMap(([seg, fields]) => fields.map((f) => [f, seg])),
);

export function ConfiguratorPage({ me }: { me: Me }) {
  const [family, setFamily] = useState<string>("FYBROC");
  const [seriesList, setSeriesList] = useState<string[]>([]);
  const [series, setSeries] = useState<string>("");
  const [state, setState] = useState<ResolveStateResponse | null>(null);
  const [resolved, setResolved] = useState<ResolveResponse | null>(null);
  const [activeGroup, setActiveGroup] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A1: edit context (set when arriving via "Edit Configuration" on a draft line).
  const [edit, setEdit] = useState<EditContext | null>(() => getEditContext());
  // Lookup→configure: seed a NEW configuration from a looked-up pump (consumed once).
  const [seed] = useState(() => (getEditContext() ? null : getSeedContext()));
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  // "Add to a quote" (new-config mode): quote picker + quantity.
  const [quotes, setQuotes] = useState<QuoteListItem[]>([]);
  const [targetQuote, setTargetQuote] = useState<string>("__new");
  const [addQty, setAddQty] = useState(1);
  const [addingToQuote, setAddingToQuote] = useState(false);
  // A2: which grouping's customization modal is open (edit mode only).
  const [customGroup, setCustomGroup] = useState<string | null>(null);
  // Custom flags ('<SEGMENT>__CUSTOM') live HERE, not in the server selections:
  // resolve-state drops unknown keys, so they must be re-merged into every
  // resolve / save call or the PN placeholder + review gate would be lost.
  const customFlags = useRef<Record<string, string>>({});
  // Fresh-config (no quote line yet) custom requests, saved when the line is added.
  const [pending, setPending] = useState<PendingCustom[]>([]);
  const pendingRef = useRef<PendingCustom[]>([]);
  const [pendingGroup, setPendingGroup] = useState<string | null>(null);
  const navigate = useNavigate();
  const seq = useRef(0);
  const bootstrapped = useRef(false);

  // Load the series list when the family changes.
  useEffect(() => {
    let cancelled = false;
    // Reset the in-progress config on a genuine family change, but NOT while an
    // edit or lookup-seed bootstrap is seeding family/series/selections itself.
    const hasContext = !!(edit || seed);
    if (!hasContext) {
      setSeries("");
      setState(null);
      setResolved(null);
    }
    api
      .getSeriesList(family)
      .then((list) => !cancelled && setSeriesList(list))
      .catch((e) => !cancelled && setError(String(e.message || e)));
    return () => {
      cancelled = true;
    };
  }, [family]);

  // A1: when launched to edit a draft line, seed family/series/selections once.
  useEffect(() => {
    if (!edit || bootstrapped.current) return;
    bootstrapped.current = true;
    setFamily(edit.family);
    setSeries(edit.series);
    setActiveGroup(0);
    // Restore the custom flags from the line's saved customization requests
    // (grouping = numbering-segment code) before the first resolve.
    api
      .listLineCustomizations(edit.family, edit.quoteHeaderId, edit.quoteLineId)
      .then((r) => {
        for (const c of r.customizations) customFlags.current[c.grouping + "__CUSTOM"] = "1";
      })
      .catch(() => undefined)
      .finally(() =>
        runResolveState(edit.series, edit.selections, undefined, edit.family),
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [edit]);

  // Lookup→configure: seed a NEW configuration from a looked-up pump, once.
  // Starts a normal (non-edit) config so the user can tweak and add it to a quote.
  useEffect(() => {
    if (!seed || edit || bootstrapped.current) return;
    bootstrapped.current = true;
    setSeedContext(null); // consume once
    setFamily(seed.family);
    setSeries(seed.series);
    setActiveGroup(0);
    runResolveState(seed.series, seed.selections, undefined, seed.family);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);

  const runResolveState = useCallback(
    async (
      nextSeries: string,
      selections: Record<string, string>,
      changedField?: string,
      familyOverride?: string,
    ) => {
      if (!nextSeries) return;
      const fam = familyOverride || family;
      const mine = ++seq.current;
      setLoading(true);
      setError(null);
      try {
        const st = await api.resolveState(fam, {
          series: nextSeries,
          selections,
          changed_field: changedField ?? null,
        });
        if (mine !== seq.current) return;
        setState(st);
        // Resolve PN/SKU/price from the full selection set (include SERIES).
        runResolve(
          nextSeries,
          { SERIES: nextSeries, ...st.selections, ...customFlags.current },
          fam,
        );
      } catch (e) {
        if (mine !== seq.current) return;
        setError(e instanceof ApiError ? String(e.detail || e.message) : String(e));
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    },
    [family],
  );

  const runResolve = useCallback(
    async (nextSeries: string, selections: Record<string, string>, familyOverride?: string) => {
      const fam = familyOverride || family;
      try {
        const r = await api.resolve(fam, { series: nextSeries, selections });
        setResolved(r);
        // Publish the current resolvable config so the Quotes workspace can add it.
        setDraft({
          family: fam,
          series: nextSeries,
          selections,
          part_number: r.part_number,
          sku: r.sku,
          total_price: r.total_price,
          customizations: pendingRef.current,
        });
      } catch {
        // resolve can legitimately fail when the config isn't resolvable yet
        // (e.g. conflicts). Keep the state; just clear the plate.
        setResolved(null);
        setDraft(null);
      }
    },
    [family],
  );

  // A1: save the current (edited) configuration back to the draft line in place.
  async function saveEdit() {
    if (!edit || !state) return;
    setSaving(true);
    setError(null);
    setSavedMsg(null);
    try {
      await api.updateQuoteLine(edit.family, edit.quoteHeaderId, edit.quoteLineId, {
        series: edit.series,
        selections: { SERIES: edit.series, ...state.selections, ...customFlags.current },
        quantity: edit.quantity || 1,
        requested_by: me.user.email || me.user.display_name || "distributor",
      });
      setEditContext(null);
      setSavedMsg("Saved to the quote.");
      navigate(`/quotes/${edit.quoteHeaderId}`);
    } catch (e) {
      setError(e instanceof ApiError ? String(e.detail || e.message) : String(e));
    } finally {
      setSaving(false);
    }
  }

  function cancelEdit() {
    setEditContext(null);
    setEdit(null);
    const target = edit ? `/quotes/${edit.quoteHeaderId}` : "/";
    navigate(target);
  }

  // Load existing DRAFT quotes for the "Add to a quote" picker (new-config mode).
  useEffect(() => {
    if (edit) return;
    api
      .listQuotes(family || "FYBROC")
      .then((r) => setQuotes(r.quotes.filter((q) => q.status === "Draft")))
      .catch(() => setQuotes([]));
  }, [edit, family, savedMsg]);

  // Add the current resolved configuration as a line to a new or existing quote.
  async function addToQuote() {
    if (!resolved || !state || !series) return;
    setAddingToQuote(true);
    setError(null);
    setSavedMsg(null);
    try {
      let quoteId: number;
      if (targetQuote === "__new") {
        const site = family === "DEAN" ? "IND" : "TEL";
        const q = await api.createQuote(family, { site_code: site });
        quoteId = q.quote_header_id;
      } else {
        quoteId = Number(targetQuote);
      }
      const line = await api.addQuoteLine(family, quoteId, {
        series,
        selections: { SERIES: series, ...state.selections, ...customFlags.current },
        quantity: Math.max(1, addQty),
        requested_by: me.user.email || me.user.display_name || "configurator",
      });
      // Persist the custom-spec requests captured before the line existed; they
      // force engineering review when the quote is submitted.
      for (const c of pendingRef.current) {
        await api.addLineCustomization(family, quoteId, line.quote_line_id, {
          grouping: c.grouping,
          field_code: c.field_code,
          current_value: c.current_value,
          requested_change: c.requested_change,
          notes: c.notes,
        });
      }
      pendingRef.current = [];
      setPending([]);
      customFlags.current = {};
      setDraft(null); // consumed into the quote
      navigate(`/quotes/${quoteId}`);
    } catch (e) {
      setError(e instanceof ApiError ? String(e.detail || e.message) : String(e));
    } finally {
      setAddingToQuote(false);
    }
  }

  function onSeriesChange(s: string) {
    customFlags.current = {};
    pendingRef.current = [];
    setPending([]);
    setSeries(s);
    setActiveGroup(0);
    runResolveState(s, {}); // empty -> STD seed
  }

  function onFieldChange(field: string, value: string) {
    if (!state) return;
    const next = { ...state.selections };
    if (value === "") delete next[field];
    else next[field] = value;

    // Dean custom-spec lifecycle (D-R2c): choosing the Custom option (loaded as
    // 'C/F') for a field flags the owning numbering segment custom via the
    // reserved '<SEGMENT>__CUSTOM' key, so the PN shows the placeholder and the
    // line forces engineering review. In edit mode (line context) we also open
    // the per-grouping customization pop-up to capture the spec text.
    const seg = SEGMENT_FOR_FIELD[field];
    if (seg) {
      const flagKey = seg + "__CUSTOM";
      const isCustomPick = String(value).trim().toUpperCase() === "C/F";
      if (isCustomPick) {
        customFlags.current[flagKey] = "1";
        // Open the pop-up: edit mode persists to the line; a fresh config holds
        // the request until the line is added to a quote.
        if (edit) setCustomGroup(seg);
        else setPendingGroup(seg);
      } else {
        // No remaining custom field in this segment -> clear the flag (and drop
        // any not-yet-saved requests for it).
        const anyCustom = (SEGMENT_FIELDS[seg] || []).some(
          (f) => String((f === field ? value : next[f]) || "").toUpperCase() === "C/F",
        );
        if (!anyCustom) {
          delete customFlags.current[flagKey];
          if (!edit) syncPending(pendingRef.current.filter((c) => c.grouping !== seg));
        }
      }
    }
    runResolveState(series, next, field);
  }

  // Keep the pending custom requests in state, the ref used by resolve, and the
  // shared draft (so the quote workspace can persist them) in sync.
  function syncPending(items: PendingCustom[]) {
    pendingRef.current = items;
    setPending(items);
    const d = getDraft();
    if (d) setDraft({ ...d, customizations: items });
  }

  const groups: FieldGroup[] =
    state && state.field_groups.length
      ? state.field_groups
      : state
        ? [
            {
              group: "Configuration",
              fields: state.ordered_fields.map((f) => ({ field: f, placeholder: false })),
            },
          ]
        : [];
  const conflictByField = new Map((state?.conflicts || []).map((c) => [c.field, c]));

  return (
    <>
      <div className="card">
        <div className="row" style={{ gap: 16, flexWrap: "wrap" }}>
          <div className="field" style={{ margin: 0, minWidth: 160 }}>
            <label htmlFor="family">Family</label>
            <select id="family" value={family} onChange={(e) => setFamily(e.target.value)}>
              {FAMILIES.map((f) => (
                <option key={f} value={f}>
                  {titleize(f)}
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ margin: 0, minWidth: 200 }}>
            <label htmlFor="series">Series</label>
            <select id="series" value={series} onChange={(e) => onSeriesChange(e.target.value)}>
              <option value="">— Select series —</option>
              {seriesList.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          {loading && <span className="muted">Resolving…</span>}
        </div>
        {error && <div className="notice err" style={{ marginTop: 12 }}>{error}</div>}
        {savedMsg && <div className="notice ok" style={{ marginTop: 12 }}>{savedMsg}</div>}
        {edit && (
          <div className="notice" style={{ marginTop: 12 }}>
            <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <span>
                Editing line {edit.quoteLineId} of quote {edit.quoteHeaderId}. Change permitted
                selections, then save back to the draft.
              </span>
              <span className="row" style={{ gap: 8 }}>
                <button className="btn" onClick={saveEdit} disabled={saving || !resolved}>
                  {saving ? "Saving…" : "Save to quote"}
                </button>
                <button className="btn secondary" onClick={cancelEdit} disabled={saving}>
                  Cancel
                </button>
              </span>
            </div>
          </div>
        )}
      </div>

      {state && (
        <>
          {/* Spec-number plate across the top (reference layout). */}
          <SpecPlate resolved={resolved} />

          <div className="cfg">
            {/* Left: grouped selection summary. */}
            <aside className="summary">
              <h2>Configuration</h2>
              {groups.map((g, i) => (
                <div key={g.group} className={"sgroup" + (i === activeGroup ? " on" : "")}>
                  <h3>
                    <button
                      className="navlink"
                      style={{ padding: 0, background: "none" }}
                      onClick={() => setActiveGroup(i)}
                    >
                      {g.group}
                    </button>
                  </h3>
                  {g.fields.map((gf) => {
                    const v = gf.placeholder ? "C/F" : state.selections[gf.field];
                    return (
                      <div key={gf.field} className={"srow" + (gf.placeholder ? " custom" : "")}>
                        <span className="sl">{titleize(gf.field)}</span>
                        <span className="sv">{v || "—"}</span>
                      </div>
                    );
                  })}
                </div>
              ))}
            </aside>

            {/* Right: options for the active group (radio-style rows). */}
            <section className="opts">
              <div className="gtabs">
                {groups.map((g, i) => (
                  <button
                    key={g.group}
                    className={"gtab" + (i === activeGroup ? " on" : "")}
                    onClick={() => setActiveGroup(i)}
                  >
                    {g.group}
                  </button>
                ))}
              </div>

              {groups[activeGroup] && (() => {
                // Map this presentation group to the numbering segment of its
                // first field that belongs to one (so the customization pop-up +
                // the __CUSTOM flag use the real grouping key).
                const segField = groups[activeGroup].fields
                  .map((f) => f.field)
                  .find((f) => SEGMENT_FOR_FIELD[f]);
                const seg = segField ? SEGMENT_FOR_FIELD[segField] : null;
                if (!seg) return null;
                return (
                  <div className="row" style={{ marginBottom: 12 }}>
                    <button
                      className="btn amber"
                      onClick={() => {
                        customFlags.current[seg + "__CUSTOM"] = "1";
                        if (edit) setCustomGroup(seg);
                        else setPendingGroup(seg);
                        if (state) runResolveState(series, state.selections);
                      }}
                    >
                      Custom — request a customization ({seg.replace(/_/g, " ").toLowerCase()})
                    </button>
                  </div>
                );
              })()}

              {groups[activeGroup]?.fields.map((gf) => {
                const fc = gf.field;
                if (gf.placeholder) {
                  return (
                    <div className="cfield" key={fc}>
                      <h3>{titleize(fc)}</h3>
                      <div className="opt is-custom on" aria-disabled>
                        <span className="radio" />
                        <span className="ov">Contact Factory (C/F)</span>
                      </div>
                    </div>
                  );
                }
                const opts = state.allowable_options[fc] || [];
                const value = state.selections[fc] ?? "";
                const std = state.standard_defaults[fc];
                const conflict = conflictByField.get(fc);
                return (
                  <div className="cfield" key={fc}>
                    <h3>
                      {titleize(fc)}
                      {conflict && <span className="amber-t"> ⚠ conflict</span>}
                    </h3>
                    <div className="radios">
                      {opts.map((o) => {
                        const on = value === o;
                        return (
                          <button
                            key={o}
                            className={"opt" + (on ? " on" : "")}
                            onClick={() => onFieldChange(fc, on ? "" : o)}
                          >
                            <span className="radio" />
                            <span className="ov">
                              {o}
                              {std && o === std ? <em className="std">STD</em> : null}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                    {conflict && (
                      <span className="why err">
                        Conflicts with{" "}
                        {conflict.conflicts_with.map(titleize).join(", ") || "other selections"}.
                        {conflict.recommended.length
                          ? ` Try: ${conflict.recommended.slice(0, 6).join(", ")}`
                          : " No compatible option for this combination."}
                      </span>
                    )}
                  </div>
                );
              })}
            </section>
          </div>

          {/* New-config mode: clear next step — add this pump to a quote. */}
          {!edit && (
            <section className="addbar" style={{ marginTop: "1rem" }}>
              <div style={{ justifyContent: "space-between" }}>
                <div>
                  <span className="lbl">This configuration</span>
                  {resolved ? (
                    <span className="sub">
                      <b className="mono">{resolved.part_number}</b> · SKU {resolved.sku} ·{" "}
                      {money(resolved.total_price)}
                      {resolved.component_pricing.some((c) => c.status !== "found")
                        ? " (some items Contact Factory)"
                        : ""}
                    </span>
                  ) : (
                    <span className="sub">
                      Resolve a complete, conflict-free configuration to add it to a quote.
                    </span>
                  )}
                </div>
              </div>
              <div>
                <span className="lbl">Add to a quote</span>
                <select
                  className="in"
                  style={{ width: "auto", minWidth: 220 }}
                  value={targetQuote}
                  onChange={(e) => setTargetQuote(e.target.value)}
                  aria-label="Target quote"
                >
                  <option value="__new">+ New quote</option>
                  {quotes.map((q) => (
                    <option key={q.quote_header_id} value={q.quote_header_id}>
                      {q.quote_number}
                      {q.customer_name ? ` — ${q.customer_name}` : ""}
                    </option>
                  ))}
                </select>
                <div className="field" style={{ margin: 0, width: 80 }}>
                  <label htmlFor="add-qty">Qty</label>
                  <input
                    id="add-qty"
                    type="number"
                    min={1}
                    value={addQty}
                    onChange={(e) => setAddQty(Math.max(1, Number(e.target.value) || 1))}
                  />
                </div>
                <button
                  className="btn primary"
                  onClick={addToQuote}
                  disabled={!resolved || addingToQuote}
                  title={!resolved ? "Resolve a complete configuration first" : ""}
                >
                  {addingToQuote ? "Adding…" : "Add to quote"}
                </button>
              </div>
            </section>
          )}
        </>
      )}

      {!edit && pendingGroup && state && (
        <PendingCustomModal
          grouping={pendingGroup}
          fields={(SEGMENT_FIELDS[pendingGroup] || []).filter((f) => f in state.selections)}
          selections={state.selections}
          items={pending}
          onAdd={(c) => syncPending([...pendingRef.current, c])}
          onRemove={(i) => syncPending(pendingRef.current.filter((_, k) => k !== i))}
          onClose={() => setPendingGroup(null)}
        />
      )}

      {edit && customGroup && state && (
        <CustomRequestModal
          family={edit.family}
          quoteHeaderId={edit.quoteHeaderId}
          quoteLineId={edit.quoteLineId}
          grouping={customGroup}
          fields={
            // customGroup is a numbering-segment code; show its member fields
            // that exist in the current config (fall back to a presentation group
            // match if a legacy group name was passed).
            (SEGMENT_FIELDS[customGroup] ||
              (groups.find((g) => g.group === customGroup)?.fields || [])
                .filter((f) => !f.placeholder)
                .map((f) => f.field)
            ).filter((f) => f in state.selections)
          }
          selections={state.selections}
          onClose={() => setCustomGroup(null)}
        />
      )}
    </>
  );
}

function SpecPlate({ resolved }: { resolved: ResolveResponse | null }) {
  if (!resolved) {
    return (
      <div className="plate">
        <h3>Specification</h3>
        <p style={{ color: "var(--plate-cap)", margin: 0 }}>
          Resolve a complete, conflict-free configuration to see its part number and price.
        </p>
      </div>
    );
  }
  // Split the authoritative PN into its hyphen-delimited segments for the plate.
  const segs = resolved.part_number.split("-");
  const priced = resolved.component_pricing.filter((c) => c.status === "found").length;
  const na = resolved.component_pricing.filter((c) => c.status === "N/A").length;
  const cf = resolved.component_pricing.length - priced - na;
  return (
    <div className="plate">
      <h3>Specification</h3>
      <div className="plate-row">
        {segs.map((s, i) => (
          <span key={i} style={{ display: "contents" }}>
            {i > 0 && <span className="dash">-</span>}
            <span className="seg">
              <span className="code">{s}</span>
            </span>
          </span>
        ))}
      </div>
      <div className="plate-foot">
        <span>SKU <b>{resolved.sku}</b></span>
        <span>Total (priced) <b>{money(resolved.total_price)}</b></span>
        <span>
          Components <b>{priced} priced{cf ? ` · ${cf} C/F` : ""}{na ? ` · ${na} N/A` : ""}</b>
        </span>
      </div>
    </div>
  );
}
