"""Ingest: upload exports, preview what the engine sees before anything is
written, then commit. Mirrors `compression-tool preview` / `ingest` on the
CLI -- this view calls the exact same two functions, nothing is reimplemented."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

import streamlit as st
import streamlit.components.v1 as components

from ..core import Config
from ..dashboard_data import MAX_SPECIMENS, build_dashboard_data
from ..material_registry import load_materials
from ..persistence import Workspace
from ..pipeline import ingest, preview, preview_dashboard_data
from .common import config_form, dashboard_lang, inject_dashboard_lang, with_utm_animation

_UPLOAD_PREFIX = "compression_tool_upload_"
_DASHBOARD_TEMPLATE_PATH = (
    Path(__file__).parent / "templates" / "results_dashboard.html"
)
# How long an orphaned upload directory (left behind by a session that was
# killed rather than closed normally -- a browser tab crash, a re-deployed
# server -- is kept around before the sweep below removes it. Generous on
# purpose: it only has to outlive the longest plausible single ingest, not
# protect anything -- these are ephemeral copies of files the user still has.
_STALE_UPLOAD_MAX_AGE_S = 24 * 3600
# Sweep at most once per this many seconds per server PROCESS (a module-level
# guard, not per-session): the sweep is a full directory listing, wasteful to
# repeat on every widget interaction, and it only ever needs to catch what a
# normal per-session cleanup missed.
_SWEEP_INTERVAL_S = 3600
_last_sweep = 0.0

# EN/DE strings for this page's own chrome. Threaded through every helper as
# an `L` closure reading the one shared sidebar toggle (common.dashboard_lang),
# same pattern as every other translated view.
_T = {
    "header": {"en": "Ingest", "de": "Einlesen"},
    "subtitle": {"en": 'Upload the testXpert export(s) of one series, check the preview, then save.', "de": 'Die testXpert-Export(e) einer Serie hochladen, die Vorschau prüfen, dann speichern.'},
    "step1": {"en": "Upload", "de": "Hochladen"},
    "uploader_label": {"en": "Compression test export(s)", "de": "Druckversuchs-Exportdatei(en)"},
    "uploader_help": {"en": 'One or more .xlsx exports of the same series. Nothing is saved until you click Save to library.', "de": 'Eine oder mehrere .xlsx-Exporte derselben Serie. Gespeichert wird erst mit „In Bibliothek speichern“.'},
    "new_material": {"en": "+ Add new material…", "de": "+ Neues Material hinzufügen…"},
    "material_label": {"en": "Material", "de": "Material"},
    "material_placeholder_empty": {"en": 'e.g. PEEK-GF30, the first material in this library', "de": 'z. B. PEEK-GF30, das erste Material in dieser Bibliothek'},
    "material_help_empty": {"en": "Every material typed here becomes a pickable option next time, so it never has to be retyped or matched exactly again.",
        "de": "Jedes hier eingetippte Material wird beim nächsten Mal auswählbar, sodass es nie wieder exakt eingetippt werden muss."},
    "material_placeholder_pick": {"en": "Pick a material, or add a new one", "de": "Ein Material auswählen, oder ein neues hinzufügen"},
    "material_help_pick": {"en": 'Pick from the list rather than retyping the name, so "SteelMesh" and "Steel Mesh" never become two separate materials.', "de": 'Aus der Liste wählen statt den Namen neu zu tippen, damit „SteelMesh“ und „Steel Mesh“ nie zu zwei getrennten Materialien werden.'},
    "new_material_name": {"en": "New material name", "de": "Name des neuen Materials"},
    "new_material_placeholder": {"en": "e.g. PEEK-GF30", "de": "z. B. PEEK-GF30"},
    "filename_warning": {
        "en": "'{material}' looks like the export's file name, not a material "
              "code. A short code (e.g. 'T050LR1') reads far better as a "
              "Materials card and in Compare's legend - the file name itself "
              "is already kept, in full, on every specimen record. This can "
              "still be fixed after saving, from the Materials tab.",
        "de": "„{material}“ sieht wie der Dateiname des Exports aus, nicht wie "
              "ein Materialcode. Ein kurzer Code (z. B. „T050LR1“) liest sich "
              "als Materialkarte und in der Legende unter Vergleich deutlich besser "
              "- der Dateiname selbst wird bereits vollständig in jedem "
              "Probendatensatz aufbewahrt. Das lässt sich auch nach dem "
              "Speichern noch unter Materialien korrigieren."},
    "diff_materials_expander": {"en": "Different materials in this batch? ({n} files uploaded)",
        "de": "Unterschiedliche Materialien in diesem Stapel? ({n} Dateien hochgeladen)"},
    "diff_materials_caption": {
        "en": "Each file defaults to the Material picked above. Change a file "
              "here only if IT specifically belongs to a different material -- "
              "e.g. two exports for two different materials uploaded together, "
              "which would otherwise be silently combined into one material.",
        "de": "Jede Datei verwendet zunächst das oben gewählte Material. Eine "
              "Datei hier nur ändern, wenn SIE speziell zu einem anderen "
              "Material gehört -- z. B. zwei Exporte für zwei verschiedene "
              "Materialien, die zusammen hochgeladen wurden und sonst "
              "stillschweigend zu einem Material zusammengeführt würden."},
    "same_as_above": {"en": "(same as above)", "de": "(wie oben)"},
    "step2": {"en": "Thresholds", "de": "Schwellenwerte"},
    "optional": {"en": "Optional.", "de": "Optional."},
    "no_upload_info": {"en": "Upload one or more exports above to preview them.",
        "de": "Oben eine oder mehrere Exportdateien hochladen, um sie in der Vorschau zu sehen."},
    "step3": {"en": "Preview", "de": "Vorschau"},
    "step3_sub": {"en": "Check the files parse, then open the full interactive dashboard in a new tab, before anything is written.",
        "de": "Prüfen, ob die Dateien sich einlesen lassen, dann das vollständige interaktive Dashboard in einem neuen Tab öffnen, bevor etwas geschrieben wird."},
    "run_preview": {"en": "Run preview", "de": "Vorschau ausführen"},
    "preview_stale": {
        "en": "Upload or setting changed since this preview -- run it again to see the current file(s).",
        "de": "Upload oder Einstellung seit dieser Vorschau geändert -- erneut ausführen, um die aktuelle(n) Datei(en) zu sehen."},
    "analysing": {"en": "Analysing…", "de": "Wird analysiert…"},
    "skipped": {"en": "Skipped {name}: {why}", "de": "{name} übersprungen: {why}"},
    "nothing_to_chart": {"en": "Nothing to chart: every file failed to analyse, or had no cycles.",
        "de": "Nichts darzustellen: jede Datei ließ sich nicht analysieren oder hatte keine Zyklen."},
    "truncated_caption": {
        "en": "Showing the {max} most recent of {total} specimens; the "
              "dashboard's colour palette has a hard {max}-series limit.",
        "de": "Zeigt die {max} neuesten von {total} Proben; die Farbpalette des "
              "Dashboards hat ein hartes Limit von {max} Serien."},
    "open_in_new_tab": {"en": "Open dashboard in a new tab", "de": "Dashboard in neuem Tab öffnen"},
    "step4": {"en": 'Save', "de": 'Speichern'},
    "step4_sub": {"en": 'Saves the result in the library chosen in the sidebar. A file that is already saved is not saved again.', "de": 'Speichert das Ergebnis in der Bibliothek, die in der Seitenleiste gewählt ist. Eine bereits gespeicherte Datei wird nicht erneut gespeichert.'},
    "archive_checkbox": {"en": "Archive a copy of the uploaded file", "de": "Eine Kopie der hochgeladenen Datei archivieren"},
    "archive_help": {"en": 'Keeps a copy of the export in the Raw exports folder, so a result can always be traced back to its file and re-analysed later.', "de": 'Bewahrt eine Kopie des Exports im Ordner Raw exports auf, damit ein Ergebnis immer auf seine Datei zurückgeführt und später neu analysiert werden kann.'},
    "write_reports_checkbox": {"en": "Also write Excel/CSV/HTML per specimen",
        "de": "Zusätzlich Excel/CSV/HTML je Probe schreiben"},
    "write_reports_help": {
        "en": "Extra files for each specimen and run in the Records folder. Usually "
              "not needed: the material's combined Excel files and dashboard are "
              "always written (see Config → Exports).",
        "de": "Zusätzliche Dateien je Probe und Lauf im Ordner Records. Meist nicht "
              "nötig: die zusammengefassten Excel-Dateien und das Dashboard des "
              "Materials werden immer geschrieben (siehe Konfiguration → Exporte)."},
    "commit_button": {"en": 'Save to library', "de": 'In Bibliothek speichern'},
    "commit_error_no_material": {"en": 'Pick or type a material name above before saving.', "de": 'Vor dem Speichern oben einen Materialnamen auswählen oder eingeben.'},
    "committing": {"en": 'Saving…', "de": 'Wird gespeichert…'},
    "matched_existing": {
        "en": "'{typed}' matched to the existing material '{actual}' instead of creating a near-duplicate.",
        "de": "„{typed}“ wurde dem bestehenden Material „{actual}“ zugeordnet, "
              "statt ein Fast-Duplikat anzulegen."},
    "reports_locked": {"en": "Saved, but the Excel or dashboard of '{material}' could not be updated: {why}. Close that file, then go to Config → Exports and click Rebuild now.", "de": 'Gespeichert, aber Excel oder Dashboard von „{material}“ konnten nicht aktualisiert werden: {why}. Diese Datei schließen, dann unter Konfiguration → Exporte auf „Jetzt neu erstellen“ klicken.'},
    "ingested_success": {"en": "Saved {n} specimen(s) of '{material}' in {run_dir}", "de": '{n} Probe(n) von „{material}“ in {run_dir} gespeichert'},
}


def _step(n: int, title: str, sub: str = "") -> None:
    st.markdown(
        f'<div class="ct-step-head"><span class="ct-step">{n}</span><h3>{title}</h3></div>'
        + (f'<p class="ct-step-sub">{sub}</p>' if sub else ""),
        unsafe_allow_html=True,
    )


def _material_picker(ws: Workspace, L, *, key_suffix: str = "") -> str:
    """A picker, not a free-text box, once at least one material exists --
    "SteelMesh", "Steel Mesh" and "steel-mesh" typed on three different
    days become three materials that never compare against each other in
    Results or Compare, silently. Picking from what already exists is what
    prevents that; "+ Add new material" is the explicit, deliberate escape
    hatch for a genuinely new one. ingest() itself also normalizes a
    near-duplicate typed here to the existing entry as a second line of
    defence, so this is a nudge toward the right habit, not the only guard.

    `key_suffix` lets this be called more than once on the same rerun --
    _per_file_materials() below reuses it per uploaded file, which needs a
    distinct widget key per call or Streamlit would treat every call as the
    SAME widget instance.
    """
    materials = load_materials(ws)
    new_material = L("new_material")
    if not materials:
        return st.text_input(
            L("material_label"), key=f"ingest_material_text{key_suffix}",
            placeholder=L("material_placeholder_empty"),
            help=L("material_help_empty"),
        )
    choice = st.selectbox(
        L("material_label"), [new_material] + materials, index=None,
        key=f"ingest_material_select{key_suffix}",
        placeholder=L("material_placeholder_pick"),
        help=L("material_help_pick"),
    )
    if choice == new_material:
        return st.text_input(
            L("new_material_name"), key=f"ingest_material_new{key_suffix}",
            placeholder=L("new_material_placeholder"),
            label_visibility="collapsed",
        )
    return choice or ""


def _per_file_materials(ws: Workspace, uploaded, default_material: str, L) -> dict[int, str]:
    """Optional per-file material override for a multi-file upload.

    The bug this exists to fix: Ingest used to have exactly ONE Material
    field for the whole batch, so uploading two exports meant for two
    DIFFERENT materials together silently combined them into one material
    with all specimens under a single name -- no warning, no way to split
    them apart short of deleting and re-ingesting separately.

    Only shown once more than one file is attached, and every file defaults
    to "(same as above)" -- the common case (several files, one material)
    still needs zero extra clicks. Returns {file index: material name} for
    only the files someone actually overrode; a file left on the default is
    simply absent from the dict, and the caller falls back to
    `default_material` for it.
    """
    if len(uploaded) < 2:
        return {}
    _SAME = L("same_as_above")
    new_material = L("new_material")
    materials = load_materials(ws)
    overrides: dict[int, str] = {}
    with st.expander(L("diff_materials_expander", n=len(uploaded))):
        st.caption(L("diff_materials_caption"))
        for i, f in enumerate(uploaded):
            key_base = f"ingest_pf_{i}_{f.name}_{f.size}"
            options = [_SAME, new_material] + materials
            choice = st.selectbox(f.name, options, index=0, key=f"{key_base}_sel")
            if choice == new_material:
                typed = st.text_input(
                    L("new_material_name"), key=f"{key_base}_new",
                    label_visibility="collapsed", placeholder=L("new_material_placeholder"),
                )
                if typed.strip():
                    overrides[i] = typed.strip()
            elif choice != _SAME:
                overrides[i] = choice
    return overrides


def _resolve_material_groups(
    paths: list[Path], default_material: str, overrides: dict[int, str]
) -> dict[str, list[Path]]:
    """Groups `paths` by their resolved material -- an override for that
    index if one was picked in _per_file_materials(), else
    `default_material` -- preserving first-seen order. With no overrides
    (the common case) this is just `{default_material: paths}`, identical
    to the single ingest() call this replaced."""
    groups: dict[str, list[Path]] = {}
    for i, p in enumerate(paths):
        mat = overrides.get(i, default_material).strip()
        groups.setdefault(mat, []).append(p)
    return groups


def _preview_fingerprint(
    paths: list[Path], material_groups: dict[str, list[Path]], cfg: Config, gauge_confirmed: Optional[bool],
) -> tuple:
    """What Preview's own output actually depends on: the attached files
    (by resolved path -- _save_uploads gives a stable path per (name, size)
    upload, so this changes exactly when the attachment does), how they
    are split into materials, the thresholds and the gauge-length flag.

    The bug this exists to fix: the cached preview rows and "Open dashboard"
    button used to just sit in session_state until Preview was clicked
    again, so swapping in a DIFFERENT file (or a different material split,
    or a changed threshold) without re-running Preview left last time's
    dashboard on screen -- checked in the running app, a second material's specimens
    uploaded after previewing a first still showed the first's dashboard
    and button, nothing about the page said it was stale. render() compares
    this against what was cached at the last successful Preview and only
    renders the cached result when they still match.
    """
    groups = tuple(sorted(
        (mat, tuple(str(p) for p in group_paths))
        for mat, group_paths in material_groups.items()
    ))
    return (tuple(str(p) for p in paths), groups, cfg, gauge_confirmed)


def _looks_like_a_filename(material: str, uploaded) -> bool:
    """True if `material` is basically one of the uploaded files' own
    names, not a material code -- the export's file name (something like
    "Mehrstufiger Druckversuch Vergleichstest 2 T050LR1") typed straight
    into the Material field, unedited, is exactly what turns into a
    Materials card nobody can read at a glance and that everyone still has
    to guess the right short name for in Compare. Length is the tell: a
    real material code is short; a file name pasted whole is not."""
    if not material or len(material) < 20:
        return False
    stems = {Path(f.name).stem.casefold() for f in uploaded}
    key = material.casefold()
    return any(key == stem or stem in key or key in stem for stem in stems)


def _sweep_stale_uploads() -> None:
    """Best-effort cleanup for upload directories a crashed session never
    got to remove itself -- a browser tab killed mid-upload, a server
    redeploy. Per-session cleanup (below) is the normal path; this only
    catches what that missed, so it errs generous on age and silent on
    error rather than risk removing a directory a live session still owns."""
    global _last_sweep
    now = time.time()
    if now - _last_sweep < _SWEEP_INTERVAL_S:
        return
    _last_sweep = now
    base = Path(tempfile.gettempdir())
    cutoff = now - _STALE_UPLOAD_MAX_AGE_S
    for d in base.glob(f"{_UPLOAD_PREFIX}*"):
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _cleanup_upload_dir() -> None:
    d = st.session_state.pop("ingest_upload_dir", None)
    st.session_state.pop("ingest_upload_key", None)
    st.session_state.pop("ingest_upload_paths", None)
    if d:
        shutil.rmtree(d, ignore_errors=True)


def _save_uploads(files) -> list[Path]:
    """Copy uploaded files to a temp dir the engine can read a real path
    from. Cached in session_state and keyed on (name, size) per file: a
    Streamlit rerun re-executes this on every widget interaction, not only
    when the upload actually changes, so without the cache every checkbox
    toggle while a file is attached would silently leave behind another
    copy on disk that nothing ever deleted. A new upload -- or Commit,
    which consumes the copy -- replaces or clears the cached directory
    rather than accumulating another one beside it."""
    key = tuple((f.name, f.size) for f in files)
    if (
        st.session_state.get("ingest_upload_key") == key
        and st.session_state.get("ingest_upload_dir")
        and Path(st.session_state["ingest_upload_dir"]).exists()
    ):
        return [Path(p) for p in st.session_state["ingest_upload_paths"]]

    _cleanup_upload_dir()
    tmp_dir = Path(tempfile.mkdtemp(prefix=_UPLOAD_PREFIX))
    paths = []
    for f in files:
        p = tmp_dir / f.name
        p.write_bytes(f.getbuffer())
        paths.append(p)
    st.session_state["ingest_upload_key"] = key
    st.session_state["ingest_upload_dir"] = str(tmp_dir)
    st.session_state["ingest_upload_paths"] = [str(p) for p in paths]
    return paths


def _render_preview_errors(rows: list[dict]) -> None:
    """A file that failed to parse outright, nothing else. Preview used to
    also surface every CAUTION/CRITICAL diagnostic (a discard threshold, a
    provisional strain basis) here -- dropped: the dashboard
    (built separately, see _build_dashboard_preview/_render_dashboard_preview)
    is now the one place those are read from, not duplicated in two places.
    A file that could not be analysed at all is different -- silently
    showing nothing for it would look like Preview did nothing, not that
    the file was rejected."""
    for r in rows:
        if "error" in r:
            st.error(f"{Path(r['source_file']).name}: {r['error']}")


def _build_dashboard_preview(
    paths: list[Path], cfg: Config, material: str, gauge_confirmed: Optional[bool],
    material_by_path: Optional[dict[str, str]] = None,
) -> dict:
    """The same charted dashboard Results renders, for files that are not
    (and may never be) committed. Built entirely in memory via
    pipeline.preview_dashboard_data() -- nothing here writes to the
    workspace or registers a material, so re-checking an old export, or
    looking at a throwaway trial, never has to become a permanent Materials
    entry just to be looked at.

    Returns a plain dict rather than rendering directly, so the result can
    be cached in session_state and redisplayed on every later rerun (a
    checkbox ticked elsewhere in the form, say) without rebuilding it --
    the same reason `preview()`'s rows are cached rather than recomputed
    every run.
    """
    result = preview_dashboard_data(
        paths, cfg,
        material=material.strip() if material and material.strip() else None,
        material_by_path=material_by_path,
        gauge_length_confirmed=gauge_confirmed,
    )
    html = None
    if result["payloads"]:
        data = build_dashboard_data(result["payloads"], result["curves"])
        html = inject_dashboard_lang(_DASHBOARD_TEMPLATE_PATH.read_text(encoding="utf-8").replace(
            "/*__DATA__*/", json.dumps(data)
        ))
    return {
        "skipped": result["skipped"],
        "truncated": result["truncated"],
        "total_specimens": result["total_specimens"],
        "html": html,
    }


_OPEN_IN_NEW_TAB_HEIGHT_PX = 56


def _open_in_new_tab_button(html: str, label: str) -> None:
    """A button that opens `html` as a genuine new browser tab -- a real
    page, not an iframe embedded in the Ingest page itself.

    Not `st.link_button` to a `data:` URL: modern Chromium refuses that as
    a TOP-LEVEL navigation outright (checked in the running app -- a plain `<a
    href="data:...", target="_blank">` click produces nothing, no new tab,
    no error) -- a spoofing-prevention restriction Chrome shipped some
    years back that specifically targets the data: scheme. blob: URLs are
    not covered by it: this builds the page as a Blob client-side, in the
    button's own click handler, and window.open()s the object URL that
    creates -- checked in the running app to actually open a working new tab with the
    dashboard rendered.
    """
    # The dashboard template has its own <script> tags -- embedded verbatim
    # inside a JSON string, a literal "</script" in there closes THIS
    # function's own outer <script> tag early as far as the browser's HTML
    # parser is concerned (it does not know or care that it is sitting
    # inside a JS string), truncating the click handler and spilling the
    # rest of the JS as literal page text. Splitting the sequence keeps it
    # byte-identical once JS-parsed (\/ is just /) while no longer matching
    # a closing tag.
    payload = json.dumps(html).replace("</script", "<\\/script").replace("</SCRIPT", "<\\/SCRIPT")
    snippet = f"""
