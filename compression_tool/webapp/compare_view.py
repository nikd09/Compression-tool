"""Compare: build named groups of specimens -- any specimens, from any
materials, in any combination -- and overlay one metric across the groups'
means, plotted against the stress of each step, plus the groups' raw
stress-displacement curves. A group is not required to be "a whole material": Group A can be
Material-X's S2+S3 while Group B is Material-Y's S4+S5, so a bad trial run in
one material does not have to drag its whole mean into the comparison."""

from __future__ import annotations

import html
from dataclasses import replace

import altair as alt
import pandas as pd
import streamlit as st

from .. import knowledge_base
from ..curve_cache import curve_cache_path_for, read_curve_cache
from ..persistence import Workspace, read_json
from ..schema import CYCLE_BY_KEY, column_label_de, user_facing_cycle_columns
from ..compare_export import comparison_file_name, compare_workbook
from ..naming import specimen_name, specimen_names
from ..normalise import LABELS_DE as NORMALISED_LABELS_DE, add_normalised, normalised_columns
from .common import CATEGORICAL_LIGHT, connect_readonly, dashboard_lang, dot

MAX_GROUPS = 6  # the categorical palette's practical ceiling for a compare view

# Points the hover layer of the raw-curve chart may carry. The lines are drawn
# from every stored point; only the invisible "nearest point" layer is thinned,
# since the browser recomputes it on every mouse move.
MAX_HOVER_POINTS = 1500

# Each cycle is placed on the stress axis at its peak stress, rounded to this
# step, so specimens of one group that reached 449.8 and 450.3 MPa share one
# point, and a 6-cycle and a 9-cycle run line up at 50, 100 ... 300 MPa.
STRESS_LEVEL_STEP_MPA = 5.0

# Streamlit's chart toolbar has no Python-side option to drop one of its own
# buttons, so this hides "Copy Vega-Lite spec" with CSS instead: it copies
# the spec as text, not an image, which reads as a broken copy button when
# what someone actually wants is a picture of the chart. Scoped broadly
# (not to a specific container key) because Compare is the only view in
# this app that renders a Vega-Lite chart at all.
_HIDE_SPEC_COPY_CSS = """
<style>
div[data-testid="stElementToolbarButton"]:has(button[aria-label="Copy Vega-Lite spec"]) {
  display: none;
}
</style>
"""

