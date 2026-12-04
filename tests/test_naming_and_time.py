"""Short specimen names, readable local times and the Compare workbook."""

from __future__ import annotations

import io

import pandas as pd
from openpyxl import load_workbook

from compression_tool.compare_export import comparison_file_name, compare_workbook
from compression_tool.naming import short_name, short_names
from compression_tool.timefmt import local_time


def test_short_name_drops_the_repeated_words_and_keeps_the_specimen():
    assert short_name("Demo-A compression test_S1") == "Demo-A · S1"
    assert short_name("Mehrstufiger_Druckversuch_PU-Schaum_200kg_S3") == "PU-Schaum 200kg · S3"
    assert short_name("0574409bed95_Mat-1-compression-test_S2") == "Mat-1 · S2"
    assert short_name("Mehrstufiger Druckversuch_S1") == "S1"
    assert short_name("Probe 7") == "Probe 7"


def test_short_name_cuts_very_long_file_parts():
    name = short_name("Sehr_langer_Dateiname_mit_vielen_Angaben_2026-11-03_S2")
    assert name.endswith("… · S2")
    assert len(name) <= 28 + len(" · S2")


def test_short_names_never_show_two_different_specimens_alike():
    assert short_names(["A_S1", "A S1", "A_S2"]) == ["A · S1", "A · S1 (2)", "A · S2"]


def test_local_time_is_readable_and_leaves_other_text_alone():
    shown = local_time("2026-11-26T10:04:21+00:00")
    assert len(shown) == len("26.11.2026 11:04") and shown[2] == "." and shown[5] == "."
    assert local_time("2026-11-26T10:04:21+00:00", date_only=True).endswith(".2026")
    assert local_time("not a time") == "not a time"
    assert local_time(None) == "-"


def test_compare_workbook_gives_mean_sd_and_n_per_group_and_step():
    df = pd.DataFrame({
        "specimen_id": ["a", "a", "b", "b", "c"],
        "Cycle": [1, 2, 1, 2, 1],
        "StressLevel_MPa": [50.0, 100.0, 50.0, 100.0, 50.0],
        "Stiffness_common_MPa_per_mm": [100.0, 110.0, 120.0, 130.0, 200.0],
        "MaxDisp_mm": [0.1, 0.2, 0.1, 0.2, 0.3],
    })
    groups = [{"name": "G1", "ids": ["a", "b"]}, {"name": "G2", "ids": ["c"]}]
    data = compare_workbook(df, groups, {"a": {"material": "M1", "number": 1, "label": "M1 compression test_S1"}, "b": {"material": "M1", "number": 2, "label": "M1 compression test_S2"},
                                         "c": {"material": "M2", "number": 1, "label": "M2_S1"}})
    book = load_workbook(io.BytesIO(data))
    assert book.sheetnames == ["Summary", "Values per step", "Specimens"]

    vals = [r for r in book["Values per step"].iter_rows(values_only=True)]
    hdr = vals.index(next(r for r in vals if r[0] == "Stress step (MPa)"))
    assert vals[hdr - 1][0] == "Stiffness (common band) (MPa/mm)"
    assert vals[hdr][:7] == ("Stress step (MPa)", "G1 mean", "G1 SD", "G1 n", "G2 mean", "G2 SD", "G2 n")
    assert vals[hdr + 1][:7] == (50, 110, 10, 2, 200, 0, 1)
    assert vals[hdr + 2][:4] == (100, 120, 10, 2)
    assert vals[hdr + 2][4] is None  # G2 never reached 100 MPa

    # charts: one per property on the Summary and one next to each table
    assert len(book["Summary"]._charts) == 2 and len(book["Values per step"]._charts) == 2

    spec_rows = [r for r in book["Specimens"].iter_rows(min_row=5, values_only=True)]
    assert spec_rows[0][:3] == ("G1", "M1", "S1")
    assert "M1 compression test_S1" in spec_rows[0]


