"""
compare_view.py's per-group material filter -- narrows a group's specimen
picker to one material at a time, instead of always listing every specimen
in the workspace flat. Exercised through AppTest (not a pure function): the
whole point is what the SELECTBOX does to the MULTISELECT next to it, which
is genuinely UI wiring, not something to fake with a plain function call.
"""

from __future__ import annotations

from streamlit.testing.v1 import AppTest

from compression_tool import Workspace, ingest


def _app() -> None:
    # AppTest.from_function() re-execs this function's own source in an
    # isolated namespace -- see test_webapp_auth.py's _app() for the same
    # note. The workspace path is passed in via an env var (set by the test,
    # in the same process AppTest runs in) since this function takes no
    # arguments of its own.
    import os

    from compression_tool.persistence import Workspace
    from compression_tool.webapp import compare_view

    ws = Workspace.at(os.environ["_CT_TEST_WORKSPACE_ROOT"])
    compare_view.render(ws)


def _run(monkeypatch, workspace) -> AppTest:
    monkeypatch.setenv("_CT_TEST_WORKSPACE_ROOT", str(workspace))
    return AppTest.from_function(_app).run()


def test_group_defaults_to_one_materials_specimens(monkeypatch, workspace, single_file, series_file):
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    assert not at.exception

    filter0 = at.selectbox(key="cmp_material_filter_0")
    assert filter0.value == "MatA"
    specimens0 = at.multiselect(key="cmp_specimens_0_MatA")
    assert len(specimens0.value) == 1
    assert len(specimens0.options) == 1


def test_switching_the_filter_repopulates_with_the_new_materials_specimens(
    monkeypatch, workspace, single_file, series_file
):
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    at.selectbox(key="cmp_material_filter_0").set_value("MatB").run()

    # The old key's widget is gone; the new one starts pre-filled with
    # MatB's two specimens, not still carrying MatA's single pick.
    specimens0 = at.multiselect(key="cmp_specimens_0_MatB")
    assert len(specimens0.value) == 2
    assert len(specimens0.options) == 2


def test_summary_table_shows_the_six_headline_metrics_per_group(
    monkeypatch, workspace, single_file, series_file
):
    """The "Key properties by group" table added alongside the per-cycle
    chart: one row per group, one column per headline metric -- the exact
    six schema.py trims every other user-facing surface down to, not the
    supporting/detail columns that were removed."""
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    assert not at.exception

    table = at.dataframe[0].value
    assert list(table["Group"]) == ["MatA", "MatB"]
    # One column per headline metric, each naming the stress step it was
    # read at: the highest step every group has a value for.
    names = [c.split(" @ ")[0] for c in table.columns]
    assert names == [
        "Group", "n",
        "Stiffness (common band) (MPa/mm)",
        "Stiffness (relative band) (MPa/mm)",
        "Maximum displacement (mm)",
        "Total deformation (mm)",
        "Creep at peak load (mm)",
        "Energy dissipated (MPa*mm)",
    ]
    steps = {c.split(" @ ")[0]: c.split(" @ ")[1] for c in table.columns if " @ " in c}
    assert steps["Stiffness (common band) (MPa/mm)"] == "450 MPa"
    # The last step has no total deformation, so it is read one step lower.
    assert steps["Total deformation (mm)"] == "400 MPa"
    # MatA is the single_file fixture: one specimen, so its row is that
    # specimen's own values, unaveraged -- n=1.
    assert int(table.loc[table["Group"] == "MatA", "n"].iloc[0]) == 1


def test_all_materials_starts_the_group_empty_not_the_whole_workspace(
    monkeypatch, workspace, single_file, series_file
):
    """The scaling fix this exists for: a workspace with many materials must
    not dump every specimen into a group's multiselect by default just
    because 'All materials' was picked -- that is exactly the flat,
    unscoped list the material filter is meant to replace."""
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    at.selectbox(key="cmp_material_filter_0").set_value("All materials").run()

    specimens0 = at.multiselect(key="cmp_specimens_0_All materials")
    assert specimens0.value == []
    assert len(specimens0.options) == 3


def test_cycles_line_up_on_the_stress_axis():
    """Peaks that differ by a fraction of a MPa land on one stress step, and a
    run with fewer steps (PL-0087 Case B) still lines up at the same stresses."""
    import pandas as pd

    from compression_tool.webapp.compare_view import _metric_by_stress, _stress_level

    df = pd.DataFrame({
        "specimen_id": ["a", "a", "b", "b", "b"],
        "Cycle": [1, 2, 1, 2, 3],
        "PeakStress_MPa": [49.8, 100.3, 50.2, 99.9, 150.1],
        "k": [10.0, 12.0, 14.0, 16.0, 18.0],
    })
    df["StressLevel_MPa"] = _stress_level(df["PeakStress_MPa"])
    assert list(df["StressLevel_MPa"]) == [50.0, 100.0, 50.0, 100.0, 150.0]

    agg = _metric_by_stress(df, [{"name": "G", "ids": ["a", "b"]}], "k")
    assert list(agg["stress"]) == [50.0, 100.0, 150.0]
    assert list(agg["mean"]) == [12.0, 14.0, 18.0]
    assert list(agg["n"]) == [2, 2, 1]
    assert agg.loc[agg["stress"] == 150.0, "sd"].iloc[0] == 0.0


