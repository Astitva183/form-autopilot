from formpilot.fetcher import extract, form_id_from_url, view_url
from formpilot.schema import SUBMIT, Form, QType


def test_synthetic_structure(synth):
    assert synth.title == "Synthetic"
    assert synth.form_id == "e/TESTFORM"
    assert [p.title for p in synth.pages] == [None, "Section A", "Section B"]
    keys = [f.key for f in synth.fields]
    assert keys[:4] == ["email", "full_name", "age", "do_you_code"]
    assert synth.pages[0].static_items == ["Text: Welcome text"]


def test_branching(synth):
    q = synth.get_field("do_you_code")
    gotos = {o.value: o.goto for o in q.options}
    assert gotos["Yes"] == 2
    assert gotos["No"] == SUBMIT
    assert gotos[""] is None and q.has_other
    # Section B's header says "after Section A, submit"
    assert synth.pages[1].next_page == SUBMIT
    assert synth.pages[0].next_page is None


def test_validation_and_flags(synth):
    assert synth.get_field("full_name").validation.op == "max_chars"
    age = synth.get_field("age").validation
    assert (age.kind, age.op, age.args) == ("number", "between", [18, 60])
    assert synth.get_field("languages").validation.op == "at_least"
    assert synth.get_field("website").validation.op == "url"
    when = synth.get_field("when")
    assert when.date_has_time and when.date_has_year
    assert synth.get_field("how_long").time_is_duration
    assert not synth.get_field("resume").supported
    assert synth.get_field("rate").type == QType.RATING


def test_email_field(synth):
    e = synth.get_field("email")
    assert e.param == "emailAddress" and e.required


def test_demo_all_types(demo_all):
    assert demo_all.collect_email == 3
    grid = demo_all.get_field("grid_checkbox__question_a")
    assert grid.multi and grid.choices == ["1", "2", "3"]
    assert demo_all.get_field("grid_choice__question_1").multi is False
    place = demo_all.get_field("place")
    assert place.multi and place.has_other
    assert demo_all.get_field("linear_scale").scale_labels == ["Very bad", "Very good"]


def test_demo_multipage_has_empty_first_page(demo_multi):
    # a leading section header means page 0 is empty, as Google counts it
    assert len(demo_multi.pages) == 5
    assert demo_multi.pages[0].fields == []
    assert demo_multi.get_field("quiz_1").title == "Main Quiz"


def test_roundtrip(synth):
    again = Form.from_dict(synth.to_dict())
    assert again.to_dict() == synth.to_dict()


def test_urls():
    u = "https://docs.google.com/forms/u/0/d/e/1FAIpQLSabc/formResponse?usp=pp_url"
    assert form_id_from_url(u) == "e/1FAIpQLSabc"
    assert view_url(u) == "https://docs.google.com/forms/d/e/1FAIpQLSabc/viewform"


def test_extract():
    html = '<script>var FB_PUBLIC_LOAD_DATA_ = [null,["x",[]]];</script><input name="fbzx" value="-42">'
    data, fbzx = extract(html)
    assert data[1][0] == "x" and fbzx == "-42"
