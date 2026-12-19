import pytest
import yaml

from formpilot.gen.random_gen import RandomFiller, random_rows
from formpilot.validator import validate_rows

STUDENT_INCOME = {"_rules": [{"when": {"role": "Student"},
                              "then": {"monthly_income": {"No income": 5, "Under 25k": 1}}}]}


def rows(form, weights, n=300, seed=7):
    return random_rows(form, n, RandomFiller(form, weights, seed=seed))


def test_rule_restricts_later_answer(people):
    out = rows(people, STUDENT_INCOME)
    students = [r for r in out if r["role"] == "Student"]
    others = [r for r in out if r["role"] != "Student"]
    assert len(students) > 50 and len(others) > 50
    assert {r["monthly_income"] for r in students} == {"No income", "Under 25k"}
    assert "Over 75k" in {r["monthly_income"] for r in others}   # unchanged for everyone else
    no_income = sum(r["monthly_income"] == "No income" for r in students)
    assert no_income > 2 * (len(students) - no_income)            # the 5:1 weights hold


def test_titles_lists_not_and_skip(people):
    weights = {"_rules": [
        {"when": {"Role": ["Employed", "Retired"]}, "then": {"Monthly income": ["25k-75k", "Over 75k"]}},
        {"when": {"role": {"not": "Employed"}}, "then": {"company": "skip"}},
    ]}
    for r in rows(people, weights):
        if r["role"] != "Student":
            assert r["monthly_income"] in ("25k-75k", "Over 75k")
        if r["role"] != "Employed":
            assert "company" not in r


def test_number_range_condition_and_yaml_booleans(people):
    weights = yaml.safe_load("""
_skip_optional: 0
_rules:
  - when: {age: {min: 50}}
    then: {do_you_own_a_car: Yes}       # YAML reads Yes as true
  - when: {do_you_own_a_car: No}
    then: {interests: [Music]}
""")
    out = rows(people, weights)
    assert any(int(r["age"]) >= 50 for r in out)
    for r in out:
        if int(r["age"]) >= 50:
            assert r["do_you_own_a_car"] == "Yes"
        if r["do_you_own_a_car"] == "No":
            assert r["interests"] == ["Music"]


def test_checkbox_includes_date_range_and_last_rule_wins(people):
    weights = {"_skip_optional": 0, "_rules": [
        {"when": {"interests": "Sports"}, "then": {"satisfaction": [4, 5]}},
        {"when": {"start_date": {"max": "2000-01-01"}}, "then": {"satisfaction": "1"}},   # never true
        {"when": {"start_date": {"min": "2000-01-01"}, "interests": "Travel"}, "then": {"satisfaction": "3"}},
    ]}
    out = rows(people, weights)
    for r in out:
        if "Travel" in r["interests"]:
            assert r["satisfaction"] == "3"
        elif "Sports" in r["interests"]:
            assert r["satisfaction"] in ("4", "5")
    assert any("Sports" in r["interests"] and "Travel" not in r["interests"] for r in out)


def test_other_answer_condition(people):
    weights = {"_skip_optional": 0, "interests": {"Sports": 1, "_other": 3},
               "_rules": [{"when": {"interests": "Other"}, "then": {"satisfaction": "5"}}]}
    out = rows(people, weights)
    typed = [r for r in out if any(x not in ("Sports", "Music", "Travel") for x in r["interests"])]
    assert typed and all(r["satisfaction"] == "5" for r in typed)


def test_rules_fill_blanks_in_your_own_data(people):
    filler = RandomFiller(people, STUDENT_INCOME, seed=1)
    results = validate_rows(people, [{"role": "Student"}] * 40, filler=filler)
    assert all(r.ok for r in results)
    assert {r.answers["monthly_income"] for r in results} <= {"No income", "Under 25k"}


def test_unanswered_condition_never_matches(people):
    weights = {"_rules": [{"when": {"company": {"not": "Acme"}}, "then": {"satisfaction": "1"}}],
               "company": {"_skip": 1}}
    assert all(r["satisfaction"] for r in rows(people, weights, n=50))
    assert "1" not in {r["satisfaction"] for r in rows(people, {**weights, "satisfaction": [2, 3]}, n=50)}


