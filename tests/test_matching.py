"""Matching text to options, columns and profile entries: a wrong guess sends a wrong answer."""
import pytest
from conftest import choice_q, make_form, text_q

from formpilot.profile import map_profile
from formpilot.validator import Resolver, match_option, normalize, validate_row


def pick(text, *options):
    return match_option(make_form(choice_q(1, "Q", options)).fields[0], text)[0]


@pytest.mark.parametrize("text, options, expected", [
    ("Instgram", ["Instagram", "Friend"], "Instagram"),
    ("pyhton", ["Python", "Go"], "Python"),
    ("WhatsApp", ["Whats App", "SMS"], "Whats App"),
    ("18 – 24", ["18-24", "25-34"], "18-24"),
    ("full time", ["Full-time", "Part-time"], "Full-time"),
    ("few times a week", ["A few times a week", "Daily"], "A few times a week"),
    ("O -ve", ["O+ve", "O-ve"], "O-ve"),
    ("ha noi", ["Hà Nội", "Huế"], "Hà Nội"),
])
def test_spelling_slips_are_fixed(text, options, expected):
    assert pick(text, *options) == expected


@pytest.mark.parametrize("text, options", [
    ("Tuesday", ["Monday", "Thursday"]),
    ("Satisfied", ["Very bad", "Unsatisfied"]),
    ("10-30", ["10-20", "20-40"]),
    ("Under 35k", ["Under 25k", "Over 25k"]),
    ("Option 3", ["Option 1", "Option 2"]),
    ("Austria", ["Australia", "India"]),
    ("O-", ["O+", "A+"]),
    ("C#", ["C", "C++"]),
    ("Disagree", ["Agree"]),
    ("Ireland", ["Iceland", "Norway"]),
    ("Iran", ["Iraq"]),
    ("Hypertension", ["Hypotension"]),
])
def test_a_different_answer_is_never_guessed(text, options):
    assert pick(text, *options) is None


def test_columns_do_not_jump_to_a_similar_question():
    form = make_form(text_q(1, "Question 1"), text_q(2, "Question 2"))
    assert Resolver(form).resolve("Question 3") is None
    assert Resolver(form).resolve("qestion 2") == "question_2"


def test_titles_in_other_scripts():
    form = make_form(text_q(1, "नाम"), text_q(2, "名前"), text_q(3, "Age"))
    find = Resolver(form).resolve
    assert (find("नाम"), find("名前"), find("备注")) == ("q101", "q102", None)


def test_two_columns_for_one_question():
    form = make_form(text_q(1, "Full name"))
    res = validate_row(form, {"Full name": "Ann", "full-name": "Bob"})
    assert res.answers == {"full_name": "Ann"}
    assert any("already answers" in i.message for i in res.issues)


def test_checkbox_cells():
    from formpilot.validator import split_choices

    f = make_form(choice_q(1, "Order", ["Coffee", "Tea", "Yes, please", "A; B"], kind=4, other=True)).fields[0]
    assert normalize(f, "Coffee, Tea") == (["Coffee", "Tea"], [])
    assert split_choices(f, "Yes, please, Tea") == ["Yes, please", "Tea"]
    assert split_choices(f, "A; B; Coffee") == ["A; B", "Coffee"]
    assert split_choices(f, "Coffee; Milk, no sugar") == ["Coffee", "Milk, no sugar"]


def test_checkbox_cells_keep_emoji_and_symbol_options():
    form = make_form(choice_q(1, "React", ["👍", "👎", "%", "Yes", "Yes, please", "C", "C++"], kind=4, other=True))
    for cell, want in [("👍; Yes", ["👍", "Yes"]), ("Yes, 👎", ["Yes", "👎"]), ("%; Yes", ["%", "Yes"]), ("👍; 👎", ["👍", "👎"]),
                       ("yes, please; 👍", ["Yes, please", "👍"]), ("C, C++", ["C", "C++"]), ("👍; my own", ["👍", "my own"])]:
        assert validate_row(form, {"react": cell}).answers == {"react": want}, cell


def test_profile_skips_checkboxes_without_that_option():
    form = make_form(choice_q(1, "City", ["Delhi", "Pune"], kind=4))
    assert map_profile(form, {"city": "Goa"}) == {} and map_profile(form, {"city": "Pune"}) == {"city": "Pune"}


def test_profile_only_answers_questions_about_you():
    titles = ["College name", "Father's name", "Emergency contact number", "Company name", "State your reason",
              "Your full name (as per records)", "Mobile number (WhatsApp)", "Which city do you live in?"]
    form = make_form(*[text_q(i, t) for i, t in enumerate(titles, 1)])
    got = map_profile(form, {"name": "Ann", "phone": "1", "city": "Pune", "state": "MH"})
    assert got == {"your_full_name_as_per_records": "Ann", "mobile_number_whatsapp": "1", "which_city_do_you_live_in": "Pune"}