# EN/DE strings for this page's own widgets/chart. The language ITSELF now
# comes from the one shared sidebar toggle (common.dashboard_lang(), set by
# common.language_picker() in app.py) rather than a separate widget here --
# see that toggle's own docstring for why. Metric names come from schema.py
# (column_label_de for German); units are not translated.
_T = {
    "header": {"en": "Compare", "de": "Vergleich"},
    "no_data": {"en": 'Nothing saved in this library yet - use Ingest first.', "de": 'In dieser Bibliothek ist noch nichts gespeichert - zuerst unter „Einlesen“ eine Datei hinzufügen.'},
    "no_specimens": {"en": "No specimens saved yet.", "de": "Noch keine Proben gespeichert."},
    "groups_label": {"en": "Groups to compare", "de": "Zu vergleichende Gruppen"},
    "groups_help": {
        "en": "A group is any set of specimens you pick - it does not have to "
              "be a whole material. Build 'Material A, good runs only' as one group "
              "and 'Material B, S4+S5' as another.",
        "de": "Eine Gruppe ist eine beliebige Auswahl an Proben - sie muss kein "
              "ganzes Material sein. Zum Beispiel „Material A, nur gute Läufe“ als "
              "eine Gruppe und „Material B, S4+S5“ als eine andere."},
    "caption_groups": {"en": "Each group starts with one material's specimens. Change the material in a group, or pick 'All materials' to mix specimens freely.", "de": 'Jede Gruppe beginnt mit den Proben eines Materials. Das Material einer Gruppe ändern, oder „Alle Materialien“ wählen, um Proben frei zu mischen.'},
    "all_materials": {"en": "All materials", "de": "Alle Materialien"},
    "group_n": {"en": "Group {n}", "de": "Gruppe {n}"},
    "name_help": {
        "en": "The group's name in the chart legend and the table. It follows the material "
              "you pick below; type your own name to keep it.",
        "de": "Der Name der Gruppe in der Diagrammlegende und der Tabelle. Er folgt dem "
              "unten gewählten Material; einen eigenen Namen eintippen, um ihn zu behalten."},
    "material_filter_help": {
        "en": "Narrows the specimen list below to one material. Switching this "
              "clears this group's current pick, so a specimen from a material "
              "you filter away is never silently kept in the group.",
        "de": "Schränkt die Probenliste unten auf ein Material ein. Ein Wechsel "
              "hier löscht die aktuelle Auswahl dieser Gruppe, damit eine Probe "
              "aus einem herausgefilterten Material nie stillschweigend in der "
              "Gruppe bleibt."},
    "specimens_placeholder": {"en": "Pick specimens for this group",
        "de": "Proben für diese Gruppe auswählen"},
    "n_specimens": {"en": "{n} specimen(s)", "de": "{n} Probe(n)"},
    "pick_at_least_one": {"en": "Pick at least one specimen in at least one group.",
        "de": "Mindestens eine Probe in mindestens einer Gruppe auswählen."},
    "renamed_warning": {
        "en": "Two or more groups had the same name, which the chart cannot "
              "tell apart, so they were renamed to keep them distinct: {changes}",
        "de": "Zwei oder mehr Gruppen hatten denselben Namen, den das Diagramm "
              "nicht unterscheiden kann, daher wurden sie zur Unterscheidung "
              "umbenannt: {changes}"},
    "no_cycles": {"en": "No cycles for the selected specimens.",
        "de": "Keine Zyklen für die ausgewählten Proben."},
    "metric_label": {"en": "Metric", "de": "Kennzahl"},
    "basis_label": {"en": "Values", "de": "Werte"},
    "basis_specimen": {"en": "Per specimen (mm, MPa/mm)", "de": "Je Probe (mm, MPa/mm)"},
    "basis_normalised": {"en": "Normalised to thickness (%, MPa)", "de": "Auf die Dicke bezogen (%, MPa)"},
    "basis_help": {
        "en": "Per specimen: what this layer, at its thickness, does (for tolerance questions). "
              "Normalised: divided or multiplied by the thickness h₀, so materials of different "
              "thickness can be compared. Stiffness × h₀ = modulus in MPa; displacement and creep "
              "÷ h₀ = % of h₀; energy ÷ h₀ = energy per volume.",
        "de": "Je Probe: was diese Schicht bei ihrer Dicke tut (für Toleranzfragen). Bezogen: "
              "durch die Dicke h₀ geteilt oder damit multipliziert, damit Materialien "
              "unterschiedlicher Dicke vergleichbar sind. Steifigkeit × h₀ = Modul in MPa; Weg und "
              "Kriechen ÷ h₀ = % von h₀; Energie ÷ h₀ = Energie je Volumen."},
    "basis_no_h0": {
        "en": "Values per specimen. Normalising to thickness needs a thickness h₀ for every specimen.",
        "de": "Werte je Probe. Der Bezug auf die Dicke braucht eine Dicke h₀ für jede Probe."},
    "thickness_note": {
        "en": "The specimens have different thicknesses ({lo}–{hi} mm). A thinner specimen shows a "
              "higher stiffness in MPa/mm and less displacement even if the material is the same. "
              "To compare the materials themselves, choose 'Normalised to thickness' above.",
        "de": "Die Proben haben unterschiedliche Dicken ({lo}–{hi} mm). Eine dünnere Probe zeigt "
              "eine höhere Steifigkeit in MPa/mm und weniger Weg, auch wenn das Material gleich ist. "
              "Um die Materialien selbst zu vergleichen, oben „Auf die Dicke bezogen“ wählen."},
    "thickness_note_norm": {
        "en": "The specimens have different thicknesses ({lo}–{hi} mm); the values are normalised to "
              "it. For thin layers some thickness effect remains (a thinner layer still looks a "
              "little stiffer), so compare at equal thickness where you can.",
        "de": "Die Proben haben unterschiedliche Dicken ({lo}–{hi} mm); die Werte sind darauf "
              "bezogen. Bei dünnen Schichten bleibt ein Rest des Dickeneinflusses (eine dünnere "
              "Schicht wirkt etwas steifer), daher wenn möglich bei gleicher Dicke vergleichen."},
    "download_xlsx": {"en": "Download comparison (Excel)", "de": "Vergleich herunterladen (Excel)"},
    "download_help": {
        "en": "All six properties per group and stress step: mean, SD and number of values, plus which specimens are in each group.",
        "de": "Alle sechs Kennwerte je Gruppe und Laststufe: Mittelwert, SD und Anzahl der Werte, dazu welche Proben in welcher Gruppe sind."},
    "no_values": {"en": "No values for {label} in the selected specimens.",
        "de": "Keine Werte für {label} in den ausgewählten Proben."},
    "spread_checkbox": {"en": "Show spread across specimens (±1 SD)",
        "de": "Streuung über die Proben anzeigen (±1 SD)"},
    "spread_help": {
        "en": "Each point is a mean. Without the spread beside it, a group of "
              "disagreeing specimens looks exactly like one that agrees.",
        "de": "Jeder Punkt ist ein Mittelwert. Ohne die Streuung daneben sieht "
              "eine Gruppe uneinheitlicher Proben genauso aus wie eine "
              "übereinstimmende."},
    "tooltip_group": {"en": "Group", "de": "Gruppe"},
    "tooltip_cycle": {"en": "Cycle", "de": "Zyklus"},
    "tooltip_stress": {"en": "Stress step (MPa)", "de": "Laststufe (MPa)"},
    "tooltip_sd": {"en": "SD", "de": "SD"},
    "tooltip_specimens": {"en": "Specimens", "de": "Proben"},
    "axis_stress": {"en": "Peak stress of the step (MPa)", "de": "Spitzenspannung der Stufe (MPa)"},
    "chart_caption": {
        "en": "Each point is the group's mean at that stress step; the vertical bar "
              "is ±1 standard deviation across its specimens.",
        "de": "Jeder Punkt ist der Mittelwert der Gruppe auf dieser Laststufe; der "
              "senkrechte Strich ist ±1 Standardabweichung über ihre Proben."},
    "curves_heading": {"en": "Stress-displacement curves", "de": "Spannungs-Weg-Kurven"},
    "curves_show": {"en": "Show stress-displacement curves",
        "de": "Spannungs-Weg-Kurven anzeigen"},
    "curves_step": {"en": "Steps shown", "de": "Angezeigte Stufen"},
    "curves_all_steps": {"en": "All steps", "de": "Alle Stufen"},
    "curves_step_option": {"en": "{mpa:g} MPa step", "de": "Stufe {mpa:g} MPa"},
    "curves_caption": {
        "en": "Raw loading and unloading curves of every specimen in the groups, "
              "coloured by group. Hover a curve to read stress, displacement and the "
              "local stiffness at that point (stiffness on the loading branch only).",
        "de": "Rohe Be- und Entlastungskurven aller Proben der Gruppen, nach Gruppe "
              "eingefärbt. Mit der Maus über eine Kurve fahren, um Spannung, Weg und die "
              "lokale Steifigkeit an dieser Stelle abzulesen (Steifigkeit nur im "
              "Belastungsast)."},
    "curves_missing": {"en": "No curve data for: {names}",
        "de": "Keine Kurvendaten für: {names}"},
    "axis_disp": {"en": "Displacement (µm)", "de": "Weg (µm)"},
    "tooltip_force": {"en": "Force (kN)", "de": "Kraft (kN)"},
    "tooltip_local_stiffness": {"en": "Local stiffness (MPa/mm)", "de": "Lokale Steifigkeit (MPa/mm)"},
    "axis_curve_stress": {"en": "Stress (MPa)", "de": "Spannung (MPa)"},
    "expander_title": {"en": "Group membership and underlying rows",
        "de": "Gruppenzugehörigkeit und zugrunde liegende Werte"},
    "summary_heading": {"en": "Key properties by group", "de": "Kennwerte je Gruppe"},
    "summary_caption": {
        "en": "All six properties per group, averaged over its specimens, at the "
              "highest stress step every group reached (shown in each column). "
              "Total deformation can be one step lower: the last step of a test "
              "has no value.",
        "de": "Alle sechs Kennwerte je Gruppe, gemittelt über ihre Proben, bei der "
              "höchsten Laststufe, die jede Gruppe erreicht hat (in jeder Spalte "
              "angegeben). Die Gesamtverformung kann eine Stufe tiefer liegen: die "
              "letzte Stufe einer Prüfung hat keinen Wert."},
    "col_group": {"en": "Group", "de": "Gruppe"},
    "col_material": {"en": "Material", "de": "Material"},
    "col_specimen": {"en": "Specimen", "de": "Probe"},
    "col_n": {"en": "n", "de": "n"},
}