<div style="font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif">
<style>
  #ct-open-dashboard{{
    display:inline-flex; align-items:center; gap:.5rem;
    background:#2a78d6; color:#fff; border:none; border-radius:.4rem;
    padding:.5rem 1rem; font-size:.92rem; font-weight:600; cursor:pointer;
  }}
  #ct-open-dashboard:hover{{ filter:brightness(1.08); }}
  @media (prefers-color-scheme: dark){{
    #ct-open-dashboard{{ background:#3987e5; }}
  }}
</style>
<button id="ct-open-dashboard">↗ {label}</button>
</div>
<script>
  document.getElementById('ct-open-dashboard').addEventListener('click', function() {{
    const blob = new Blob([{payload}], {{type: 'text/html'}});
    const url = URL.createObjectURL(blob);
    window.open(url, '_blank');
  }});
</script>
"""
    components.html(snippet, height=_OPEN_IN_NEW_TAB_HEIGHT_PX)


def _render_dashboard_preview(state: dict, L) -> None:
    for name, why in state["skipped"]:
        st.warning(L("skipped", name=name, why=why))
    if not state["html"]:
        st.warning(L("nothing_to_chart"))
        return
    if state["truncated"]:
        st.caption(L("truncated_caption", max=MAX_SPECIMENS, total=state["total_specimens"]))
    _open_in_new_tab_button(state["html"], L("open_in_new_tab"))


def render(ws: Workspace) -> None:
    _sweep_stale_uploads()
    lang = dashboard_lang()

    def L(key: str, **kw) -> str:
        s = _T[key][lang]
        return s.format(**kw) if kw else s

    st.header(L("header"))
    st.caption(L("subtitle"))

    _step(1, L("step1"))
    uploaded = st.file_uploader(
        L("uploader_label"), type=["xlsx"], accept_multiple_files=True,
        label_visibility="collapsed",
        help=L("uploader_help"),
    )
    # Holds are always found from the data (PL-0087 holds every step), so
    # there is no "test has a hold" switch to set here.
    material = _material_picker(ws, L)

    if uploaded and _looks_like_a_filename(material, uploaded):
        st.warning(L("filename_warning", material=material))

    per_file_material = _per_file_materials(ws, uploaded, material, L) if uploaded else {}

    st.divider()
    _step(2, L("step2"), L("optional"))
    cfg = config_form()

    if not uploaded:
        # Nothing attached (including "no longer attached" -- the uploader
        # was cleared): no reason to keep a copy of files that are no
        # longer in the form around on disk.
        _cleanup_upload_dir()
        st.info(L("no_upload_info"))
        return
    paths = _save_uploads(uploaded)
    # Gauge length is decided from the displacement channel at analysis
    # time (diagnostics.resolve_gauge_confirmed); nothing to ask here.
    gauge_confirmed = None
    material_groups = _resolve_material_groups(paths, material.strip(), per_file_material)
    preview_fp = _preview_fingerprint(paths, material_groups, cfg, gauge_confirmed)

    st.divider()
    _step(3, L("step3"), L("step3_sub"))
    if st.button(L("run_preview"), icon=":material/visibility:"):
        # Invert material_groups (material -> its paths) back into path ->
        # material, so a multi-material batch previews with each specimen
        # correctly labelled instead of all of them under one material --
        # the same split Commit below uses, just for the look-before-you-commit
        # dashboard. None when there is only one group (the common case):
        # _build_dashboard_preview then falls back to its old single-material
        # behaviour exactly as before.
        material_by_path = (
            {str(p): mat for mat, group_paths in material_groups.items() for p in group_paths}
            if len(material_groups) > 1 else None
        )

        def _preview_and_build_dashboard() -> tuple[list[dict], dict]:
            # One click, one animation, both calls -- not a second button
            # that only appears (and still has to be clicked and waited on
            # again) once this one finishes. "Open dashboard in a new tab"
            # popping in once this is done IS the "preview finished, look
            # at the results" signal, not a separate step to notice and act on.
            rows_ = preview(paths, cfg, gauge_length_confirmed=gauge_confirmed)
            dashboard_ = _build_dashboard_preview(
                paths, cfg, material, gauge_confirmed, material_by_path=material_by_path,
            )
            return rows_, dashboard_

        rows, dashboard_state = with_utm_animation(L("analysing"), _preview_and_build_dashboard)
        st.session_state["ingest_preview_rows"] = rows
        st.session_state["ingest_preview_dashboard"] = dashboard_state
        st.session_state["ingest_preview_fingerprint"] = preview_fp

    # Only rendered when the cached preview still describes what is
    # actually attached right now -- see _preview_fingerprint's own
    # docstring for the stale-dashboard bug this stops.
    cached_fp = st.session_state.get("ingest_preview_fingerprint")
    if cached_fp == preview_fp:
        rows = st.session_state.get("ingest_preview_rows")
        if rows:
            _render_preview_errors(rows)
        dashboard_state = st.session_state.get("ingest_preview_dashboard")
        if dashboard_state:
            _render_dashboard_preview(dashboard_state, L)
    elif cached_fp is not None:
        st.caption(L("preview_stale"))

    st.divider()
    _step(4, L("step4"), L("step4_sub"))
    c1, c2 = st.columns(2)
    with c1:
        archive_originals = st.checkbox(
            L("archive_checkbox"), value=True,
            help=L("archive_help"),
        )
    with c2:
        write_reports = st.checkbox(
            # Off by default: five extra files per specimen slow OneDrive
            # down and can lock folders; the combined workbook and
            # dashboard of the material are always written.
            L("write_reports_checkbox"), value=False,
            help=L("write_reports_help"),
        )
    if st.button(L("commit_button"), type="primary", icon=":material/save:"):
        if any(not mat for mat in material_groups):
            st.error(L("commit_error_no_material"))
        else:
            # One ingest() call PER MATERIAL GROUP, not one call for the
            # whole upload -- ingest() only ever accepts a single material
            # for everything it is given, so a batch split across materials
            # (via the "Different materials in this batch?" section above)
            # would otherwise land every specimen under just one of them.
            # With no split, material_groups is {material: paths} -- one
            # group, one call, identical to before.
            results = with_utm_animation(
                L("committing"),
                lambda: [
                    ingest(
                        group_paths, ws, material=mat, cfg=cfg,
                        gauge_length_confirmed=gauge_confirmed,
                        archive_originals=archive_originals,
                        write_reports=write_reports,
                    )
                    for mat, group_paths in material_groups.items()
                ],
            )
            # The uploaded copy has done its job -- ingest() has already
            # archived (or hashed) and read every file -- so there is
            # nothing left for it to do on disk.
            _cleanup_upload_dir()
            # zip() relies on `results` having been built in the exact same
            # order as material_groups.items() just above -- true because
            # dicts preserve insertion order and the list comprehension
            # iterates that same mapping once, in order.
            for mat, result in zip(material_groups.keys(), results):
                if result.material != mat:
                    st.info(L("matched_existing", typed=mat, actual=result.material))
                # Nothing new saved (every file was already in the library):
                # only the skip reasons below, no "ingested 0" success line.
                if result.specimens:
                    st.success(L("ingested_success", n=len(result.specimens), material=result.material, run_dir=result.run_dir))
                    if result.export_problem:
                        st.warning(L("reports_locked", material=result.material, why=result.export_problem))
                    st.code(result.summary())
                for name, why in result.skipped:
                    st.warning(L("skipped", name=name, why=why))
