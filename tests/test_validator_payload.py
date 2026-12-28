import datetime as dt

import pytest
from conftest import choice_q, make_form, text_q

from formpilot.data_io import load_rows, parse_text, save_rows
from formpilot.payload import build_body, prefill_link
from formpilot.templating import RANDOM, Context, render
from formpilot.validator import Resolver, validate_row

BASE = {"email": "a@b.co", "full_name": "Ann", "age": "30"}


def levels(res):
    return {(i.level, i.key) for i in res.issues}


def test_resolver_accepts_key_title_and_entry(synth):
    r = Resolver(synth)
    assert r.resolve("full_name") == "full_name"
    assert r.resolve("Full Name") == "full_name"
    assert r.resolve("entry.102") == "age"
    assert r.resolve("102") == "age"
    assert r.resolve("Email address") == "email"
    assert r.resolve("nonsense column") is None


def test_branch_yes_skips_section_a(synth):
    res = validate_row(synth, {**BASE, "do_you_code": "yes", "favourite_fruit": "Apple",
                               "languages": ["python", "Go"]})
    assert res.ok, res.issues
    assert res.page_history == [0, 2]
    assert res.answers["do_you_code"] == "Yes"
    assert res.answers["languages"] == ["Python", "Go"]
    assert ("warning", "favourite_fruit") in levels(res)  # page never reached
    assert "favourite_fruit" not in res.answers


def test_branch_no_submits_right_away(synth):
    res = validate_row(synth, {**BASE, "do_you_code": "No"})
    assert res.ok and res.page_history == [0]


def test_other_answer_follows_default_flow(synth):
    res = validate_row(synth, {**BASE, "do_you_code": "Sometimes"})
    assert res.ok
    assert res.page_history == [0, 1]  # Section A, then its header-level "submit"
    body = build_body(synth, res)
    assert body["entry.103"] == "__other_option__"
    assert body["entry.103.other_option_response"] == "Sometimes"


def test_errors(synth):
    res = validate_row(synth, {"email": "nope", "full_name": "x" * 25, "age": "12", "do_you_code": "Yes",
                               "languages": []})
    keys = {i.key for i in res.errors}
    assert {"email", "full_name", "age", "languages"} <= keys
    assert not res.ok


def test_date_time_and_payload(synth):
    res = validate_row(synth, {**BASE, "do_you_code": "Yes", "languages": "Rust; Elixir",
                               "when": "17/12/2026 9:30 pm", "how_long": "1:05", "rate": 4,
                               "website": "example.com"})
    assert res.ok, res.issues
    assert res.answers["when"] == "2026-12-17 21:30"
    assert res.answers["how_long"] == "1:05:00"
    body = build_body(synth, res)
    assert body["entry.107_year"] == "2026" and body["entry.107_hour"] == "21"
    assert body["entry.108_second"] == "00"
    assert body["entry.106"] == ["Rust", "__other_option__"]
    assert body["entry.106.other_option_response"] == "Elixir"
    assert body["entry.110"] == "4"
    assert body["emailAddress"] == "a@b.co"
    assert body["pageHistory"] == "0,2" and body["fbzx"] == "123"
    link = prefill_link(synth, res)
    assert "entry.107=2026-12-17+21%3A30" in link and link.startswith(synth.view_url)


def test_fuzzy_option_fix(demo_all):
    res = validate_row(demo_all, {"email": "x@y.z", "name_your_fully_name": "A", "where": "new york",
                                  "date": "2026-01-02", "hour": "3H", "place": "cafe", "your_choice": "okay"})
    assert res.ok, res.issues
    assert res.answers["where"] == "New York" and res.answers["hour"] == "3h"


def test_templating():
    ctx = Context(index=4, profile={"email": "me@x.io"}, now=dt.datetime(2026, 12, 17, 8, 5))
    assert render("{{today}}", ctx) == "2026-12-17"
    assert render("{{now}} #{{n}}", ctx) == "08:05 #5"
    assert render("{{profile:email}}", ctx) == "me@x.io"
    assert render(" {{random}} ", ctx) == RANDOM
    assert render("{{choice:A|B}}", ctx) in ("A", "B")
    assert 1 <= int(render("{{rand:1-3}}", ctx)) <= 3


