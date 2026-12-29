"""A committed Tableau workbook must not reveal a folder of the computer it was built on."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_twb_paths.py"


@pytest.fixture(scope="module")
def checker():
    spec = importlib.util.spec_from_file_location("check_twb_paths", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "xml",
    [
        pytest.param(r"<a path='C:\Users\x\exports\tableau' />", id="drive_letter"),
        pytest.param("<a path='D:/work/exports' />", id="drive_letter_forward_slash"),
        pytest.param("<a path='/Users/x/exports' />", id="users_folder"),
        pytest.param("<connection directory='C:/work' filename='dim_club.csv' />", id="windows_directory"),
        pytest.param('<connection directory="/home/x/exports" />', id="posix_directory"),
        pytest.param(r"<connection directory='\\server\share' />", id="network_directory"),
        pytest.param("<a path='file:///C:/work/exports' />", id="file_url"),
    ],
)
def test_local_path_is_flagged(checker, xml):
    assert len(checker.find_local_paths(xml)) == 1


@pytest.mark.parametrize(
    "xml",
    [
        pytest.param("<connection filename='mart_club_month_kpis.csv' />", id="relative_filename"),
        pytest.param("<connection directory='' filename='dim_club.csv' />", id="empty_directory"),
        pytest.param("<connection directory='exports/tableau' />", id="relative_directory"),
        pytest.param("<run>https://github.com/RCaleiras/p3-fitflow/blob/main/README.md</run>", id="web_address"),
        pytest.param("<calculation formula='[slot_hour] / 24' />", id="formula"),
    ],
)
def test_text_without_a_local_path_passes(checker, xml):
    assert checker.find_local_paths(xml) == []


def test_every_line_with_a_local_path_is_reported(checker):
    xml = "<a path='C:/one' />\n<b />\n<a path='C:/two' />"

    problems = checker.find_local_paths(xml)

    assert len(problems) == 2
    assert "C:/one" in problems[0] and "C:/two" in problems[1]


def test_main_returns_1_and_names_the_line(checker, tmp_path, capsys):
    workbook = tmp_path / "w.twb"
    workbook.write_text("<workbook>\n<connection directory='C:/work' />\n</workbook>", encoding="utf-8")

    assert checker.main([str(workbook)]) == 1
    assert "line 2" in capsys.readouterr().err


def test_main_returns_0_for_a_clean_workbook(checker, tmp_path):
    workbook = tmp_path / "w.twb"
    workbook.write_text("<workbook><connection filename='dim_club.csv' /></workbook>", encoding="utf-8")

    assert checker.main([str(workbook)]) == 0


def test_main_returns_1_when_the_file_is_missing(checker, tmp_path, capsys):
    assert checker.main([str(tmp_path / "missing.twb")]) == 1
    assert "missing.twb" in capsys.readouterr().err


def test_tracked_workbooks_are_clean_and_not_packaged(checker):
    tracked = subprocess.run(
        ["git", "ls-files", "tableau"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()

    assert [name for name in tracked if name.endswith((".twbx", ".csv", ".hyper"))] == []
    for name in tracked:
        if name.endswith(".twb"):
            assert checker.find_local_paths((REPO_ROOT / name).read_text(encoding="utf-8")) == []
