"""Random answers obey the question's rules and the weights file."""
import re

import pytest
from conftest import choice_q, make_form, text_q
from typer.testing import CliRunner

from formpilot import cli, store
from formpilot.gen.random_gen import RandomFiller, random_rows
from formpilot.validator import normalize, validate_row, validate_rows


def values(question, weights=None, n=80):
    form = make_form(question)
    key = form.fields[0].key
    rows = random_rows(form, n, RandomFiller(form, {key: weights} if weights is not None else None, seed=1))
    assert all(r.ok for r in validate_rows(form, rows)), "a random row breaks the form's rules"
    return [r[key] for r in rows]


def test_other_as_a_fixed_answer_or_in_a_list():
    q = choice_q(1, "Place", ["Paris", "Rome"], other=True)
    assert not {"Paris", "Rome"} & set(values(q, "Other"))
    got = values(q, ["Paris", "Other"])
    assert "Paris" in got and "Rome" not in got and set(got) != {"Paris"}


def test_all_zero_weights_are_an_error():
    with pytest.raises(ValueError, match="all weights are 0"):
        RandomFiller(make_form(choice_q(1, "Q", ["A", "B"])), {"q": {"A": 0}})


@pytest.mark.parametrize("op", [200, 201, 204])  # at least, at most, exactly
@pytest.mark.parametrize("count", [1, 2, 4])
def test_checkbox_count_includes_other(op, count):
    q = choice_q(1, "Pick", ["A", "B", "C"], kind=4, other=True, rule=[[7, op, [count]]])
    assert any("Other" not in v for v in values(q, {"A": 5, "_other": 1}))


def test_number_ranges_are_sensible():
    assert {int(v) for v in values(text_q(1, "Hours", [[1, 4, [10]]]))} <= set(range(1, 11))  # at most 10
    assert all(0.001 <= float(v) <= 0.004 for v in values(text_q(1, "X", [[1, 7, [0.001, 0.004]]])))


@pytest.mark.parametrize("pattern", [r"\d{5}", r"^[A-Z]{3}-\d{2,4}$", r"(foo|bar)_\w+", r"[^\d\s]{4}", r"[\u0900-\u0903]+"])
def test_pattern_rules(pattern):
    assert all(re.fullmatch(pattern, v) for v in values(text_q(1, "Code", [[4, 301, [pattern]]])))


GRID = [1, "Rank", None, 7, [[101 + r, [["1st"], ["2nd"], ["3rd"]], 1, [name]] for r, name in enumerate(["Tea", "Milk", "Soda"])],
        None, None, None, [[8, 205]]]


def test_grid_with_one_answer_per_column():
    form = make_form(GRID)
    for row in random_rows(form, 40, RandomFiller(form, {"rank__tea": "1st"}, seed=2)):
        assert row["rank__tea"] == "1st" and len(set(row.values())) == 3
    res = validate_row(form, {"rank__tea": "1st", "rank__milk": "1st", "rank__soda": "2nd"})
    assert not res.ok and "only once" in res.errors[0].message


def test_bad_settings_are_reported_at_once():
    form = make_form(text_q(1, "Name"))
    for weights, message in [({"_scales": "postive"}, "_scales"), ({"_skip_optional": "often"}, "_skip_optional"),
                             ({"name": {"_skip": 2}}, "_skip")]:
        with pytest.raises(ValueError, match=message):
            RandomFiller(form, weights)
    with pytest.raises(ValueError, match="unknown locale"):
        RandomFiller(form, locale="xx")


def test_numbers_and_leap_days():
    number = make_form(text_q(1, "N", [[1, 9, []]])).fields[0]
    assert normalize(number, "nan")[0] is None and normalize(number, "1_000")[0] is None and normalize(number, "-2.5")[0] == "-2.5"
    birthday = make_form([1, "Birthday", None, 9, [[101, None, 1, None, None, None, None, [0, 0]]]]).fields[0]
    assert normalize(birthday, "02-29")[0].endswith("-02-29")


def test_generate_says_what_it_could_not_fill(tmp_path):
    form = tmp_path / "form.json"
    store.save_form(make_form(text_q(1, "Name"), [2, "Your CV", None, 13, [[102, None, 1]]]), form)
    r = CliRunner().invoke(cli.app, ["generate", str(form), "-n", "3", "-o", str(tmp_path / "out.json")])
    assert r.exit_code == 0 and "3 of 3 response(s) are not complete" in r.output and "your_cv" in r.output


def test_checkbox_grid_leaves_a_column_for_every_row():
    rows = [[100 + i, [["A"], ["B"], ["C"]], 1, [name]] + [None] * 7 + [[1]] for i, name in enumerate(["x", "y", "z"])]
    form = make_form([1, "Grid", None, 7, rows, None, None, None, [[None, 205]]])
    got = random_rows(form, 50, RandomFiller(form, seed=1))
    assert all(r.ok for r in validate_rows(form, got)) and all(len(r) == 3 for r in got)


def test_text_that_must_not_contain_something():
    assert all(" " not in v for v in values(text_q(1, "Nickname for the board", [[2, 101, [" "]]])))
