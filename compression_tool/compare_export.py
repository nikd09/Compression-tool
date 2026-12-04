"""Excel report for the Compare page.

Sheets, in this order:
  Summary          what is compared, the groups, "Check before quoting" (high
                   scatter between specimens, weak stiffness fits, different
                   thicknesses or test programmes, warnings from the tests)
                   and one chart per property
  Values per step  per property: mean, SD and n per group and stress step,
                   with its chart next to the table
  Specimens        every specimen's own value per step, with its group,
                   thickness, file and save date

The numbers are the same as on the Compare page. Charts are native Excel
charts, so they can be copied into PowerPoint and edited there.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Callable, Optional, Sequence

import pandas as pd
import xlsxwriter

from .excel_export import _col_label, excel_cycle_columns
from .naming import specimen_name
from .schema import QUALITY_MIN_POINTS, QUALITY_MIN_R2
from .timefmt import local_time

SCATTER_LIMIT_PCT = 15.0  # coefficient of variation (SD / mean) above which a value is flagged

PALETTE = ["#2A78D6", "#E4632F", "#1BAF7E", "#E8A23A", "#C0479E", "#14868F"]

_T = {
    "title": {"en": "Comparison", "de": "Vergleich"},
    "summary": {"en": "Summary", "de": "Übersicht"},
    "check": {"en": "Check before quoting", "de": "Vor dem Zitieren prüfen"},
    "specimens": {"en": "Specimens", "de": "Proben"},
    "curves": {"en": "Mean curves", "de": "Mittlere Kurven"},
    "curves_title": {"en": "Stress-displacement, mean per group", "de": "Spannung-Weg, Mittel je Gruppe"},
    "curves_short": {"en": "All steps, one line per group. How it is made: see the 'Mean curves' sheet.",
                     "de": "Alle Stufen, eine Linie je Gruppe. Wie sie entsteht: siehe Blatt „Mittlere Kurven“."},
    "curves_note": {
        "en": "One line per group through every step. For each step, the loading curve and the unloading curve "
              "are averaged separately: at the same stress, the displacements of the group's specimens are "
              "averaged. The hold at the top is the straight line between the mean end of loading and the "
              "mean start of unloading. It is an average for a quick look: one specimen that differs a lot "
              "pulls the line (see 'Check before quoting' on the Summary). The single curves are on the "
              "Compare page.",
        "de": "Eine Linie je Gruppe durch alle Stufen. Für jede Stufe werden Belastungs- und Entlastungskurve "
              "getrennt gemittelt: bei gleicher Spannung wird der Weg der Proben der Gruppe gemittelt. Das "
              "Halten oben ist die gerade Linie zwischen dem mittleren Ende der Belastung und dem mittleren "
              "Beginn der Entlastung. Ein Mittelwert für den schnellen Überblick: eine stark abweichende Probe "
              "zieht die Linie mit (siehe „Vor dem Zitieren prüfen“ in der Übersicht). Die Einzelkurven zeigt "
              "die Seite Vergleich."},
    "disp_axis": {"en": "Displacement (µm)", "de": "Weg (µm)"},
    "strain_axis": {"en": "Strain (% of h₀)", "de": "Dehnung (% von h₀)"},
    "stress_axis": {"en": "Stress (MPa)", "de": "Spannung (MPa)"},
    "values": {"en": "Values per step", "de": "Werte je Stufe"},
    "groups_sheet": {"en": "Groups", "de": "Gruppen"},
    "created": {"en": "Created {when}", "de": "Erstellt am {when}"},
    "basis_specimen": {"en": "Values per specimen (mm, MPa/mm)", "de": "Werte je Probe (mm, MPa/mm)"},
    "basis_norm": {"en": "Values normalised to thickness (%, MPa)", "de": "Werte auf die Dicke bezogen (%, MPa)"},
    "groups_head": {"en": "Groups", "de": "Gruppen"},
    "group": {"en": "Group", "de": "Gruppe"},
    "n_spec": {"en": "Specimens", "de": "Proben"},
    "h0": {"en": "Thickness h₀ (mm)", "de": "Dicke h₀ (mm)"},
    "top_step": {"en": "Highest step (MPa)", "de": "Höchste Stufe (MPa)"},
    "key_head": {"en": "Key properties", "de": "Kennwerte"},
    "key_note": {
        "en": "Mean of each group's specimens at the highest stress step every group reached. "
              "Yellow: the specimens differ by more than {lim:g} % (SD ÷ mean), see 'Check before quoting'.",
        "de": "Mittelwert der Proben jeder Gruppe bei der höchsten Laststufe, die jede Gruppe erreicht hat. "
              "Gelb: die Proben weichen um mehr als {lim:g} % voneinander ab (SD ÷ Mittelwert), siehe „Vor dem Zitieren prüfen“."},
    "property": {"en": "Property", "de": "Kennwert"},
    "at_step": {"en": "Step (MPa)", "de": "Stufe (MPa)"},
    "mean": {"en": "mean", "de": "Mittel"},
    "diff": {"en": "vs {g1}", "de": "ggü. {g1}"},
    "charts_head": {"en": "Charts", "de": "Diagramme"},
    "charts_note": {"en": "Mean per stress step, bars = ±1 SD. Real Excel charts: copy them into PowerPoint or Word.",
                    "de": "Mittelwert je Laststufe, Balken = ±1 SD. Echte Excel-Diagramme: in PowerPoint oder Word kopierbar."},
    "stress_step": {"en": "Stress step (MPa)", "de": "Laststufe (MPa)"},
    "x_axis": {"en": "Peak stress of the step (MPa)", "de": "Spitzenspannung der Stufe (MPa)"},
    "prop_note": {"en": "Each property: mean, standard deviation (SD) and number of specimens (n) per group and stress step, with its chart. "
                        "Yellow: SD ÷ mean above {lim:g} %.",
                  "de": "Je Kennwert: Mittelwert, Standardabweichung (SD) und Anzahl Proben (n) je Gruppe und Laststufe, mit Diagramm. "
                        "Gelb: SD ÷ Mittelwert über {lim:g} %."},
    "check_note": {"en": "Points found automatically in the data. Read them before you quote a number from this file.",
                   "de": "Automatisch in den Daten gefundene Punkte. Vor dem Zitieren einer Zahl aus dieser Datei lesen."},
    "what": {"en": "What", "de": "Was"},
    "detail": {"en": "Detail", "de": "Einzelheiten"},
    "nothing": {"en": "Nothing to report: no high scatter, no weak fits, no warnings.",
                "de": "Nichts zu melden: keine große Streuung, keine schwachen Anpassungen, keine Warnungen."},
    "f_scatter": {"en": "High scatter", "de": "Große Streuung"},
    "f_scatter_d": {"en": "{prop}: specimens differ by more than {lim:g} % at {steps} MPa (largest {cv:.0f} % at {worst:g} MPa). The single values are on the 'Specimens' sheet.",
                    "de": "{prop}: Proben weichen um mehr als {lim:g} % ab bei {steps} MPa (am meisten {cv:.0f} % bei {worst:g} MPa). Einzelwerte im Blatt „Proben“ ansehen."},
    "f_fit": {"en": "Weak stiffness fit", "de": "Schwache Steifigkeitsanpassung"},
    "f_fit_d": {"en": "{spec}, {band}: the straight-line fit was poor at {steps} MPa (fewer than {n} points or R² below {r2}). Don't quote these values.",
                "de": "{spec}, {band}: die Geradenanpassung war schlecht bei {steps} MPa (weniger als {n} Punkte oder R² unter {r2}). Diese Werte nicht verwenden."},
    "band_common": {"en": "common band", "de": "gemeinsames Fenster"},
    "band_relative": {"en": "relative band", "de": "eigenes Fenster"},
    "f_thick": {"en": "Different thicknesses", "de": "Unterschiedliche Dicken"},
    "f_thick_d": {"en": "The groups have thicknesses from {lo} to {hi} mm. Values per specimen (mm, MPa/mm) depend on the thickness; to compare the materials, export with 'Normalised to thickness'.",
                  "de": "Die Gruppen haben Dicken von {lo} bis {hi} mm. Werte je Probe (mm, MPa/mm) hängen von der Dicke ab; zum Vergleich der Materialien mit „Auf die Dicke bezogen“ exportieren."},
    "f_thick_dn": {"en": "The groups have thicknesses from {lo} to {hi} mm; the values are normalised to it. For thin layers some thickness effect remains.",
                   "de": "Die Gruppen haben Dicken von {lo} bis {hi} mm; die Werte sind darauf bezogen. Bei dünnen Schichten bleibt ein Rest des Dickeneinflusses."},
    "f_prog": {"en": "Different test programmes", "de": "Unterschiedliche Prüfprogramme"},
    "f_prog_d": {"en": "The groups end at different stress steps ({steps} MPa). Compare values only at steps both have.",
                 "de": "Die Gruppen enden bei unterschiedlichen Laststufen ({steps} MPa). Werte nur bei Stufen vergleichen, die beide haben."},
    "f_warn": {"en": "Warning from the test", "de": "Warnung aus der Prüfung"},
    "spec_note": {"en": "Every specimen's own value per stress step. Use the filter arrows to find the specimen behind a high scatter.",
                  "de": "Der eigene Wert jeder Probe je Laststufe. Mit den Filterpfeilen die Probe hinter einer großen Streuung finden."},
    "cycle": {"en": "Cycle", "de": "Zyklus"},
    "material": {"en": "Material", "de": "Material"},
    "specimen": {"en": "Specimen", "de": "Probe"},
    "fit": {"en": "Stiffness fit (common band)", "de": "Steifigkeitsanpassung (gemeinsames Fenster)"},
    "full_name": {"en": "Name in the export", "de": "Name im Export"},
    "file": {"en": "Source file", "de": "Quelldatei"},
    "saved": {"en": "Saved", "de": "Gespeichert"},
    "ok": {"en": "ok", "de": "ok"},
    "weak": {"en": "weak", "de": "schwach"},
}

# Short sheet names for the six standard properties (Excel allows 31 characters).
_SHEET = {
    "Stiffness_common_MPa_per_mm": ("Stiffness common", "Steifigkeit gemeinsam"),
    "Stiffness_relative_MPa_per_mm": ("Stiffness relative", "Steifigkeit eigen"),
    "MaxDisp_mm": ("Max displacement", "Max Weg"),
    "PermDef_cumulative_mm": ("Total deformation mm", "Gesamtverformung mm"),
    "PermDef_cumulative_pct": ("Total deformation %", "Gesamtverformung %"),
    "Creep_during_hold_mm": ("Creep", "Kriechweg"),
    "Energy_dissipated_MPa_mm": ("Energy dissipated", "Dissipierte Energie"),
}


def _stats(df: pd.DataFrame, ids: Sequence[str], key: str) -> pd.DataFrame:
    """Mean, SD (over specimens, as on the Compare chart), n and CV per stress step."""
    sub = df[df["specimen_id"].isin(ids)]
    rows = []
    for level, part in sub.groupby("StressLevel_MPa"):
        vals = pd.to_numeric(part[key], errors="coerce").dropna()
        if vals.empty:
            continue
        mean = float(vals.mean())
        sd = float(vals.std(ddof=0)) if len(vals) > 1 else 0.0
        cv = (sd / abs(mean) * 100.0) if mean else 0.0
        rows.append({"stress": float(level), "mean": mean, "sd": sd, "n": int(len(vals)), "cv": cv})
    return pd.DataFrame(rows, columns=["stress", "mean", "sd", "n", "cv"])


def _steps_text(levels) -> str:
    """'200–350' for evenly spaced steps, else '100, 250, 300'."""
    lv = sorted(float(v) for v in levels)
    if len(lv) > 2 and all(abs((b - a) - (lv[1] - lv[0])) < 1e-9 for a, b in zip(lv, lv[1:])):
        return f"{lv[0]:g}–{lv[-1]:g}"
    return ", ".join(f"{v:g}" for v in lv)


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


HOLD_BAND = 0.01   # stress within 1 % of a step's peak counts as the hold
GRID_POINTS = 40   # stress levels per branch for the mean curve


def _branches(points):
    """Split one cycle's (displacement, stress) points into the loading branch
    (up to the start of the hold) and the unloading branch (from the end of
    the hold), each as stress-ascending arrays for interpolation."""
    import numpy as np
    pts = np.asarray([p[:2] for p in points], dtype=float)
    if len(pts) < 4:
        return None
    x, s = pts[:, 0], pts[:, 1]
    peak = float(np.nanmax(s))
    top = np.flatnonzero(s >= peak * (1 - HOLD_BAND))
    a, b = int(top[0]), int(top[-1])
    up_x, up_s = x[: a + 1], np.maximum.accumulate(s[: a + 1])
    dn_x, dn_s = x[b:][::-1], np.maximum.accumulate(s[b:][::-1])
    if len(up_x) < 2 or len(dn_x) < 2:
        return None
    return peak, (up_s, up_x), (dn_s, dn_x), float(x[a]), float(x[b])


def mean_curves(curves_by_id: dict, groups: Sequence[dict], level_by_cycle: dict,
                scale_by_id: dict) -> dict:
    """One mean stress-displacement path per group, through every step.

    Per step, the loading branch and the unloading branch are averaged
    separately at the same stress levels (each specimen's displacement at
    that stress); the hold at the top is the straight line between the mean
    end of loading and the mean start of unloading. `scale_by_id` turns mm
    into the shown unit (1000 for µm, 100/h0 for % of h0). Returns
    {group: (displacements, stresses)}."""
    import numpy as np
    out: dict = {}
    for g in groups:
        by_level: dict = {}
        for sid in g["ids"]:
            k = scale_by_id.get(sid)
            if not k:
                continue
            for cyc in (curves_by_id.get(sid) or {}).get("cycles", []):
                level = level_by_cycle.get((sid, int(cyc.get("cycle", 0))))
                br = _branches(cyc.get("points") or [])
                if level is None or br is None:
                    continue
                by_level.setdefault(level, []).append((k, br))
        xs: list = []
        ys: list = []
        for level in sorted(by_level):
            items = by_level[level]
            peak = min(br[0] for _k, br in items)
            lo = max(max(float(br[1][0][0]), float(br[2][0][0])) for _k, br in items)
            grid = np.linspace(max(lo, 0.02 * peak), 0.98 * peak, GRID_POINTS)
            up = np.mean([k * np.interp(grid, br[1][0], br[1][1]) for k, br in items], axis=0)
            dn = np.mean([k * np.interp(grid, br[2][0], br[2][1]) for k, br in items], axis=0)
            mean_peak = float(np.mean([br[0] for _k, br in items]))
            hold_a = float(np.mean([k * br[3] for k, br in items]))
            hold_b = float(np.mean([k * br[4] for k, br in items]))
            xs += list(up) + [hold_a, hold_b] + list(dn[::-1])
            ys += list(grid) + [mean_peak, mean_peak] + list(grid[::-1])
        if xs:
            out[g["name"]] = (xs, ys)
    return out


def comparison_file_name(group_names: Sequence[str], lang: str = "en", normalised: bool = False,
                         today: Optional[datetime] = None) -> str:
    """A file name that says what was compared, e.g.
    Comparison_MPSS048GG_30013699-30013800-33485313_2026-12-03.xlsx or
    Comparison_SMALC100CG_vs_SMALCTL050CG_2026-12-03.xlsx."""
    names = [re.sub(r'[<>:"/\\|?*\s]+', "-", str(n)).strip("-.") or "group" for n in group_names]
    head = "Vergleich" if lang == "de" else "Comparison"
    date = (today or datetime.now()).strftime("%Y-%m-%d")
    if len(names) > 3:
        middle = f"{len(names)}-{'Gruppen' if lang == 'de' else 'groups'}_{names[0]}"
    else:
        middle = "_vs_".join(names)
        if len(names) > 1:
            common = names[0]
            for n in names[1:]:
                while common and not n.startswith(common):
                    common = common[:-1]
            cut = max(common.rfind("_"), common.rfind("-"))
            prefix = common[: cut + 1] if cut >= 2 else ""
            if prefix and all(len(n) > len(prefix) for n in names):
                middle = prefix + "-".join(n[len(prefix):] for n in names)
    if normalised:
        middle += "_bezogen" if lang == "de" else "_normalised"
    stem = f"{head}_{middle}"[:110].rstrip("_-")
    return f"{stem}_{date}.xlsx"


def compare_workbook(
    df: pd.DataFrame, groups: Sequence[dict], spec_by_id: dict, lang: str = "en",
    columns: Sequence | None = None, label_fn: Optional[Callable] = None,
    normalised: bool = False, warnings_by_id: Optional[dict] = None,
    curves_by_id: Optional[dict] = None,
) -> bytes:
    """`df`: cycle rows of every specimen in the groups, with StressLevel_MPa.
    `groups`: [{"name": ..., "ids": [...]}, ...]. `spec_by_id`: specimen id ->
    its row (material, number, label, h0_mm, ...). `columns`: the properties
    as shown on Compare (default: the six standard ones). `warnings_by_id`:
    specimen id -> [{"severity", "message"}, ...]."""
    t = lambda k, **kw: _T[k][lang].format(**kw) if kw else _T[k][lang]  # noqa: E731
    if columns is None:
        has_strain = "PermDef_cumulative_pct" in df.columns and df["PermDef_cumulative_pct"].notna().any()
        cols = [c for c in excel_cycle_columns(bool(has_strain)) if c.key in _SHEET and c.key in df.columns]
    else:
        cols = [c for c in columns if c.key in df.columns]
    label_of = label_fn or (lambda c: _col_label(c, lang))
    head_of = lambda c: label_of(c) + (f" ({c.unit})" if c.unit else "")  # noqa: E731
    names = [g["name"] for g in groups]
    stats = {c.key: {g["name"]: _stats(df, g["ids"], c.key) for g in groups} for c in cols}

    buf = io.BytesIO()
    book = xlsxwriter.Workbook(buf, {"in_memory": True, "nan_inf_to_errors": True})
    F = {
        "title": book.add_format({"bold": True, "font_size": 15}),
        "sub": book.add_format({"italic": True, "font_color": "#555555"}),
        "h2": book.add_format({"bold": True, "font_size": 12, "font_color": "#1F3864"}),
        "head": book.add_format({"bold": True, "text_wrap": True, "valign": "bottom",
                                 "bg_color": "#1F3864", "font_color": "#FFFFFF", "border": 1}),
        "wrap": book.add_format({"text_wrap": True, "valign": "top"}),
        "text": book.add_format({"valign": "top"}),
        "text_r": book.add_format({"valign": "top", "align": "right"}),
        "int": book.add_format({"num_format": "0", "valign": "top"}),
        "pct": book.add_format({"num_format": "+0%;-0%;0%", "valign": "top"}),
        "flag": book.add_format({"bold": True, "font_color": "#7F6000", "bg_color": "#FFF2CC", "valign": "top"}),
        "bad": book.add_format({"bold": True, "font_color": "#9C0006", "bg_color": "#FCE4E4", "valign": "top"}),
        "ok": book.add_format({"font_color": "#1E6B3A", "bg_color": "#E3F4E8", "valign": "top"}),
    }
    num_cache: dict = {}

    def num(fmt: str, yellow: bool = False):
        k = (fmt, yellow)
        if k not in num_cache:
            spec = {"num_format": fmt, "valign": "top"}
            if yellow:
                spec["bg_color"] = "#FFF2CC"
            num_cache[k] = book.add_format(spec)
        return num_cache[k]

    summary = book.add_worksheet(t("summary"))
    values = book.add_worksheet(t("values"))

    # ---------------------------------------------------------- values per step
    # Six tables one below the other, each with its chart next to it.
    values.write(0, 0, t("values"), F["title"])
    values.write(1, 0, t("prop_note", lim=SCATTER_LIMIT_PCT), F["sub"])
    ncols = 1 + 3 * len(names)
    refs: dict = {}
    r = 3
    for col in cols:
        levels = sorted({s for st in stats[col.key].values() for s in st["stress"]})
        top = r
        values.write(r, 0, head_of(col), F["h2"])
        r += 1
        hdr_row = r
        values.write(r, 0, t("stress_step"), F["head"])
        c = 1
        for g in names:
            for hdr in (f"{g} {t('mean')}", f"{g} SD", f"{g} n"):
                values.write(r, c, hdr, F["head"])
                c += 1
        values.set_row(r, 32)
        for level in levels:
            r += 1
            values.write_number(r, 0, level, F["int"])
            c = 1
            for g in names:
                st = stats[col.key][g]
                hit = st[st["stress"] == level]
                if not hit.empty:
                    h = hit.iloc[0]
                    yellow = h["n"] > 1 and h["cv"] > SCATTER_LIMIT_PCT
                    values.write_number(r, c, h["mean"], num(col.fmt, yellow))
                    values.write_number(r, c + 1, h["sd"], num(col.fmt))
                    values.write_number(r, c + 2, h["n"], F["int"])
                c += 3
        refs[col.key] = [(g, t("values"), hdr_row + 1, hdr_row + len(levels), 0, 1 + 3 * i, 2 + 3 * i)
                         for i, g in enumerate(names)] if levels else []
        if levels:
            values.insert_chart(top, ncols + 1, _chart(book, col, refs[col.key], head_of, t, 520, 300))
        # leave room for the chart (about 15 rows) before the next table
        r = max(r, top + 15) + 2
    values.set_column(0, 0, 14)
    values.set_column(1, ncols - 1, 12)

    # ---------------------------------------------------------- summary
    when = local_time(datetime.now().astimezone().isoformat())
    summary.write(0, 0, f"{t('title')}: {' · '.join(names)}", F["title"])
    summary.write(1, 0, f"{t('created', when=when)} · {t('basis_norm') if normalised else t('basis_specimen')}", F["sub"])
    r = 3
    summary.write(r, 0, t("groups_head"), F["h2"])
    r += 1
    for i, hdr in enumerate((t("group"), t("n_spec"), t("h0"), t("top_step"))):
        summary.write(r, i, hdr, F["head"])
    h0_all, tops = [], {}
    for g in groups:
        r += 1
        h0s = sorted({round(v, 3) for v in (_num(spec_by_id.get(s, {}).get("h0_mm")) for s in g["ids"]) if v})
        h0_all += h0s
        sub = df[df["specimen_id"].isin(g["ids"])]
        top = float(sub["StressLevel_MPa"].max()) if not sub.empty else None
        tops[g["name"]] = top
        summary.write(r, 0, g["name"], F["text"])
        summary.write_number(r, 1, len(g["ids"]), F["int"])
        summary.write(r, 2, ", ".join(f"{v:g}" for v in h0s) or "-", F["text_r"])
        if top is not None:
            summary.write_number(r, 3, top, F["int"])

    # Check before quoting: what the tool noticed, above the charts.
    flags: list[tuple] = []
    for sid, items in sorted((warnings_by_id or {}).items()):
        grp = next((g["name"] for g in groups if sid in g["ids"]), "")
        for item in items or []:
            if item.get("severity") in ("critical", "caution"):
                fmt = F["bad"] if item["severity"] == "critical" else F["flag"]
                flags.append((fmt, t("f_warn"), grp,
                              f"{specimen_name(spec_by_id.get(sid, {}))}: {item.get('message', '')}"))
    for col in cols:
        for g in names:
            st = stats[col.key][g]
            hot = st[(st["n"] > 1) & (st["cv"] > SCATTER_LIMIT_PCT)]
            if hot.empty:
                continue
            worst = hot.loc[hot["cv"].idxmax()]
            flags.append((F["flag"], t("f_scatter"), g, t(
                "f_scatter_d", prop=head_of(col), lim=SCATTER_LIMIT_PCT, steps=_steps_text(hot["stress"]),
                cv=worst["cv"], worst=worst["stress"])))
    for band, key_n, key_r in (("band_common", "Stiffness_common_n", "Stiffness_common_r2"),
                               ("band_relative", "Stiffness_relative_n", "Stiffness_relative_r2")):
        if key_n not in df.columns or key_r not in df.columns:
            continue
        for g in groups:
            for sid in g["ids"]:
                part = df[df["specimen_id"] == sid]
                n = pd.to_numeric(part[key_n], errors="coerce")
                r2 = pd.to_numeric(part[key_r], errors="coerce")
                weak = part[(n < QUALITY_MIN_POINTS) | (r2 < QUALITY_MIN_R2) | n.isna() | r2.isna()]
                if not weak.empty:
                    flags.append((F["flag"], t("f_fit"), g["name"], t(
                        "f_fit_d", spec=specimen_name(spec_by_id.get(sid, {})), band=t(band),
                        steps=_steps_text(weak["StressLevel_MPa"].dropna()), n=QUALITY_MIN_POINTS, r2=QUALITY_MIN_R2)))
    if h0_all and max(h0_all) > 1.05 * min(h0_all):
        flags.append((F["flag"], t("f_thick"), "", t("f_thick_dn" if normalised else "f_thick_d",
                                                     lo=f"{min(h0_all):g}", hi=f"{max(h0_all):g}")))
    top_vals = {v for v in tops.values() if v is not None}
    if len(top_vals) > 1:
        flags.append((F["flag"], t("f_prog"), "", t("f_prog_d", steps=" / ".join(f"{v:g}" for v in sorted(top_vals)))))

    r += 2
    summary.write(r, 0, t("check"), F["h2"])
    r += 1
    summary.write(r, 0, t("check_note"), F["sub"])
    r += 1
    if not flags:
        summary.write(r, 0, t("nothing"), F["ok"])
        r += 1
    else:
        for i, hdr in enumerate((t("what"), t("group"), t("detail"))):
            summary.write(r, i, hdr, F["head"])
        for fmt, what, grp, detail in flags:
            r += 1
            summary.write(r, 0, what, fmt)
            summary.write(r, 1, grp, F["text"])
            summary.merge_range(r, 2, r, 9, detail, F["wrap"])
            summary.set_row(r, 30 if len(detail) > 110 else 15)

    r += 2
    summary.write(r, 0, t("charts_head"), F["h2"])
    summary.write(r + 1, 0, t("charts_note"), F["sub"])
    r += 3
    shown = [c for c in cols if refs.get(c.key)]
    for i, col in enumerate(shown):
        summary.insert_chart(r + (i // 2) * 17, 0, _chart(book, col, refs[col.key], head_of, t, 520, 320),
                             {"x_offset": 0 if i % 2 == 0 else 530})
    # Mean stress-displacement curve per group, all steps.
    loops = {}
    if curves_by_id:
        level_by_cycle = {(sid, int(cy)): lv for sid, cy, lv in
                          df[["specimen_id", "Cycle", "StressLevel_MPa"]].itertuples(index=False)}
        scale = {}
        for g in groups:
            for sid in g["ids"]:
                h0 = _num(spec_by_id.get(sid, {}).get("h0_mm"))
                scale[sid] = (100.0 / h0 if h0 else None) if normalised else 1000.0
        loops = mean_curves(curves_by_id, groups, level_by_cycle, scale)
    curve_chart = curve_chart2 = None
    if loops:
        cv = book.add_worksheet(t("curves"))
        cv.write(0, 0, t("curves_title"), F["title"])
        cv.merge_range(1, 0, 3, 14, t("curves_note"), F["wrap"])
        x_name = t("strain_axis") if normalised else t("disp_axis")
        # the points behind the chart, in hidden columns
        c0 = 30
        series = []
        for i, (g, (xs, ys)) in enumerate(loops.items()):
            cx, cy = c0 + 2 * i, c0 + 2 * i + 1
            cv.write(0, cx, g)
            for j, (xv, yv) in enumerate(zip(xs, ys)):
                cv.write_number(1 + j, cx, float(xv))
                cv.write_number(1 + j, cy, float(yv))
            series.append((g, cx, cy, len(xs)))
            cv.set_column(cx, cy, None, None, {"hidden": True})

        def make(width, height):
            ch = book.add_chart({"type": "scatter", "subtype": "straight"})
            for i, (g, cx, cy, n) in enumerate(series):
                colour = PALETTE[i % len(PALETTE)]
                ch.add_series({"name": g, "categories": [t("curves"), 1, cx, n, cx],
                               "values": [t("curves"), 1, cy, n, cy],
                               "line": {"color": colour, "width": 1.75}})
            ch.set_title({"name": t("curves_title"), "name_font": {"size": 11, "bold": True}})
            ch.set_x_axis({"name": x_name, "name_font": {"size": 9, "bold": False}, "num_font": {"size": 8},
                           "min": 0, "major_gridlines": {"visible": False}})
            ch.set_y_axis({"name": t("stress_axis"), "name_font": {"size": 9, "bold": False},
                           "num_font": {"size": 8}, "min": 0,
                           "major_gridlines": {"visible": True, "line": {"color": "#E6E6E6"}}})
            ch.set_legend({"position": "bottom", "font": {"size": 8}})
            ch.show_hidden_data()
            ch.set_size({"width": width, "height": height})
            return ch

        curve_chart = make(1050, 560)
        cv.insert_chart(5, 0, curve_chart)
        cv.set_landscape()
        cv.set_paper(9)
        cv.fit_to_pages(1, 1)
        curve_chart2 = make(1050, 480)
        row = r + ((len(shown) + 1) // 2) * 17
        summary.write(row, 0, t("curves_title"), F["h2"])
        summary.write(row + 1, 0, t("curves_short"), F["sub"])
        summary.insert_chart(row + 2, 0, curve_chart2)

    summary.set_column(0, 0, 26)
    summary.set_column(1, 1, 20)
    summary.set_column(2, 3, 16)
    summary.set_column(4, 9, 11)
    # Print or save as PDF: landscape, one page wide.
    for sh in (summary, values):
        sh.set_landscape()
        sh.set_paper(9)
        sh.fit_to_pages(1, 0)
        sh.set_margins(0.4, 0.4, 0.5, 0.5)

    # ---------------------------------------------------------- specimens (with the group details)
    sp = book.add_worksheet(t("specimens"))
    sp.write(0, 0, t("specimens"), F["title"])
    sp.write(1, 0, t("spec_note"), F["sub"])
    hdrs = ([t("group"), t("material"), t("specimen"), t("stress_step"), t("cycle")]
            + [head_of(c) for c in cols] + [t("fit"), t("h0"), t("file"), t("full_name"), t("saved")])
    r0 = 3
    for i, hdr in enumerate(hdrs):
        sp.write(r0, i, hdr, F["head"])
    r = r0
    k = 5 + len(cols)
    for g in groups:
        for sid in g["ids"]:
            spec = spec_by_id.get(sid, {})
            part = df[df["specimen_id"] == sid].sort_values("Cycle")
            for _, row in part.iterrows():
                r += 1
                sp.write(r, 0, g["name"], F["text"])
                sp.write(r, 1, str(spec.get("material") or ""), F["text"])
                sp.write(r, 2, specimen_name(spec), F["text"])
                sp.write_number(r, 3, float(row["StressLevel_MPa"]), F["int"])
                sp.write_number(r, 4, int(row["Cycle"]), F["int"])
                for j, c in enumerate(cols):
                    v = _num(row.get(c.key))
                    if v is not None:
                        sp.write_number(r, 5 + j, v, num(c.fmt))
                n, r2 = _num(row.get("Stiffness_common_n")), _num(row.get("Stiffness_common_r2"))
                ok = n is not None and r2 is not None and n >= QUALITY_MIN_POINTS and r2 >= QUALITY_MIN_R2
                sp.write(r, k, t("ok") if ok else t("weak"), F["text"] if ok else F["flag"])
                h0 = _num(spec.get("h0_mm"))
                if h0 is not None:
                    sp.write_number(r, k + 1, h0, num("0.000"))
                sp.write(r, k + 2, str(spec.get("source_filename") or ""), F["text"])
                sp.write(r, k + 3, str(spec.get("label") or sid), F["text"])
                sp.write(r, k + 4, local_time(spec.get("created_utc")) if spec.get("created_utc") else "", F["text"])
    sp.set_row(r0, 44)
    sp.set_column(0, 1, 20)
    sp.set_column(2, 4, 10)
    sp.set_column(5, k, 14)
    sp.set_column(k + 1, k + 1, 12)
    sp.set_column(k + 2, k + 3, 44)
    sp.set_column(k + 4, k + 4, 18)
    sp.freeze_panes(r0 + 1, 3)
    if r > r0:
        sp.autofilter(r0, 0, r, len(hdrs) - 1)

    summary.activate()
    book.close()
    return buf.getvalue()


def _chart(book, col, refs, head_of, t, width: int, height: int):
    """Mean over stress step, one line per group, ±1 SD as error bars."""
    ch = book.add_chart({"type": "scatter", "subtype": "straight_with_markers"})
    for i, (g, sheet, r1, r2, xc, mc, sc) in enumerate(refs):
        colour = PALETTE[i % len(PALETTE)]
        q = sheet.replace("'", "''")
        sd = f"='{q}'!${_col(sc)}${r1 + 1}:${_col(sc)}${r2 + 1}"
        ch.add_series({
            "name": g,
            "categories": [sheet, r1, xc, r2, xc],
            "values": [sheet, r1, mc, r2, mc],
            "line": {"color": colour, "width": 2},
            "marker": {"type": "circle", "size": 6, "fill": {"color": colour}, "border": {"color": colour}},
            "y_error_bars": {"type": "custom", "plus_values": sd, "minus_values": sd,
                             "line": {"color": colour, "width": 1}},
        })
    ch.set_title({"name": head_of(col), "name_font": {"size": 11, "bold": True}})
    ch.set_x_axis({"name": t("x_axis"), "name_font": {"size": 9, "bold": False}, "num_font": {"size": 8},
                   "min": 0, "major_gridlines": {"visible": False}})
    ch.set_y_axis({"name": col.unit or "", "name_font": {"size": 9, "bold": False}, "num_font": {"size": 8},
                   "major_gridlines": {"visible": True, "line": {"color": "#E6E6E6"}}})
    ch.set_legend({"position": "bottom", "font": {"size": 8}})
    ch.set_size({"width": width, "height": height})
    return ch


def _col(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, rem = divmod(i - 1, 26)
        s = chr(65 + rem) + s
    return s