def test_fixed_values_and_option_lists(people):
    out = rows(people, {"role": "Retired", "monthly_income": ["No income", "Under 25k"],
                        "company": "Acme", "do_you_own_a_car": {True: 1}}, n=60)
    assert {r["role"] for r in out} == {"Retired"}
    assert {r["monthly_income"] for r in out} == {"No income", "Under 25k"}
    assert {r["company"] for r in out if "company" in r} == {"Acme"}
    assert {r["do_you_own_a_car"] for r in out if "do_you_own_a_car" in r} == {"Yes"}


@pytest.mark.parametrize("weights, message", [
    ({"_rules": [{"when": {"monthly_income": "No income"}, "then": {"role": "Student"}}]}, "asked before"),
    ({"_rules": [{"when": {"role": "Student"}, "then": {"role": "Retired"}}]}, "both"),
    ({"_rules": [{"when": {"role": "Pupil"}, "then": {"age": "20"}}]}, "not an option"),
    ({"_rules": [{"when": {"role": "Student"}, "then": {"monthly_income": {"Millions": 1}}}]}, "not in options"),
    ({"_rules": [{"when": {"nope": "Student"}, "then": {"age": "20"}}]}, "no question matches"),
    ({"_rules": [{"when": {"role": "Student"}, "then": {"age": "skip"}}]}, "required"),
    ({"_rules": [{"when": {"monthly_income": {"min": 10}}, "then": {"company": "x"}}]}, "needs numbers"),
    ({"_rules": [{"if": {"role": "Student"}, "then": {"age": "20"}}]}, "when"),
    ({"_rules": {"when": {"role": "Student"}}}, "list"),
])
def test_mistakes_are_reported_up_front(people, weights, message):
    with pytest.raises(ValueError, match=message):
        RandomFiller(people, weights)


def test_number_range_for_students(people):
    weights = {"_rules": [{"when": {"role": "Student"}, "then": {"age": {"min": 17, "max": 24}}}]}
    out = rows(people, weights)
    student_ages = {int(r["age"]) for r in out if r["role"] == "Student"}
    other_ages = {int(r["age"]) for r in out if r["role"] != "Student"}
    assert student_ages <= set(range(17, 25)) and len(student_ages) > 4
    assert max(other_ages) > 40 and min(other_ages) >= 16      # others keep the form's 16-90 rule


def test_one_sided_ranges_scale_points_and_dates(people):
    weights = yaml.safe_load("""
_skip_optional: 0
age: {min: 70}                     # max comes from the form's 16-90 rule
satisfaction: {min: 4}
start_date: {min: 2025-01-01, max: 2025-03-31}
""")
    out = rows(people, weights, n=150)
    assert {int(r["age"]) for r in out} <= set(range(70, 91))
    assert {r["satisfaction"] for r in out} == {"4", "5"}
    dates = {r["start_date"] for r in out}
    assert min(dates) >= "2025-01-01" and max(dates) <= "2025-03-31" and len(dates) > 20


def test_decimal_range(people):
    out = rows(people, {"company": {"min": 1.5, "max": 2.5}, "_skip_optional": 0}, n=30)
    assert all(1.5 <= float(r["company"]) <= 2.5 and "." in r["company"] for r in out)


@pytest.mark.parametrize("weights, message", [
    ({"monthly_income": {"min": 1}}, "list them instead"),
    ({"satisfaction": {"min": 6}}, "no option"),
    ({"age": {"min": "abc"}}, "must be numbers"),
    ({"age": {"min": 30, "max": 20}}, "bigger than max"),
    ({"start_date": {"min": "2025-13-01"}}, "must be dates"),
    ({"age": {"min": None}}, "give min, max"),
])
def test_range_mistakes(people, weights, message):
    with pytest.raises(ValueError, match=message):
        RandomFiller(people, weights)


def test_weighted_text_answers_and_fixed_date(people):
    out = rows(people, yaml.safe_load("""
_skip_optional: 0
company: {Acme: 9, Globex: 1}
start_date: 2026-01-05
"""), n=200)
    acme = sum(r["company"] == "Acme" for r in out)
    assert {r["company"] for r in out} == {"Acme", "Globex"} and acme > 150
    assert {r["start_date"] for r in out} == {"2026-01-05"}