def test_data_io_roundtrip(tmp_path, synth):
    rows = [{"full_name": "A", "languages": ["Go", "Rust"]}]
    for ext in ("json", "jsonl", "yaml", "csv"):
        p = tmp_path / f"d.{ext}"
        save_rows(str(p), rows, synth)
        back = load_rows(str(p))
        assert back[0]["full_name"] == "A"
    assert parse_text("a,b\n1,\n", "csv") == [{"a": "1", "b": None}]


def test_no_padding_formats_are_portable():
    ctx = Context(now=dt.datetime(2026, 3, 7, 9, 5))
    assert render("{{now:%-H}}h", ctx) == "9h"
    assert render("{{now:%#H:%M}}", ctx) == "9:05"
    assert render("{{today:%-d/%-m/%Y}}", ctx) == "7/3/2026"
    assert render("{{now:%-M}} 100%", ctx) == "5 100%"


def test_excel_csv_cp1252_and_semicolons(tmp_path):
    p = tmp_path / "excel.csv"
    p.write_bytes("Name;City\r\nJosé;São Paulo\r\n".encode("cp1252"))
    assert load_rows(str(p)) == [{"Name": "José", "City": "São Paulo"}]


def test_csv_cells_keep_line_breaks_and_commas(tmp_path):
    rows = [{"story": "line one\nline two", "where": "Pune, India", "langs": ["Go", "Rust"]},
            {"story": "plain", "where": "x", "langs": None}]
    for name in ("out.csv", "out.tsv"):
        save_rows(str(tmp_path / name), rows)
        back = load_rows(str(tmp_path / name))
        assert back[0] == {"story": "line one\nline two", "where": "Pune, India", "langs": "Go; Rust"}
        assert back[1] == {"story": "plain", "where": "x", "langs": None}
    # Excel writes CRLF line ends and keeps a bare LF inside a quoted cell (Alt+Enter)
    p = tmp_path / "excel.csv"
    p.write_bytes(b'Name;Notes\r\nAnn;"first\nsecond"\r\nBo;ok\r\n')
    assert load_rows(str(p)) == [{"Name": "Ann", "Notes": "first\nsecond"}, {"Name": "Bo", "Notes": "ok"}]


@pytest.mark.parametrize("empty", [[""], [None], [" ", None], " ; ", "|"])
def test_a_list_of_blanks_is_no_answer(empty):
    for required in (1, 0):
        form = make_form(choice_q(1, "Pick", ["A", "B"], kind=4, required=required, other=True))
        res = validate_row(form, {"pick": empty})
        assert res.answers == {} and [i.message for i in res.errors] == ["required, but no answer"] * required
    single = make_form(choice_q(1, "Pick", ["A", "B"], other=True))
    assert isinstance(empty, str) or not validate_row(single, {"pick": empty}).ok  # not an empty "Other"


def test_blanks_and_repeats_in_a_list_are_left_out():
    form = make_form(choice_q(1, "Pick", ["A", "B"], kind=4, other=True))
    assert validate_row(form, {"pick": ["A", None, "", "mine", "A", "mine"]}).answers == {"pick": ["A", "mine"]}


def test_json_booleans_answer_yes_no_questions():
    form = make_form(choice_q(1, "Coming?", ["Yes", "No"]), choice_q(2, "Sure?", ["TRUE", "FALSE"], other=True))
    assert validate_row(form, {"coming": True, "sure": False}).answers == {"coming": "Yes", "sure": "FALSE"}


def test_values_that_make_no_sense_are_errors():
    form = make_form(text_q(1, "Name"), [2, "At", None, 10, [[102, None, 1, None, None, None, [0]]]],
                     [3, "CV", None, 13, [[103, None, 1]]])
    res = validate_row(form, {"name": {"first": "A"}, "at": "25:00 pm", "cv": "~no-such-user-here/cv.pdf"}, browser=True)
    assert res.answers == {} and [i.key for i in res.errors] == ["name", "at", "cv"]
    assert "file not found" in res.errors[2].message and "no-such-user-here" in res.errors[2].message
