"""Material-wide specimen numbers (S1, S2, ...) and the names built from them."""

from __future__ import annotations

import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from compression_tool import Workspace, ingest
from compression_tool import knowledge_base as kb
from compression_tool import persistence, specimen_numbers
from compression_tool.material_admin import delete_run, rename_material
from compression_tool.naming import specimen_name
from compression_tool.persistence import read_json

from conftest import write_series_workbook


def _numbers(result):
    return [s.payload["specimen"]["number"] for s in result.specimens]


def _second_file(tmp_path, signal, name="Vergleichstest 2_T050CG1.xlsx"):
    stress, disp = signal
    return write_series_workbook(
        tmp_path / name, {"1": (stress, disp * 1.02), "2": (stress, disp * 0.99)})


def test_first_file_keeps_its_numbers_and_the_next_file_continues(
        workspace, series_file, signal, tmp_path):
    ws = Workspace.at(workspace).ensure()
    first = ingest([series_file], ws, material="SM100CG")
    assert _numbers(first) == [1, 2]
    second = ingest([_second_file(tmp_path, signal)], ws, material="SM100CG")
    assert _numbers(second) == [3, 4]
    # The name comes from the material and the number, never the file name.
    spec = second.specimens[0].payload["specimen"]
    assert specimen_name(spec) == "S3"
    assert specimen_name(spec, with_material=True) == "SM100CG · S3"
    assert spec["number_in_file"] == 1


def test_reanalysing_a_file_gives_the_same_numbers(workspace, series_file, signal, tmp_path):
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="M")
    other = _second_file(tmp_path, signal)
    second = ingest([other], ws, material="M")
    again = ingest([other], ws, material="M", allow_same_content=True)
    assert _numbers(again) == _numbers(second) == [3, 4]


def test_deleting_a_run_leaves_a_gap_and_numbers_are_never_reused(
        workspace, series_file, signal, tmp_path):
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="M")
    other = _second_file(tmp_path, signal)
    second = ingest([other], ws, material="M")
    delete_run(ws, second.run_dir)
    copy = tmp_path / "copy" / "renamed copy.xlsx"
    copy.parent.mkdir()
    shutil.copy(other, copy)
    third = ingest([copy], ws, material="M")
    # Same content as the deleted file: it gets its own numbers back.
    assert _numbers(third) == [3, 4]
    stress, disp = signal
    new = write_series_workbook(tmp_path / "new.xlsx", {"1": (stress, disp * 1.07)})
    assert _numbers(ingest([new], ws, material="M")) == [5]


def test_assign_rules_without_files(tmp_path):
    ws = Workspace.at(tmp_path / "lib").ensure()
    assert specimen_numbers.assign(ws, "M", "a" * 64, [1, 3]) == [1, 3]
    assert specimen_numbers.assign(ws, "M", "b" * 64, [1, 2]) == [4, 5]
    assert specimen_numbers.assign(ws, "M", "a" * 64, [3]) == [3]
    assert specimen_numbers.assign(ws, "Other", "b" * 64, [2]) == [2]


def test_two_people_saving_at_once_never_get_the_same_number(tmp_path):
    ws = Workspace.at(tmp_path / "lib").ensure()
    specimen_numbers.assign(ws, "M", "0" * 64, [1])
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(
            lambda i: specimen_numbers.assign(ws, "M", f"{i:064x}", [1])[0],
            range(1, 9)))
    assert sorted(got) == list(range(2, 10))


def test_renaming_into_an_existing_material_renumbers_the_moved_specimens(
        workspace, series_file, signal, tmp_path):
    ws = Workspace.at(workspace).ensure()
    ingest([series_file], ws, material="A")
    ingest([_second_file(tmp_path, signal)], ws, material="B")
    rename_material(ws, "B", "A")
    records = [read_json(p) for p in persistence.iter_specimen_jsons(ws)]
    numbers = sorted(r["specimen"]["number"] for r in records if "specimen" in r)
    assert numbers == [1, 2, 3, 4]


def test_runs_saved_before_numbering_are_flagged(workspace, series_file):
    ws = Workspace.at(workspace).ensure()
    result = ingest([series_file], ws, material="M")
    assert persistence.outdated_runs(ws) == []
    manifest = result.run_dir / "run.json"
    data = read_json(manifest)
    for s in data["specimens"]:
        s.pop("number")
    persistence.write_json(data, manifest)
    assert persistence.outdated_runs(ws) == [result.run_dir.name]


def test_an_old_index_gets_the_new_columns_without_a_rebuild(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE specimens ("specimen_id" TEXT PRIMARY KEY, "label" TEXT)')
    conn.commit()
    conn.close()
    conn = kb.connect(db)
    cols = {r[1] for r in conn.execute('PRAGMA table_info("specimens")')}
    assert {"number", "number_in_file"} <= cols


def test_old_records_without_a_number_still_get_a_readable_name():
    spec = {"material": "TALC050AN1", "label": "Druckversuch Mehrstufen_TALC050AN1_S2"}
    assert specimen_name(spec) == "S2"
    assert specimen_name(spec, with_material=True) == "TALC050AN1 · S2"


def test_names_never_come_from_the_file_name_before_saving():
    """In the Ingest preview there is no stored number yet: the name is the
    specimen's own number in the export, never a piece of the file name."""
    spec = {"material": "MPSS048GG_30013699", "number": None, "number_in_file": 2,
            "label": "MPSS048GG_20261201_30013699_Mehrstufiger Druckversuch1_S2"}
    assert specimen_name(spec) == "S2"
    assert specimen_name(spec, with_material=True) == "MPSS048GG_30013699 · S2"