def test_raw_curves_can_be_narrowed_to_one_stress_step(
    monkeypatch, workspace, single_file, series_file
):
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    assert not at.exception
    # Off by default: the heaviest part of the page is only drawn on request.
    assert not [w for w in at.selectbox if w.key == "cmp_curve_step"]
    at.checkbox(key="cmp_curves_show").check().run()
    assert not at.exception
    step = at.selectbox(key="cmp_curve_step")
    # Defaults to the highest step every group reached, not "all steps".
    assert step.value is not None
    assert len(step.options) > 2
    step.set_value(step.options[0]).run()  # "All steps"
    assert not at.exception


def test_compare_starts_with_two_groups_however_many_materials(
    monkeypatch, workspace, single_file, series_file, four_specimen_file
):
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")
    ingest([four_specimen_file], ws, material="MatC")

    at = _run(monkeypatch, workspace)
    assert not at.exception
    assert at.number_input[0].value == 2


def test_total_deformation_is_compared_in_percent_when_every_specimen_has_h0(
    monkeypatch, workspace, series_file, four_specimen_file
):
    """% of h0 is the fair unit between different thicknesses and is what
    the Results chart shows; Compare must use it too."""
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="MatA")
    ingest([four_specimen_file], ws, material="MatB")

    at = _run(monkeypatch, workspace)
    assert not at.exception
    names = [c.split(" @ ")[0] for c in at.dataframe[0].value.columns]
    assert "Total deformation (%)" in names
    assert "Total deformation (mm)" not in names


def test_normalised_values_are_the_stored_values_scaled_by_h0(workspace, series_file):
    """Modulus = stiffness x h0, strain = displacement / h0 x 100, energy per
    volume = energy / h0 -- nothing else, nothing measured anew."""
    import pandas as pd
    from compression_tool import knowledge_base as kb
    from compression_tool.normalise import add_normalised
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="MatA")
    conn = kb.connect(ws.db_path)
    ids = list(kb.list_specimens(conn)["specimen_id"])
    df = add_normalised(kb.cycles_for_specimens(conn, ids))
    h0 = pd.to_numeric(df["h0_mm"])
    assert (df["Modulus_common_MPa"] - df["Stiffness_common_MPa_per_mm"] * h0).abs().max() < 1e-6
    assert (df["MaxStrain_norm_pct"] - df["MaxDisp_mm"] / h0 * 100).abs().max() < 1e-9
    assert (df["Energy_norm_MJ_m3"] - df["Energy_dissipated_MPa_mm"] / h0).abs().max() < 1e-9
    # the stored % twin agrees with the recomputed one
    ok = df["PermDef_cumulative_pct"].notna()
    assert (df.loc[ok, "PermDef_norm_pct"] - df.loc[ok, "PermDef_cumulative_pct"]).abs().max() < 1e-9


def test_compare_switches_to_normalised_values(
    monkeypatch, workspace, series_file, four_specimen_file
):
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="MatA")
    ingest([four_specimen_file], ws, material="MatB")
    at = _run(monkeypatch, workspace)
    assert not at.exception
    names = [c.split(" @ ")[0] for c in at.dataframe[0].value.columns]
    assert "Stiffness (common band) (MPa/mm)" in names
    at.radio(key="cmp_basis").set_value(1).run()
    assert not at.exception
    names = [c.split(" @ ")[0] for c in at.dataframe[0].value.columns]
    assert "Modulus (common band) (MPa)" in names
    assert "Energy dissipated per volume (MJ/m³)" in names


def test_group_name_follows_the_material_unless_typed(monkeypatch, workspace, single_file, series_file, four_specimen_file):
    ws = Workspace.at(workspace).ensure()
    ingest([single_file], ws, material="MatA")
    ingest([series_file], ws, material="MatB")
    ingest([four_specimen_file], ws, material="MatC")
    at = _run(monkeypatch, workspace)
    assert at.text_input(key="cmp_name_0").value == "MatA"
    at.selectbox(key="cmp_material_filter_0").set_value("MatC").run()
    assert not at.exception
    assert at.text_input(key="cmp_name_0").value == "MatC"
    # a name the user typed stays when the material changes
    at.text_input(key="cmp_name_0").set_value("Batch 7").run()
    at.selectbox(key="cmp_material_filter_0").set_value("MatB").run()
    assert at.text_input(key="cmp_name_0").value == "Batch 7"
