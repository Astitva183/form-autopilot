"""Answers must arrive exactly as typed, whatever the file format."""
import pytest
from conftest import choice_q, make_form, text_q

from formpilot import envfile
from formpilot.data_io import DataError, load_rows, parse_text, save_rows
from formpilot.profile import load_profile
from formpilot.templating import Context, TemplateError, render
from formpilot.validator import validate_rows


def test_yaml_values_stay_as_typed():
    text = "- phone: +919876543210\n  pin: 010203\n  time: 14:05\n  lasted: 1:30:00\n  coming: Yes\n  ver: 3.10\n  day: 2026-12-17\n  empty:\n"
    assert parse_text(text, "yaml") == [{"phone": "+919876543210", "pin": "010203", "time": "14:05", "lasted": "1:30:00",
                                         "coming": "Yes", "ver": "3.10", "day": "2026-12-17", "empty": None}]


def test_yaml_yes_matches_the_option():
    form = make_form(choice_q(1, "Coming?", ["Yes", "No"]), [2, "At", None, 10, [[102, None, 1, None, None, None, [0]]]])
    res = validate_rows(form, parse_text("- coming: Yes\n  at: 14:05\n", "yaml"))[0]
    assert res.ok and res.answers == {"coming": "Yes", "at": "14:05"}


def test_profile_keeps_a_phone_number(tmp_path, monkeypatch):
    p = tmp_path / "profile.yaml"
    p.write_text("phone: +919876543210\nroll_no: 0123\n", encoding="utf-8")
    monkeypatch.setenv("FORMPILOT_PROFILE", str(p))
    assert load_profile() == {"phone": "+919876543210", "roll_no": "0123"}


def test_csv_from_excel():
    assert parse_text("a,b\n1,2\n,\n , \n", "csv") == [{"a": "1", "b": "2"}]
    assert parse_text('"Name, full";City\nAnn;Pune\n', "csv") == [{"Name, full": "Ann", "City": "Pune"}]
    assert parse_text("a,b\n1\n", "csv") == [{"a": "1", "b": None}]
    with pytest.raises(DataError, match="line 2: more cells than columns"):
        parse_text("City,Name\nPune, India,Ann\n", "csv")
    with pytest.raises(DataError, match="two columns are called 'Comment'"):
        parse_text("Comment,Comment\nx,y\n", "csv")


def test_json_with_text_around_it():
    text = 'Sure!\n```json\n{"responses": [{"a": 1}, {"a": 2}]}\n```\nAnything else?'
    assert parse_text(text, "json") == [{"a": 1}, {"a": 2}]
    assert parse_text('{"data": [{"a": 1}, {"a": 2}]}', "json") == [{"a": 1}, {"a": 2}]


def test_file_written_by_windows_powershell(tmp_path):
    p = tmp_path / "rows.json"
    p.write_text('[{"a": "é"}]', encoding="utf-16")
    assert load_rows(str(p)) == [{"a": "é"}]


def test_env_quotes_and_comments():
    text = 'A="sk-1" # mine\nB= # later\nC=\'x # y\'\nD=a#b\nE=v # note\nF="say \\"hi\\""'
    assert envfile.parse(text) == {"A": "sk-1", "B": "", "C": "x # y", "D": "a#b", "E": "v", "F": 'say "hi"'}


@pytest.mark.parametrize("value", ["{{today+1}}", "{{faker.name}}", "{{rand:10-1}}", "{{faker:seed}}", "{{faker:nope}}",
                                   "{{faker:_x}}", ["A", "{{random}}"]])
def test_a_mistyped_placeholder_is_an_error_not_an_answer(value):
    with pytest.raises(TemplateError):
        render(value, Context())


def test_placeholder_forms_that_work():
    assert render("{{ random }}", Context()) == render(["{{Random}}"], Context()) == "{{random}}"
    assert -5 <= int(render("{{rand:-5-5}}", Context())) <= 5


@pytest.mark.parametrize("fmt", ["json", "jsonl", "yaml", "csv", "tsv"])
def test_every_format_reads_back_what_it_wrote(tmp_path, fmt):
    rows = [{"a": "one\u2028two", "b": "x, y; z"}, {"a": '"quoted"\nnext line', "b": "=1+1\t#5"}]
    path = str(tmp_path / f"rows.{fmt}")
    save_rows(path, rows)
    assert load_rows(path) == rows


def test_jsonl_from_windows():
    assert parse_text('{"a": 1}\r\n\r\n{"a": 2}\r\n', "jsonl") == [{"a": 1}, {"a": 2}]


def test_csv_that_names_its_separator():
    assert parse_text("sep=;\r\nname;note\r\nAsha;a, b\r\n", "csv") == [{"name": "Asha", "note": "a, b"}]
    with pytest.raises(DataError, match="line 3: more cells"):
        parse_text("sep=|\nname\nAsha|x\n", "csv")
