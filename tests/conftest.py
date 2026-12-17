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
