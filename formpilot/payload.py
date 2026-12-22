"""Turn validated answers into what Google expects: a POST body for
``formResponse`` or a pre-filled ``viewform`` link."""

from __future__ import annotations

from typing import Dict, List, Union
from urllib.parse import urlencode

from .schema import Field, Form, QType
from .validator import RowResult

Body = Dict[str, Union[str, List[str]]]
OTHER = "__other_option__"


def _field_params(f: Field, value, prefill: bool) -> Body:
    p = f.param
    out: Body = {}
    if f.type == QType.DATE:
        date, _, time = str(value).partition(" ")
        y, m, d = date.split("-")
        if prefill:
            out[p] = date if f.date_has_year else f"{m}-{d}"
            if time:
                out[p] = f"{out[p]} {time}"
            return out
        if f.date_has_year:
            out[f"{p}_year"] = y
        out[f"{p}_month"], out[f"{p}_day"] = m, d
        if time:
            hh, mm = time.split(":")
            out[f"{p}_hour"], out[f"{p}_minute"] = hh, mm
        return out
    if f.type == QType.TIME:
        if prefill:
            out[p] = str(value)
            return out
        parts = str(value).split(":")
        out[f"{p}_hour"], out[f"{p}_minute"] = parts[0], parts[1]
        if f.time_is_duration:
            out[f"{p}_second"] = parts[2] if len(parts) > 2 else "00"
        return out
    if f.multi:
        values = list(value)
        others = [v for v in values if v not in f.choices]
        picked = [v for v in values if v in f.choices]
        if others:
            picked.append(OTHER)
            out[f"{p}.other_option_response"] = others[0]
        out[p] = picked
        return out
    if f.is_choice and value not in f.choices:
        out[p] = OTHER
        out[f"{p}.other_option_response"] = str(value)
        return out
    out[p] = str(value)
    return out


def build_body(form: Form, result: RowResult) -> Body:
    body: Body = {}
    for key, value in result.answers.items():
        if form.get_field(key).type != QType.FILE_UPLOAD:  # only a browser can add files
            body.update(_field_params(form.get_field(key), value, prefill=False))
    body["pageHistory"] = ",".join(str(p) for p in (result.page_history or [0]))
    body["fvv"] = "1"
    if form.fbzx:
        body["fbzx"] = form.fbzx
    return body


def prefill_link(form: Form, result: RowResult) -> str:
    params: Body = {"usp": "pp_url"}
    for key, value in result.answers.items():
        if form.get_field(key).type != QType.FILE_UPLOAD:
            params.update(_field_params(form.get_field(key), value, prefill=True))
    return f"{form.view_url}?{urlencode(params, doseq=True)}"