def _default_group_count(n_materials: int) -> int:
    # Two groups to start with, not one per material: a library of many
    # materials made the page draw all of them at once on every visit.
    return 2 if n_materials >= 2 else 1


def _decimals(fmt: str) -> int:
    return len(fmt.split(".")[1]) if "." in fmt else 0


def _metric_label(col, lang: str) -> str:
    if lang == "de":
        return NORMALISED_LABELS_DE.get(col.key) or column_label_de(col)
    return col.label


def _curves_for(ws: Workspace, spec_by_id: dict, ids: list) -> dict:
    """Each specimen's stored stress-displacement curve (the thinned copy
    written when it was saved)."""
    out: dict = {}
    for sid in dict.fromkeys(ids):
        path = spec_by_id.get(sid, {}).get("json_path")
        if not path:
            continue
        try:
            out[sid] = read_curve_cache(curve_cache_path_for(ws.root / path))
        except (OSError, ValueError):
            continue
    return out


def _warnings_for(ws: Workspace, spec_by_id: dict, ids: list, lang: str) -> dict:
    """Each specimen's warnings from its saved record, in the page language."""
    out: dict = {}
    for sid in dict.fromkeys(ids):
        path = spec_by_id.get(sid, {}).get("json_path")
        if not path:
            continue
        try:
            items = read_json(ws.root / path).get("analysis", {}).get("warnings", [])
        except (OSError, ValueError):
            continue
        out[sid] = [{"severity": w.get("severity"),
                     "message": (w.get("message_de") if lang == "de" else None) or w.get("message", "")}
                    for w in items]
    return out