def test_compare_workbook_flags_high_scatter_and_says_so():
    df = pd.DataFrame({
        "specimen_id": ["a", "b", "c", "d"], "Cycle": [1, 1, 1, 1],
        "StressLevel_MPa": [50.0] * 4,
        "Stiffness_common_MPa_per_mm": [100.0, 160.0, 100.0, 102.0],
    })
    groups = [{"name": "Batch 1", "ids": ["a", "b"]}, {"name": "Batch 2", "ids": ["c", "d"]}]
    specs = {k: {"material": "M", "number": i + 1, "label": k} for i, k in enumerate("abcd")}
    book = load_workbook(io.BytesIO(compare_workbook(df, groups, specs)))
    rows = [r for r in book["Summary"].iter_rows(values_only=True)]
    start = rows.index(next(r for r in rows if r[0] == "Check before quoting"))
    notes = [r for r in rows[start + 3:] if r[0] and r[0] != "Charts"][:5]
    notes = [n for n in notes if n[0] in ("High scatter", "Weak stiffness fit", "Different thicknesses")]
    assert [(n[0], n[1]) for n in notes] == [("High scatter", "Batch 1")]
    assert "more than 15 %" in notes[0][2]


def test_comparison_file_name_says_what_was_compared():
    from datetime import datetime
    day = datetime(2026, 12, 3)
    assert comparison_file_name(["MPSS048GG_30013699", "MPSS048GG_30013800", "MPSS048GG_33485313"], today=day) \
        == "Comparison_MPSS048GG_30013699-30013800-33485313_2026-12-03.xlsx"
    assert comparison_file_name(["SMALC100CG", "SMALCTL050CG"], normalised=True, today=day) \
        == "Comparison_SMALC100CG_vs_SMALCTL050CG_normalised_2026-12-03.xlsx"
    assert comparison_file_name(list("ABCDE"), lang="de", today=day) == "Vergleich_5-Gruppen_A_2026-12-03.xlsx"
    assert comparison_file_name(['a/b: "c"'], today=day) == "Comparison_a-b-c_2026-12-03.xlsx"


def test_short_name_leaves_out_the_material_and_mehrstufen():
    label = "Druckversuch Mehrstufen_TALC050AN1_S1"
    assert short_name(label, "TALC050AN1") == "S1"
    assert short_name(label) == "TALC050AN1 · S1"
    # Only the whole material name is removed, never part of a longer one.
    assert short_name("Mat-10 compression test_S2", "Mat-1") == "Mat-10 · S2"
    # A second file of the same material keeps what tells it apart.
    assert short_name("Druckversuch Mehrstufen_TALC050AN1_2_S1", "TALC050AN1") == "2 · S1"


def test_mean_curve_is_the_average_of_the_branches_at_equal_stress():
    from compression_tool.compare_export import mean_curves
    # one triangular loop: load 0->100 MPa, hold (creep 0.01 mm), unload
    def loop(shift):
        up = [[shift + 0.001 * s, s] for s in range(0, 101, 5)]
        hold = [[shift + 0.1 + 0.01, 100.0]]
        down = [[shift + 0.11 - 0.0005 * (100 - s), s] for s in range(100, -1, -5)]
        return {"cycles": [{"cycle": 1, "points": up + hold + down}]}
    curves = {"a": loop(0.0), "b": loop(0.02)}
    groups = [{"name": "G", "ids": ["a", "b"]}]
    xs, ys = mean_curves(curves, groups, {("a", 1): 100.0, ("b", 1): 100.0}, {"a": 1000.0, "b": 1000.0})["G"]
    # on the loading branch at 50 MPa: (50 + 70) / 2 = 60 µm
    i = min(range(len(ys) // 2), key=lambda k: abs(ys[k] - 50))
    assert abs(xs[i] - (1000 * 0.001 * ys[i] + 10)) < 1e-6
    assert max(ys) == 100.0
