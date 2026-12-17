import pytest

from formpilot.gen.random_gen import RandomFiller, preset_weights, random_rows
from formpilot.profile import map_profile
from formpilot.validator import validate_row, validate_rows


def test_random_rows_are_valid(synth, demo_all, demo_multi):
    for form in (synth, demo_all, demo_multi):
        filler = RandomFiller(form, seed=7, skip_optional=0.0)
        for row in random_rows(form, 25, filler):
            res = validate_row(form, row)
            assert res.ok, (form.title, row, res.issues)


def test_random_respects_validation(synth):
    filler = RandomFiller(synth, seed=1, skip_optional=0.0)
    for _ in range(30):
        assert 18 <= int(filler.value(synth.get_field("age"))) <= 60
        assert len(filler.value(synth.get_field("full_name"))) <= 20
        assert len(filler.value(synth.get_field("languages"))) >= 1


def test_weights(demo_all):
    filler = RandomFiller(demo_all, weights={"Where": {"Paris": 1}, "linear_scale": "positive"}, seed=3)
    where = demo_all.get_field("where")
    assert {filler.value(where) for _ in range(20)} == {"Paris"}
    scale = [int(filler.value(demo_all.get_field("linear_scale"))) for _ in range(300)]
    assert sum(scale) / len(scale) > 3.5
    with pytest.raises(ValueError):
        RandomFiller(demo_all, weights={"where": {"Tokyo": 1}}).value(where)
    with pytest.raises(ValueError):
        RandomFiller(demo_all, weights={"no such question": "positive"})


def test_preset_shapes():
    pos = preset_weights(5, "positive")
    assert pos[-1] > pos[0]
    assert preset_weights(5, "neutral")[2] == max(preset_weights(5, "neutral"))


def test_profile_mapping_and_defaults(synth, demo_all):
    prof = {"name": "Asha Rao", "email": "asha@example.com", "age": 22}
    m = map_profile(synth, prof)
    assert m == {"email": "asha@example.com", "full_name": "Asha Rao", "age": 22}
    m2 = map_profile(demo_all, prof)
    assert m2["name_your_fully_name"] == "Asha Rao"
    res = validate_rows(synth, [{"full_name": "Override", "do_you_code": "No"}], defaults=m)[0]
    assert res.ok and res.answers["full_name"] == "Override" and res.answers["age"] == "22"


def test_random_token_mixed_with_data(demo_all):
    filler = RandomFiller(demo_all, seed=5, skip_optional=1.0)
    res = validate_rows(demo_all, [{"where": "{{random}}", "name_your_fully_name": "Me"}], filler=filler)[0]
    assert res.ok and res.answers["name_your_fully_name"] == "Me"
    assert res.answers["where"] in demo_all.get_field("where").choices
    assert "long_paragraph" not in res.answers  # optional, skip_optional=1


def test_random_token_without_filling_blanks(demo_all):
    filler = RandomFiller(demo_all, seed=2, fill_blanks=False)
    res = validate_rows(demo_all, [{"where": "{{random}}", "name_your_fully_name": "Me"}], filler=filler)[0]
    assert res.answers["where"] in demo_all.get_field("where").choices
    assert "hour" not in res.answers  # blank and not filled
    assert any(i.key == "hour" and i.level == "error" for i in res.issues)


def test_demo_form_example_is_valid():
    from pathlib import Path

    from formpilot.store import load_form_file

    form = load_form_file(str(Path(__file__).parent.parent / "examples" / "demo-form.json"))
    assert form.title == "Campus Café Feedback"
    filler = RandomFiller(form, seed=11, skip_optional=0.0)
    histories = set()
    for row in random_rows(form, 40, filler):
        res = validate_row(form, row)
        assert res.ok, res.issues
        histories.add(tuple(res.page_history))
    assert (0, 1) in histories and (0, 2) in histories  # both branches get exercised