def _follow_material(i: int, name_key: str, filter_key: str, generic: str,
                     all_label: str, first_material) -> None:
    """When a group's material changes, its name follows -- unless the user
    has typed a name of their own, which is never overwritten."""
    prev_key = f"cmp_prev_filter_{i}"
    previous = st.session_state.get(prev_key, first_material)
    new = st.session_state.get(filter_key)
    current = (st.session_state.get(name_key) or "").strip()
    if current in ("", generic, previous or "", all_label):
        st.session_state[name_key] = generic if new == all_label else new
    st.session_state[prev_key] = new


def _compare_columns(df: pd.DataFrame) -> list:
    """The six headline properties as Compare shows them. Total deformation
    is given in % of h0 -- the form that stays fair between specimens of
    different thickness, and the one the Results chart uses -- as long as
    every specimen in view has a thickness; otherwise in mm."""
    has_strain = "MaxStrain_pct" in df.columns and df["MaxStrain_pct"].notna().any()
    cols = [c for c in user_facing_cycle_columns(has_strain) if c.key != "Cycle" and c.key in df.columns]
    pct = "PermDef_cumulative_pct"
    if pct in df.columns and "specimen_id" in df.columns:
        have = df.groupby("specimen_id")[pct].apply(lambda v: v.notna().any())
        if bool(have.all()):
            cols = [replace(CYCLE_BY_KEY[pct], internal=False) if c.key == "PermDef_cumulative_mm" else c
                    for c in cols]
    return cols


def _headline_summary_table(
    df: pd.DataFrame, groups: list[dict], has_strain: bool, L, lang: str = "en",
    cols: list | None = None,
) -> pd.DataFrame:
    """One row per group, every headline metric side by side, averaged over
    the group's specimens at the highest stress step all groups have a value
    for (per metric), so groups tested to different peaks stay comparable.

    Deliberately the six headline metrics only (schema.HEADLINE_CYCLE_KEYS)
    -- the same set the Cycles-sheet Excel export and this page's own
    Metric dropdown are trimmed to; this table is not a way to bring back
    the supporting/detail columns that were removed everywhere else.
    """
    headline = cols if cols is not None else _compare_columns(df)
    # Groups tested to different peaks (e.g. 350 vs 400 MPa) are compared at
    # the highest stress step EVERY group has a value for, per property, so a
    # 350 MPa value is never set against a 400 MPa one. Total deformation can
    # land one step lower: the last step of a test has no value.
    subs = {g["name"]: (df[df["specimen_id"].isin(g["ids"])] if "specimen_id" in df.columns else df)
            for g in groups}
    subs = {k: v for k, v in subs.items() if not v.empty}
    rows: dict[str, dict] = {
        name: {L("col_group"): name, L("col_n"): sub["specimen_id"].nunique()}
        for name, sub in subs.items()
    }
    for col in headline:
        levels = None
        for sub in subs.values():
            vals = pd.to_numeric(sub[col.key], errors="coerce")
            have = set(sub.loc[vals.notna(), "StressLevel_MPa"].dropna())
            levels = have if levels is None else levels & have
        level = max(levels) if levels else None
        header = _metric_label(col, lang) + (f" ({col.unit})" if col.unit else "")
        if level is not None:
            header += f" @ {level:g} MPa"
        for name, sub in subs.items():
            vals = pd.to_numeric(sub.loc[sub["StressLevel_MPa"] == level, col.key], errors="coerce").dropna() \
                if level is not None else pd.Series(dtype=float)
            rows[name][header] = round(float(vals.mean()), _decimals(col.fmt)) if not vals.empty else None
    return pd.DataFrame(list(rows.values()))


def _stress_level(peaks: pd.Series) -> pd.Series:
    """Each cycle's peak stress rounded to STRESS_LEVEL_STEP_MPA: the stress
    step it belongs to on the chart's x axis."""
    p = pd.to_numeric(peaks, errors="coerce")
    return (p / STRESS_LEVEL_STEP_MPA).round() * STRESS_LEVEL_STEP_MPA


def _metric_by_stress(df: pd.DataFrame, groups: list[dict], key: str) -> pd.DataFrame:
    """Mean, SD and count of `key` per group and stress step. A group of one
    specimen has SD 0, so it shows its own value with no spread."""
    rows = []
    for g in groups:
        sub = df[df["specimen_id"].isin(g["ids"])]
        for level, part in sub.groupby("StressLevel_MPa"):
            vals = pd.to_numeric(part[key], errors="coerce").dropna()
            if vals.empty:
                continue
            sd = float(vals.std(ddof=0)) if len(vals) > 1 else 0.0
            rows.append({
                "group": g["name"], "stress": float(level), "mean": float(vals.mean()),
                "sd": sd, "n": len(vals),
            })
    agg = pd.DataFrame(rows)
    if not agg.empty:
        agg["err_lo"] = agg["mean"] - agg["sd"]
        agg["err_hi"] = agg["mean"] + agg["sd"]
    return agg


