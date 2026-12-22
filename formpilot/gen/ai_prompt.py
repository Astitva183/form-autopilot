"""Build a prompt that any chat AI can answer with valid response data, and
read the JSON back out of whatever the AI replies."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence

from ..schema import SUBMIT, Field, Form, QType

SYSTEM = ("You write realistic, varied, synthetic responses to questionnaires. "
          "You reply with strict JSON only.")


def _page_name(form: Form, idx: int) -> str:
    if idx == SUBMIT:
        return "submit (end of form)"
    p = form.pages[idx]
    return f"page {idx + 1}" + (f" \"{p.title}\"" if p.title else "")


def describe_field(form: Form, f: Field) -> str:
    req = "required" if f.required else "optional"
    t = f.type
    if t == QType.EMAIL:
        kind = "email address"
    elif t == QType.SHORT:
        kind = "short text (one line)"
    elif t == QType.PARAGRAPH:
        kind = "paragraph text"
    elif t == QType.DATE:
        kind = f"date \"{f.value_hint()}\""
    elif t == QType.TIME:
        kind = f"{'duration' if f.time_is_duration else 'time'} \"{f.value_hint()}\""
    elif f.multi:
        kind = f"array of one or more of {json.dumps(f.choices, ensure_ascii=False)}"
    elif f.is_choice:
        kind = f"exactly one of {json.dumps(f.choices, ensure_ascii=False)}"
    else:
        kind = f.type.label
    if f.is_choice and f.has_other:
        kind += " (or a short custom text for 'Other')"
    if t == QType.LINEAR_SCALE and f.scale_labels:
        kind += f" where {f.choices[0]} = {f.scale_labels[0]!r} and {f.choices[-1]} = {f.scale_labels[-1]!r}"
    line = f"- `{f.key}` ({req}) {kind}: {json.dumps(f.display_title, ensure_ascii=False)}"
    if f.description:
        line += f" — note: {' '.join(str(f.description).split())[:200]}"
    if f.validation:
        line += f" — rule: {f.validation.describe()}"
    if f.column_group is not None:
        line += " — rule: no two rows of this grid may have the same answer"
    jumps = [f"{json.dumps(o.value or 'Other', ensure_ascii=False)} → {_page_name(form, o.goto)}" for o in f.options if o.goto is not None]
    if jumps:
        line += f" — branching: {'; '.join(jumps)}"
    return line


def describe_form(form: Form) -> str:
    out: List[str] = [f"Title: {form.title}"]
    if form.description:
        out.append(f"Description: {' '.join(str(form.description).split())[:600]}")
    n = len(form.pages)
    for p in form.pages:
        if not p.fields:
            continue
        name = _page_name(form, p.index)
        head = f"\n{name[0].upper()}{name[1:]}"
        if p.description:
            head += f" — {' '.join(str(p.description).split())[:200]}"
        out.append(head)
        out.extend(describe_field(form, f) for f in p.fields if f.supported)
        nxt = p.default_next(n)
        if p.next_page is not None:
            out.append(f"  (after this page, unless an answer says otherwise: go to {_page_name(form, nxt)})")
    return "\n".join(out)


def build_prompt(form: Form, n: int, persona: Optional[str] = None, instructions: Optional[str] = None,
                 skip_optional: float = 0.25, avoid: Sequence[str] = ()) -> str:
    branching = any(f.branches for f in form.fields) or any(p.next_page is not None for p in form.pages)
    who = f"\nThe people answering are: {persona.strip()}\n" if persona else ""
    rules = [
        f'Reply with ONLY a JSON object shaped like {{"responses": [{{...}}, ...]}} holding exactly {n} '
        "responses. No prose, no markdown fences.",
        "Each response is an object whose property names are the `keys` listed above (not the question text).",
        "Copy option text exactly. Checkbox answers are JSON arrays of option texts.",
        "Dates are YYYY-MM-DD, times are HH:MM in 24h form.",
        "Answer every required question on each page the response visits; obey every rule.",
        f"Leave out optional questions in roughly {int(skip_optional * 100)}% of cases, as real people do.",
        "Make the responses varied and believable: different names, writing styles, lengths and opinions, "
        "with a realistic spread over the options. Keep each response internally consistent.",
    ]
    if branching:
        rules.append("Respect branching: when an answer jumps past a page or ends the form, leave out "
                     "the questions on pages that response never reaches.")
    if avoid:
        rules.append("Do not reuse these answers from earlier batches: " + ", ".join(json.dumps(a, ensure_ascii=False) for a in avoid))
    if instructions:
        rules.append(instructions.strip())
    numbered = "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))
    return (
        f"Generate {n} realistic sample responses to the Google Form below.\n{who}\n"
        f"## Form\n{describe_form(form)}\n\n## Output rules\n{numbered}\n"
    )


_FENCE = re.compile(r"```(?:json|jsonl)?\s*(.*?)```", re.S | re.I)


def extract_rows(text: str) -> List[Dict[str, Any]]:
    """Pull response rows out of an AI reply (JSON, fenced JSON, or JSON lines)."""
    from ..data_io import DataError, _rows_from_obj

    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    dec = json.JSONDecoder()
    for cand in candidates:
        cand = cand.strip()
        try:
            return _rows_from_obj(json.loads(cand), "AI reply")
        except (json.JSONDecodeError, DataError):
            pass
        lines = [ln for ln in cand.splitlines() if ln.strip().startswith("{")]
        if len(lines) > 1:  # JSON lines
            try:
                return _rows_from_obj([json.loads(ln) for ln in lines], "AI reply")
            except (json.JSONDecodeError, DataError):
                pass
        for i, ch in enumerate(cand):
            if ch in "[{":
                try:
                    obj, _ = dec.raw_decode(cand[i:])
                    return _rows_from_obj(obj, "AI reply")
                except (json.JSONDecodeError, DataError):
                    continue
    raise ValueError("could not find JSON responses in the AI reply")
