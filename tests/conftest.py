import json
from pathlib import Path

import pytest

from formpilot.parser import parse_form

FIXTURES = Path(__file__).parent / "fixtures"


def synthetic_raw():
    """A hand-built form covering branching, Other, validation, email, date/time, upload."""
    items = [
        [1, "Full name", None, 0, [[101, None, 1, None, [[6, 202, [20]]]]]],
        [2, "Age", "in years", 0, [[102, None, 1, None, [[1, 7, [18, 60], "Enter 18-60"]]]]],
        [3, "Do you code?", None, 2, [[103, [["Yes", None, 300], ["No", None, -3], ["", None, None, None, 1]], 1]]],
        [4, "Welcome text", None, 6, None],
        [200, "Section A", "about fruit", 8, None, None],
        [5, "Favourite fruit", None, 3, [[105, [["Apple"], ["Banana"]], 0]]],
        [300, "Section B", None, 8, None, -3],
        [6, "Languages", None, 4, [[106, [["Python"], ["Go"], ["Rust"], ["", None, None, None, 1]], 1, None, [[7, 200, [1]]]]]],
        [7, "When", None, 9, [[107, None, 0, None, None, None, None, [1, 1]]]],
        [8, "How long", None, 10, [[108, None, 0, None, None, None, [1]]]],
        [9, "Resume", None, 13, [[109, None, 0]]],
        [10, "Rate", None, 18, [[110, [["1"], ["2"], ["3"], ["4"], ["5"]], 0]]],
        [11, "Website", None, 0, [[111, None, 0, None, [[2, 102, []]]]]],
    ]
    meta = ["A synthetic form", items, None, None, None, None, None, None, "Synthetic", 73,
            [None, None, None, 2, None, None, 3]]
    raw = [None, meta, "/forms", "synthetic-file"] + [None] * 10 + ["e/TESTFORM"]
    return raw


@pytest.fixture
def synth():
    return parse_form(synthetic_raw(), fbzx="123")


@pytest.fixture
def demo_all():
    return parse_form(json.loads((FIXTURES / "demo_all_types.json").read_text(encoding="utf-8")), fbzx="1")


@pytest.fixture
def demo_multi():
    return parse_form(json.loads((FIXTURES / "demo_multipage.json").read_text(encoding="utf-8")), fbzx="2")


def people_raw():
    """A survey whose answers should agree with each other (role, age, income, ...)."""
    items = [
        [1, "Role", None, 2, [[201, [["Student"], ["Employed"], ["Retired"]], 1]]],
        [2, "Age", None, 0, [[202, None, 1, None, [[1, 7, [16, 90], "16-90"]]]]],
        [3, "Monthly income", None, 3, [[203, [["No income"], ["Under 25k"], ["25k-75k"], ["Over 75k"]], 1]]],
        [4, "Company", None, 0, [[204, None, 0]]],
        [5, "Do you own a car?", None, 2, [[205, [["Yes"], ["No"]], 0]]],
        [6, "Start date", None, 9, [[206, None, 0, None, None, None, None, [0, 1]]]],
        [7, "Interests", None, 4, [[207, [["Sports"], ["Music"], ["Travel"], ["", None, None, None, 1]], 0]]],
        [8, "Satisfaction", None, 18, [[208, [["1"], ["2"], ["3"], ["4"], ["5"]], 1]]],
    ]
    meta = ["People survey", items, None, None, None, None, None, None, "People", 73, [None, None, None, 1]]
    return [None, meta, "/forms", "people-file"] + [None] * 10 + ["e/PEOPLE"]


@pytest.fixture
def people():
    return parse_form(people_raw(), fbzx="3")


# small hand-made forms ------------------------------------------------------
def make_form(*items):
    return parse_form([None, ["d", list(items)] + [None] * 6 + ["T", 73, [None] * 3 + [1]], "/f", "x"] + [None] * 10 + ["e/T"])


def text_q(i, title, rule=None, required=1):
    return [i, title, None, 0, [[100 + i, None, required, None, rule]]]


def choice_q(i, title, options, kind=2, required=1, other=False, rule=None):
    opts = [[o] for o in options] + ([["", None, None, None, 1]] if other else [])
    return [i, title, None, kind, [[100 + i, opts, required, None, rule]]]
