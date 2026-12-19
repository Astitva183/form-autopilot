"""Cross-field rules for random answers: the ``_rules`` list in a weights file.

Without rules every question is answered on its own, so a random "Student"
can earn "Over 75k" a month. A rule looks at answers given earlier in the same
response and changes how later questions are answered::

    _rules:
      - when: {role: Student}                 # earlier answer(s) in this response
        then:                                 # replaces the usual weights for these questions
          monthly_income: {No income: 6, Under 25k: 2}
          age: {min: 17, max: 24}
          company: skip
      - when: {role: [Employed, Retired], age: {min: 40}}
        then: {monthly_income: [25k-75k, Over 75k]}

``when`` conditions (all must hold; write two rules for "or"):

- ``role: Student``           the answer is Student (for checkboxes: Student is ticked)
- ``role: [Student, Intern]`` any of these
- ``role: {not: Student}``    anything else
- ``age: {min: 18, max: 25}`` a number or date in this range, both ends included
- ``how_often: Other``        an "Other" answer was typed

A question that was left empty never matches. ``then`` takes the same values as
the top level of a weights file. The ``when`` question has to come before the
``then`` question in the form, because answers are picked in form order. When
several matching rules set the same question, the last one wins.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..schema import Field, Form, QType
from ..validator import Resolver, match_option

Test = Callable[[Any], bool]

_YES = ("Yes", "True", "On", "Y")
_NO = ("No", "False", "Off", "N")


def yaml_spellings(v: Any) -> List[str]:
    """Texts to try for a YAML value. PyYAML reads unquoted Yes/No/On/Off as booleans."""
    if isinstance(v, bool):
        return list(_YES if v else _NO)
    if isinstance(v, float) and v.is_integer():
        return [str(int(v)), str(v)]
    if isinstance(v, dt.datetime):
        return [v.strftime("%Y-%m-%d %H:%M")]
    if isinstance(v, dt.date):
        return [v.isoformat()]
    return [str(v)]


def find_option(f: Field, v: Any) -> Optional[str]:
    for text in yaml_spellings(v):
        opt, _ = match_option(f, text)
        if opt is not None:
            return opt
    return None


def blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, list) and not v)


def as_number(v: Any) -> float:
    if isinstance(v, bool):
        raise ValueError(v)
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v).replace(",", "").strip())


def as_date(v: Any) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return dt.date.fromisoformat(str(v).strip()[:10])


def _each(answer: Any) -> Sequence[Any]:
    return answer if isinstance(answer, list) else [answer]


def compile_condition(f: Field, spec: Any, where: str) -> Test:
    """Turn one ``when`` value into a test on that question's answer."""
    if isinstance(spec, dict):
        keys = set(spec)
        if keys == {"not"}:
            inner = compile_condition(f, spec["not"], where)
            return lambda a: not inner(a)
        if keys and keys <= {"min", "max"}:
            return _range_test(f, spec.get("min"), spec.get("max"), where)
        raise ValueError(f"{where}: use a value, a list, {{not: ...}} or {{min: ..., max: ...}}, not {spec!r}")
    if isinstance(spec, list):
        if not spec:
            raise ValueError(f"{where}: empty list")
        tests = [compile_condition(f, s, where) for s in spec]
        return lambda a: any(t(a) for t in tests)

    if f.is_choice or f.multi:
        opt = find_option(f, spec)
        if opt is not None:
            return lambda a: opt in _each(a)
        if f.has_other:
            if str(spec).strip().casefold() == "other":
                return lambda a: any(x not in f.choices for x in _each(a))
            typed = str(spec).strip().casefold()
            return lambda a: any(str(x).strip().casefold() == typed for x in _each(a))
        raise ValueError(f"{where}: {spec!r} is not an option of {f.display_title!r} "
                         f"(options: {', '.join(f.choices)})")

    wanted = {s.strip().casefold() for s in yaml_spellings(spec)}

    def same(x: Any) -> bool:
        if str(x).strip().casefold() in wanted:
            return True
        try:
            return as_number(x) == as_number(spec)
        except ValueError:
            return False

    return lambda a: any(same(x) for x in _each(a))


def _range_test(f: Field, lo: Any, hi: Any, where: str) -> Test:
    if lo is None and hi is None:
        raise ValueError(f"{where}: give min, max or both")
    if f.type == QType.DATE:
        conv: Callable[[Any], Any] = as_date
    else:
        conv = as_number
        if f.is_choice and not any(_is_number(c) for c in f.choices):
            raise ValueError(f"{where}: min/max needs numbers, but {f.display_title!r} has options "
                             f"{', '.join(f.choices)}; list the options instead")
    try:
        lo_v = conv(lo) if lo is not None else None
        hi_v = conv(hi) if hi is not None else None
    except ValueError:
        kind = "a date (YYYY-MM-DD)" if conv is as_date else "a number"
        raise ValueError(f"{where}: min/max must be {kind}") from None

    def test(a: Any) -> bool:
        for x in _each(a):
            try:
                v = conv(x)
            except ValueError:
                continue
            if (lo_v is None or v >= lo_v) and (hi_v is None or v <= hi_v):
                return True
        return False

    return test


def _is_number(text: str) -> bool:
    try:
        as_number(text)
        return True
    except ValueError:
        return False


@dataclass
class Rule:
    number: int  # 1-based, for messages
    when: List[Tuple[str, Test]] = field(default_factory=list)
    then: Dict[str, Any] = field(default_factory=dict)

    def matches(self, answers: Dict[str, Any]) -> bool:
        for key, test in self.when:
            a = answers.get(key)
            if blank(a) or not test(a):
                return False
        return True


def parse_rules(form: Form, raw: Any, resolver: Optional[Resolver] = None) -> List[Rule]:
    if not isinstance(raw, list):
        raise ValueError("_rules: expected a list of rules, each with `when:` and `then:`")
    resolver = resolver or Resolver(form)
    order = {f.key: i for i, f in enumerate(form.fields)}
    rules = []
    for n, item in enumerate(raw, 1):
        where = f"_rules rule {n}"
        if not isinstance(item, dict) or set(item) - {"when", "then"} or not {"when", "then"} <= set(item):
            raise ValueError(f"{where}: needs exactly `when:` and `then:`")
        when, then = item["when"], item["then"]
        if not isinstance(when, dict) or not when:
            raise ValueError(f"{where}: `when:` needs at least one `question: value`")
        if not isinstance(then, dict) or not then:
            raise ValueError(f"{where}: `then:` needs at least one `question: weights`")
        rule = Rule(n)
        for col, cond in when.items():
            f = _field(form, resolver, col, f"{where} when")
            rule.when.append((f.key, compile_condition(f, cond, f"{where} when {col}")))
        for col, spec in then.items():
            f = _field(form, resolver, col, f"{where} then")
            for wkey, _ in rule.when:
                w = form.get_field(wkey)
                if f.key == wkey:
                    raise ValueError(f"{where}: {f.display_title!r} is in both `when:` and `then:`")
                if order[f.key] < order[wkey]:
                    raise ValueError(
                        f"{where}: {f.display_title!r} is asked before {w.display_title!r}, so its answer "
                        f"is picked first and can't depend on it. Put the condition on the earlier question.")
            rule.then[f.key] = spec
        rules.append(rule)
    return rules


def _field(form: Form, resolver: Resolver, col: Any, where: str) -> Field:
    key = resolver.resolve(str(col))
    if key is None:
        raise ValueError(f"{where}: no question matches {col!r} (see `formpilot fetch` for keys)")
    return form.get_field(key)