def _subtitle(unit: str, show_spread: bool, lang: str) -> str:
    """Unit plus what the points are, so a downloaded PNG explains itself."""
    what = {"en": "mean per stress step", "de": "Mittelwert je Laststufe"}[lang]
    if show_spread:
        what += {"en": " ± 1 SD", "de": " ± 1 SD"}[lang]
    return f"{unit} · {what}" if unit else what


@st.cache_data(show_spinner=False, max_entries=512)
def _read_curve(path: str, mtime: float) -> dict:
    """One curve cache file, read once per version of the file (mtime is part
    of the key so a re-analysed run is read again)."""
    return read_curve_cache(path)


def _curve_rows(
    ws: Workspace, specimens: pd.DataFrame, groups: list[dict], cycles: pd.DataFrame,
    level: float | None,
) -> tuple[pd.DataFrame, list[str]]:
    """Raw stress-displacement points of every specimen in every group, from
    the curve cache written at ingest (the same data Results draws). `level`
    keeps only the cycles of that stress step; None keeps all of them."""
    row_by_id = specimens.set_index("specimen_id")
    level_by_cycle = {
        (sid, int(c)): lv for sid, c, lv in
        cycles[["specimen_id", "Cycle", "StressLevel_MPa"]].itertuples(index=False)
    }
    frames, missing = [], []
    for g in groups:
        for sid in g["ids"]:
            row = row_by_id.loc[sid]
            path = curve_cache_path_for(ws.root / row["json_path"])
            try:
                cache = _read_curve(str(path), path.stat().st_mtime)
            except (FileNotFoundError, OSError, ValueError):
                missing.append(str(row["label"]))
                continue
            tag = specimen_name(row, with_material=True)
            for cyc in cache.get("cycles", []):
                n = int(cyc.get("cycle", 0))
                lv = level_by_cycle.get((sid, n))
                if level is not None and lv != level:
                    continue
                pts = cyc.get("points") or []
                if not pts:
                    continue
                part = pd.DataFrame([p[:3] + [None] * (3 - len(p[:3])) for p in pts],
                                    columns=["disp_mm", "stress", "force_kn"])
                part["disp_um"] = part["disp_mm"] * 1000.0
                part["k_local"] = _local_stiffness(part["disp_mm"], part["stress"])
                part["order"] = range(len(part))
                part["group"] = g["name"]
                part["specimen"] = f"{row['material']} {tag}"
                part["line"] = f"{g['name']}|{sid}|{n}"
                part["step"] = lv
                frames.append(part)
    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return data, missing


def _local_stiffness(disp_mm: pd.Series, stress: pd.Series) -> pd.Series:
    """Slope between each point's two neighbours (MPa/mm) on the loading
    branch only, up to the cycle's highest stress. On the hold and the
    unloading branch a slope is not a stiffness, so those stay empty."""
    x, y = disp_mm.to_numpy(dtype=float), stress.to_numpy(dtype=float)
    out = pd.Series([None] * len(x), dtype="float64", index=disp_mm.index)
    top = int(y.argmax()) if len(y) else 0
    for j in range(1, top):
        dx = x[j + 1] - x[j - 1]
        if dx > 0:
            out.iloc[j] = (y[j + 1] - y[j - 1]) / dx
    return out


def _common_top_level(cycles: pd.DataFrame, groups: list[dict]) -> float | None:
    """The highest stress step every group reached -- the default step for
    the raw curves, so all groups appear in it."""
    tops = []
    for g in groups:
        lv = cycles.loc[cycles["specimen_id"].isin(g["ids"]), "StressLevel_MPa"].dropna()
        if lv.empty:
            continue
        tops.append(lv.max())
    if not tops:
        return None
    common = min(tops)
    levels = sorted(cycles["StressLevel_MPa"].dropna().unique().tolist())
    below = [v for v in levels if v <= common]
    return below[-1] if below else None


