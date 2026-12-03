"""Excel report for the Compare page.

Sheets, in this order:
  Summary                 what is compared, the key properties at the highest
                          stress step every group reached (mean, SD and the
                          difference to group 1), and one chart per property
  Check before quoting    automatic notes: high scatter between specimens,
                          weak stiffness fits, different thicknesses or test
                          programmes, warnings from the tests
  one sheet per property  mean, SD and n per group and stress step, with its chart
  Specimens               every specimen's own value per step
  Groups                  which specimens are in each group, and where they came from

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
    "prop_note": {"en": "Mean, standard deviation (SD) and number of specimens (n) per group and stress step. "
                        "Yellow: SD ÷ mean above {lim:g} %.",
                  "de": "Mittelwert, Standardabweichung (SD) und Anzahl Proben (n) je Gruppe und Laststufe. "
                        "Gelb: SD ÷ Mittelwert über {lim:g} %."},
    "check_note": {"en": "Points found automatically in the data. Read them before you quote a number from this file.",
                   "de": "Automatisch in den Daten gefundene Punkte. Vor dem Zitieren einer Zahl aus dieser Datei lesen."},
    "what": {"en": "What", "de": "Was"},
    "detail": {"en": "Detail", "de": "Einzelheiten"},
    "nothing": {"en": "Nothing to report: no high scatter, no weak fits, no warnings.",
                "de": "Nichts zu melden: keine große Streuung, keine schwachen Anpassungen, keine Warnungen."},
    "f_scatter": {"en": "High scatter", "de": "Große Streuung"},
    "f_scatter_d": {"en": "{prop}: specimens differ by more than {lim:g} % at {steps} MPa (largest {cv:.0f} % at {worst:g} MPa). Look at the single values on the 'Specimens' sheet.",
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
    "f_prog_d": {"en": "The groups end at different stress steps ({steps} MPa). The 'Summary' table uses the highest step all groups reached.",
                 "de": "Die Gruppen enden bei unterschiedlichen Laststufen ({steps} MPa). Die Tabelle in „Übersicht“ nutzt die höchste Stufe, die alle Gruppen erreicht haben."},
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


def _sheet_name(col, label_of, lang: str, used: set) -> str:
    """Short, unique sheet name (31 characters, no / \\ ? * [ ] :)."""
    if col.key in _SHEET:
        name = _SHEET[col.key][1 if lang == "de" else 0]
    else:
        name = label_of(col)
        if col.unit and col.unit not in name and len(name) + len(col.unit) < 31:
            name = f"{name} {col.unit}"
    for ch in "/\\?*[]:":
        name = name.replace(ch, " ")
    name = name[:31].strip()
    base, i = name, 2
    while name.lower() in {u.lower() for u in used}:
        name = f"{base[:28]} {i}"
        i += 1
    used.add(name)
    return name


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
    check = book.add_worksheet(t("check"))

    # ---------------------------------------------------------- property sheets
    used: set = {t("summary").lower(), t("check").lower(), t("specimens").lower(), t("groups_sheet").lower()}
    refs: dict = {}
    for col in cols:
        name = _sheet_name(col, label_of, lang, used)
        sh = book.add_worksheet(name)
        sh.write(0, 0, head_of(col), F["title"])
        sh.write(1, 0, t("prop_note", lim=SCATTER_LIMIT_PCT), F["sub"])
        levels = sorted({s for st in stats[col.key].values() for s in st["stress"]})
        r0 = 3
        sh.write(r0, 0, t("stress_step"), F["head"])
        c = 1
        for g in names:
            for hdr in (f"{g} {t('mean')}", f"{g} SD", f"{g} n"):
                sh.write(r0, c, hdr, F["head"])
                c += 1
        for j, level in enumerate(levels):
            r = r0 + 1 + j
            sh.write_number(r, 0, level, F["int"])
            c = 1
            for g in names:
                st = stats[col.key][g]
                hit = st[st["stress"] == level]
                if not hit.empty:
                    h = hit.iloc[0]
                    yellow = h["n"] > 1 and h["cv"] > SCATTER_LIMIT_PCT
                    sh.write_number(r, c, h["mean"], num(col.fmt, yellow))
                    sh.write_number(r, c + 1, h["sd"], num(col.fmt))
                    sh.write_number(r, c + 2, h["n"], F["int"])
                c += 3
        last = r0 + len(levels)
        refs[col.key] = [(g, name, r0 + 1, last, 0, 1 + 3 * i, 2 + 3 * i) for i, g in enumerate(names)]
        sh.set_row(r0, 32)
        sh.set_column(0, 0, 14)
        sh.set_column(1, 3 * len(names), 12)
        sh.freeze_panes(r0 + 1, 1)
        if levels:
            sh.insert_chart(r0, 3 * len(names) + 2, _chart(book, col, refs[col.key], head_of, t, 620, 360))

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

    r += 2
    summary.write(r, 0, t("key_head"), F["h2"])
    r += 1
    summary.write(r, 0, t("key_note", lim=SCATTER_LIMIT_PCT), F["sub"])
    r += 1
    hdrs = [t("property"), t("at_step")]
    for i, g in enumerate(names):
        hdrs += [f"{g} {t('mean')}", f"{g} SD"]
        if i > 0:
            hdrs.append(t("diff", g1=names[0]))
    for i, hdr in enumerate(hdrs):
        summary.write(r, i, hdr, F["head"])
    summary.set_row(r, 44)
    for col in cols:
        r += 1
        per = stats[col.key]
        common = None
        for g in names:
            have = set(per[g]["stress"])
            common = have if common is None else common & have
        level = max(common) if common else None
        summary.write(r, 0, head_of(col), F["text"])
        if level is None:
            continue
        summary.write_number(r, 1, level, F["int"])
        c, base = 2, None
        for i, g in enumerate(names):
            h = per[g][per[g]["stress"] == level].iloc[0]
            yellow = h["n"] > 1 and h["cv"] > SCATTER_LIMIT_PCT
            summary.write_number(r, c, h["mean"], num(col.fmt, yellow))
            summary.write_number(r, c + 1, h["sd"], num(col.fmt))
            c += 2
            if i == 0:
                base = h["mean"]
            else:
                if base:
                    summary.write_number(r, c, (h["mean"] - base) / abs(base), F["pct"])
                c += 1
    summary.set_column(0, 0, 40)
    summary.set_column(1, 1, 10)
    summary.set_column(2, len(hdrs), 13)

    r += 2
    summary.write(r, 0, t("charts_head"), F["h2"])
    summary.write(r + 1, 0, t("charts_note"), F["sub"])
    r += 3
    for i, col in enumerate(cols):
        if not refs.get(col.key) or not any(not s.empty for s in stats[col.key].values()):
            continue
        summary.insert_chart(r + (i // 2) * 16, 0, _chart(book, col, refs[col.key], head_of, t, 470, 300),
                             {"x_offset": 0 if i % 2 == 0 else 480})

    # ---------------------------------------------------------- check before quoting
    check.write(0, 0, t("check"), F["title"])
    check.write(1, 0, t("check_note"), F["sub"])
    for i, hdr in enumerate((t("what"), t("group"), t("detail"))):
        check.write(3, i, hdr, F["head"])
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
    r = 4
    if not flags:
        check.write(r, 0, t("nothing"), F["text"])
    for fmt, what, grp, detail in flags:
        check.write(r, 0, what, fmt)
        check.write(r, 1, grp, F["text"])
        check.write(r, 2, detail, F["wrap"])
        r += 1
    check.set_column(0, 0, 26)
    check.set_column(1, 1, 24)
    check.set_column(2, 2, 110)
    check.freeze_panes(4, 0)

    # ---------------------------------------------------------- specimens
    sp = book.add_worksheet(t("specimens"))
    sp.write(0, 0, t("specimens"), F["title"])
    sp.write(1, 0, t("spec_note"), F["sub"])
    hdrs = ([t("group"), t("material"), t("specimen"), t("stress_step"), t("cycle")]
            + [head_of(c) for c in cols] + [t("fit")])
    r0 = 3
    for i, hdr in enumerate(hdrs):
        sp.write(r0, i, hdr, F["head"])
    r = r0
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
                sp.write(r, 5 + len(cols), t("ok") if ok else t("weak"), F["text"] if ok else F["flag"])
    sp.set_row(r0, 44)
    sp.set_column(0, 1, 20)
    sp.set_column(2, 4, 10)
    sp.set_column(5, 5 + len(cols), 14)
    sp.freeze_panes(r0 + 1, 3)
    if r > r0:
        sp.autofilter(r0, 0, r, len(hdrs) - 1)

    # ---------------------------------------------------------- groups
    gs = book.add_worksheet(t("groups_sheet"))
    gs.write(0, 0, t("groups_sheet"), F["title"])
    hdrs = [t("group"), t("material"), t("specimen"), t("h0"), t("file"), t("full_name"), t("saved")]
    for i, hdr in enumerate(hdrs):
        gs.write(2, i, hdr, F["head"])
    r = 2
    for g in groups:
        for sid in g["ids"]:
            spec = spec_by_id.get(sid, {})
            r += 1
            gs.write(r, 0, g["name"], F["text"])
            gs.write(r, 1, str(spec.get("material") or ""), F["text"])
            gs.write(r, 2, specimen_name(spec), F["text"])
            h0 = _num(spec.get("h0_mm"))
            if h0 is not None:
                gs.write_number(r, 3, h0, num("0.000"))
            gs.write(r, 4, str(spec.get("source_filename") or ""), F["text"])
            gs.write(r, 5, str(spec.get("label") or sid), F["text"])
            gs.write(r, 6, local_time(spec.get("created_utc")) if spec.get("created_utc") else "", F["text"])
    gs.set_column(0, 1, 22)
    gs.set_column(2, 3, 12)
    gs.set_column(4, 5, 48)
    gs.set_column(6, 6, 18)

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