def _render_curves(ws, specimens, groups, cycles, group_order, color, L, lang) -> None:
    # Off until asked for: drawing every curve of every group is the heaviest
    # thing on this page, and most visits only need the property chart.
    if not st.checkbox(L("curves_show"), value=False, key="cmp_curves_show"):
        return
    # No separate section heading: the chart carries the title itself, so a
    # downloaded PNG is labelled too.
    levels = sorted(cycles["StressLevel_MPa"].dropna().unique().tolist())
    options = [None] + levels
    default = _common_top_level(cycles, groups)
    level = st.selectbox(
        L("curves_step"), options, key="cmp_curve_step",
        index=options.index(default) if default in options else 0,
        format_func=lambda v: L("curves_all_steps") if v is None else L("curves_step_option", mpa=v),
    )
    data, missing = _curve_rows(ws, specimens, groups, cycles, level)
    if missing:
        st.caption(L("curves_missing", names=", ".join(missing)))
    if data.empty:
        return
    tooltip = [
        alt.Tooltip("group:N", title=L("tooltip_group")),
        alt.Tooltip("specimen:N", title=L("col_specimen")),
        alt.Tooltip("step:Q", title=L("tooltip_stress"), format=".0f"),
        alt.Tooltip("stress:Q", title=L("axis_curve_stress"), format=".1f"),
        alt.Tooltip("disp_um:Q", title=L("axis_disp"), format=".2f"),
    ]
    # Force only when the export itself had a force column; never derived.
    if data["force_kn"].notna().any():
        tooltip.append(alt.Tooltip("force_kn:Q", title=L("tooltip_force"), format=".2f"))
    tooltip.append(alt.Tooltip("k_local:Q", title=L("tooltip_local_stiffness"), format=",.0f"))

    x = alt.X("disp_um:Q", title=L("axis_disp"), scale=alt.Scale(zero=False))
    y = alt.Y("stress:Q", title=L("axis_curve_stress"))
    # Hovering anywhere near a curve picks the nearest measured point and
    # shows its values, from zero up to the top of the step.
    hover = alt.selection_point(
        on="pointerover", nearest=True, fields=["line", "order"], empty=False, clear="pointerout",
    )
    base = alt.Chart(data)
    lines = base.mark_line(strokeWidth=1.3, opacity=0.85).encode(
        x=x, y=y, color=color, detail="line:N", order="order:Q",
    )
    every = max(1, -(-len(data) // MAX_HOVER_POINTS))
    points = alt.Chart(data.iloc[::every]).mark_point(size=70, filled=True).encode(
        x=x, y=y, color=color, tooltip=tooltip,
        opacity=alt.condition(hover, alt.value(1.0), alt.value(0.0)),
    ).add_params(hover)
    chart = (
        alt.layer(lines, points)
        .properties(
            width=820, height=460,
            title=alt.TitleParams(
                text=L("curves_heading"),
                subtitle=L("curves_all_steps") if level is None else L("curves_step_option", mpa=level),
                fontSize=16, fontWeight=600, anchor="start", subtitleFontSize=12, offset=16,
            ),
        )
        .configure_view(stroke=None)
        .configure_axis(labelFontSize=12, titleFontSize=13)
        .configure_legend(labelFontSize=12, titleFontSize=13, symbolSize=110)
    )
    st.altair_chart(chart, use_container_width=False)
    st.caption(L("curves_caption"))


def render(ws: Workspace) -> None:
    lang = dashboard_lang()

    def L(key: str, **kw) -> str:
        s = _T[key][lang]
        return s.format(**kw) if kw else s

    st.header(L("header"))
    conn = connect_readonly(ws)
    if conn is None:
        st.info(L("no_data"))
        return

    specimens = knowledge_base.list_specimens(conn)
    if specimens.empty:
        st.info(L("no_specimens"))
        return

    # Material, then S1, S2, ... so pickers list specimens in number order.
    if "number" in specimens:
        specimens = specimens.assign(
            _num=pd.to_numeric(specimens["number"], errors="coerce")
        ).sort_values(["material", "_num", "label"], na_position="last").drop(columns="_num")
    materials = sorted(specimens["material"].dropna().unique().tolist())
    all_ids = list(specimens["specimen_id"])
    spec_by_id = {r["specimen_id"]: r for r in specimens.to_dict("records")}
    name_by_id = dict(zip(all_ids, specimen_names(
        (spec_by_id[sid] for sid in all_ids), with_material=True)))

    def option_label(sid: str) -> str:
        return name_by_id[sid]

    n_groups = st.number_input(
        L("groups_label"), min_value=1, max_value=MAX_GROUPS,
        value=_default_group_count(len(materials)), step=1,
        help=L("groups_help"),
    )

    st.caption(L("caption_groups"))

    _ALL_MATERIALS = L("all_materials")
    material_options = [_ALL_MATERIALS] + materials

    groups: list[dict] = []
    cols = st.columns(min(int(n_groups), 3))
    for i in range(int(n_groups)):
        default_material = materials[i % len(materials)] if materials else None
        with cols[i % len(cols)]:
            with st.container(border=True, key=f"card_group_{i}"):
                st.markdown(
                    f'{dot(i)}<span style="font-size:.72rem;font-weight:700;'
                    f'letter-spacing:.06em;text-transform:uppercase;opacity:.65">'
                    f"{L('group_n', n=i + 1)}</span>",
                    unsafe_allow_html=True,
                )
                name_key, filter_key = f"cmp_name_{i}", f"cmp_material_filter_{i}"
                auto_name = default_material or L("group_n", n=i + 1)
                if name_key not in st.session_state:
                    st.session_state[name_key] = auto_name
                name = st.text_input(
                    "Name", key=name_key, label_visibility="collapsed",
                    help=L("name_help"),
                )
                filter_choice = st.selectbox(
                    "Material filter", material_options,
                    index=material_options.index(default_material) if default_material else 0,
                    key=filter_key, label_visibility="collapsed",
                    help=L("material_filter_help"),
                    on_change=_follow_material, args=(i, name_key, filter_key,
                                                      L("group_n", n=i + 1), _ALL_MATERIALS,
                                                      default_material),
                )
                if filter_choice == _ALL_MATERIALS:
                    filtered_ids, default_ids = all_ids, []
                else:
                    filtered_ids = specimens.loc[
                        specimens["material"] == filter_choice, "specimen_id"
                    ].tolist()
                    default_ids = filtered_ids
                # Keyed on the filter choice too, not just the group index:
                # a widget's session_state value is not automatically pruned
                # to a narrower `options` on rerun, and Streamlit raises
                # rather than silently drop a now-out-of-range selection.
                # Folding the filter into the key gives the multiselect a
                # fresh widget identity (and its own clean default) the
                # instant the filter changes, instead of carrying a stale
                # selection into options it no longer belongs to.
                chosen = st.multiselect(
                    "Specimens", options=filtered_ids, default=default_ids,
                    format_func=option_label, key=f"cmp_specimens_{i}_{filter_choice}",
                    label_visibility="collapsed",
                    placeholder=L("specimens_placeholder"),
                )
                st.caption(L("n_specimens", n=len(chosen)))
                if chosen:
                    groups.append({"name": name.strip() or L("group_n", n=i + 1), "ids": chosen})

    if not groups:
        st.info(L("pick_at_least_one"))
        return

    # Two groups sharing a name are indistinguishable downstream: the chart
    # groups rows BY that name, so identically-named groups merge into one
    # series instead of two, silently. Disambiguate rather than let that
    # happen quietly -- a renamed group is visible; a merged one is not.
    seen: dict[str, int] = {}
    renamed = []
    for g in groups:
        seen[g["name"]] = seen.get(g["name"], 0) + 1
        if seen[g["name"]] > 1:
            new_name = f"{g['name']} ({seen[g['name']]})"
            renamed.append((g["name"], new_name))
            g["name"] = new_name
    if renamed:
        st.warning(L(
            "renamed_warning",
            changes="; ".join(f"'{old}' -> '{new}'" for old, new in renamed),
        ))

    # Every specimen actually used, fetched once -- groups can overlap or
    # reuse specimens without re-querying per group.
    used_ids = sorted({sid for g in groups for sid in g["ids"]})
    df = knowledge_base.cycles_for_specimens(conn, used_ids)
    if df.empty:
        st.info(L("no_cycles"))
        return

    has_strain = "MaxStrain_pct" in df.columns and df["MaxStrain_pct"].notna().any()

    # Per specimen (mm, MPa/mm) or normalised to thickness (%, MPa). Per
    # specimen stays the default: for tolerance questions the displacement of
    # THIS layer is what counts. Normalised needs h0 for every specimen.
    add_normalised(df)
    h0_by_spec = pd.to_numeric(df.groupby("specimen_id")["h0_mm"].first(), errors="coerce") \
        if "h0_mm" in df.columns else pd.Series(dtype=float)
    all_h0 = bool(len(h0_by_spec)) and bool(h0_by_spec.notna().all())
    normalised = False
    if all_h0:
        basis = st.radio(
            L("basis_label"), [0, 1], horizontal=True, key="cmp_basis", help=L("basis_help"),
            format_func=lambda i: L("basis_normalised") if i else L("basis_specimen"),
        )
        normalised = basis == 1
    else:
        st.caption(L("basis_no_h0"))
    if all_h0 and h0_by_spec.max() > 1.05 * h0_by_spec.min():
        lo, hi = f"{h0_by_spec.min():.3f}", f"{h0_by_spec.max():.3f}"
        st.info(L("thickness_note_norm" if normalised else "thickness_note", lo=lo, hi=hi),
                icon=":material/straighten:")

    options = normalised_columns() if normalised else _compare_columns(df)
    # One key per basis: the two option lists differ, and a shared key kept
    # showing the old label after switching.
    pos = st.selectbox(
        L("metric_label"), list(range(len(options))), key=f"cmp_metric_pos_{int(normalised)}",
        format_func=lambda i: f"{_metric_label(options[i], lang)} ({options[i].unit})" if options[i].unit else _metric_label(options[i], lang),
    )
    metric = options[pos]

    df["StressLevel_MPa"] = _stress_level(df["PeakStress_MPa"])
    agg = _metric_by_stress(df, groups, metric.key)
    if agg.empty:
        st.info(L("no_values", label=_metric_label(metric, lang)))
        return

    show_spread = st.checkbox(
        L("spread_checkbox"), value=True, help=L("spread_help"),
    )

    group_order = [g["name"] for g in groups]
    metric_name = _metric_label(metric, lang)
    y_title = metric_name + (f" ({metric.unit})" if metric.unit else "")
    tooltip = [
        alt.Tooltip("group:N", title=L("tooltip_group")),
        alt.Tooltip("stress:Q", title=L("tooltip_stress"), format=".0f"),
        alt.Tooltip("mean:Q", title=metric_name, format=",.4~r"),
        alt.Tooltip("sd:Q", title=L("tooltip_sd"), format=",.3~r"),
        alt.Tooltip("n:Q", title=L("tooltip_specimens")),
    ]
    # Same fixed categorical order the Results dashboard uses -- a group's
    # colour follows its position in the form above, not a value sort, so
    # editing one group's specimens never repaints another group's line.
    color = alt.Color(
        "group:N", title=L("tooltip_group"), sort=group_order,
        scale=alt.Scale(domain=group_order, range=CATEGORICAL_LIGHT[: len(group_order)]),
    )
    # Stress on the x axis rather than the cycle number: a shared picture
    # then says "at 300 MPa" instead of "cycle 6", and runs with a different
    # number of steps (PL-0087 Case A and B) line up at the same stresses.
    x_stress = alt.X(
        "stress:Q", title=L("axis_stress"),
        scale=alt.Scale(domainMin=0, nice=True), axis=alt.Axis(tickMinStep=50),
    )

    base = alt.Chart(agg)
    layers = [
        base.mark_line(strokeWidth=2.2, point=alt.OverlayMarkDef(size=60, filled=True)).encode(
            x=x_stress,
            # Axis titled with the unit only: the chart title already names
            # the metric, so the full name twice just crowds the left edge.
            y=alt.Y("mean:Q", title=metric.unit or metric_name,
                    axis=alt.Axis(grid=True, format=",.4~r")),
            color=color, tooltip=tooltip,
        )
    ]
    if show_spread:
        layers.append(
            base.mark_rule(strokeWidth=1.6, opacity=0.7).encode(
                x="stress:Q", y="err_lo:Q", y2="err_hi:Q", color=color, tooltip=tooltip,
            )
        )
    # width is FIXED, not use_container_width=True: Vega-Lite text is set in
    # absolute pixels, so a screen-wide chart exports as a huge PNG with
    # comparatively tiny text. A fixed, moderate width keeps the text size in
    # proportion at every size the chart is shown or downloaded at.
    chart = (
        alt.layer(*layers)
        .properties(
            width=820, height=460,
            title=alt.TitleParams(
                text=metric_name, subtitle=_subtitle(metric.unit, show_spread, lang),
                fontSize=16, fontWeight=600, anchor="start",
                subtitleFontSize=12, offset=16,
            ),
        )
        .configure_view(stroke=None)
        .configure_axis(labelFontSize=12, titleFontSize=13)
        .configure_legend(labelFontSize=12, titleFontSize=13, symbolSize=110)
    )
    st.markdown(_HIDE_SPEC_COPY_CSS, unsafe_allow_html=True)
    st.altair_chart(chart, use_container_width=False)
    st.caption(L("chart_caption"))

    _render_curves(ws, specimens, groups, df, group_order, color, L, lang)

    st.markdown(f"##### {L('summary_heading')}")
    st.caption(L("summary_caption"))
    st.dataframe(
        _headline_summary_table(df, groups, has_strain, L, lang, cols=options),
        use_container_width=True, hide_index=True,
    )
    # Built only when the button is clicked (Streamlit runs the callable
    # then), so the page itself stays fast.
    def _build_xlsx(df=df.copy(), groups=[dict(g) for g in groups], options=list(options)):
        return compare_workbook(
            df, groups, spec_by_id, lang, columns=options,
            label_fn=lambda c: _metric_label(c, lang), normalised=normalised,
            warnings_by_id=_warnings_for(ws, spec_by_id, [s for g in groups for s in g["ids"]], lang),
            curves_by_id=_curves_for(ws, spec_by_id, [s for g in groups for s in g["ids"]]),
        )

    st.download_button(
        L("download_xlsx"),
        data=_build_xlsx,
        file_name=comparison_file_name([g["name"] for g in groups], lang, normalised),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        help=L("download_help"), icon=":material/download:",
    )

    with st.expander(L("expander_title")):
        for i, g in enumerate(groups):
            # html.escape on the two pieces that are not fixed templates:
            # the group name (typed freely, above) and each specimen's own
            # material/label (free text at Ingest time, persisted). Neither
            # is sanitised anywhere upstream, and this line is the one place
            # in Compare that puts either through unsafe_allow_html.
            members = ", ".join(html.escape(option_label(s)) for s in g["ids"])
            st.markdown(
                f"{dot(i)}**{html.escape(g['name'])}**: " + members,
                unsafe_allow_html=True,
            )
        st.dataframe(
            df[["material", "label", "Cycle", "StressLevel_MPa", metric.key]].rename(columns={
                "material": L("col_material"), "label": L("col_specimen"),
                "Cycle": L("tooltip_cycle"), "StressLevel_MPa": L("tooltip_stress"),
                metric.key: y_title,
            }),
            use_container_width=True, hide_index=True,
        )
