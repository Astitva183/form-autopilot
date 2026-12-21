"""Your saved personal details, matched to questions by title.

Stored in ``~/.formpilot/profile.yaml`` (or ``$FORMPILOT_PROFILE``). Any key
works; well-known keys also match common phrasings ("Your full name",
"Mobile number", "Roll no." ...).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from .keys import normalize_label
from .schema import Form, QType
from .validator import match_option

ALIASES: Dict[str, list] = {
    "name": ["name", "full name", "your name", "student name", "candidate name", "applicant name"],
    "first_name": ["first name", "given name"],
    "last_name": ["last name", "surname", "family name"],
    "email": ["email", "e mail", "email address", "email id", "mail id", "gmail"],
    "phone": ["phone", "mobile", "contact number", "whatsapp", "phone number", "mobile number", "contact no"],
    "age": ["age"],
    "gender": ["gender", "sex"],
    "dob": ["dob", "date of birth", "birthday", "birth date"],
    "city": ["city", "town", "current city"],
    "state": ["state"],
    "country": ["country", "nationality"],
    "address": ["address", "residential address"],
    "college": ["college", "university", "institute", "college name", "school"],
    "branch": ["branch", "department", "stream", "major"],
    "year": ["year", "year of study", "current year", "batch"],
    "roll_no": ["roll", "roll no", "roll number", "enrollment number", "registration number", "student id",
                "usn", "prn"],
    "company": ["company", "organisation", "organization", "employer", "company name"],
    "job_title": ["designation", "job title", "role", "position", "occupation"],
    "linkedin": ["linkedin", "linkedin profile", "linkedin url"],
    "github": ["github", "github profile", "github url"],
    "website": ["website", "portfolio", "personal website"],
}


def profile_path() -> Path:
    env = os.environ.get("FORMPILOT_PROFILE")
    return Path(env).expanduser() if env else Path.home() / ".formpilot" / "profile.yaml"


def load_profile(path: Optional[str] = None) -> Dict[str, Any]:
    p = Path(path).expanduser() if path else profile_path()
    if not p.exists():
        return {}
    from .data_io import load_yaml

    data = load_yaml(p.read_text(encoding="utf-8"), str(p)) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p}: expected key: value pairs")
    return data


def save_profile(data: Dict[str, Any], path: Optional[str] = None) -> Path:
    p = Path(path).expanduser() if path else profile_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=True), encoding="utf-8")
    return p


def _score(title: str, phrase: str) -> float:
    if not phrase:
        return 0.0
    if title == phrase:
        return 1.0
    if re.search(rf"\b{re.escape(phrase)}\b", title):
        return 0.6 + 0.4 * len(phrase) / max(len(title), 1)
    return 0.0


def map_profile(form: Form, profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return {field key: value} for questions a profile entry clearly answers."""
    out: Dict[str, Any] = {}
    if not profile:
        return out
    for f in form.fillable:
        if f.type == QType.EMAIL:
            if "email" in profile:
                out[f.key] = profile["email"]
            continue
        if f.row or f.type in (QType.LINEAR_SCALE, QType.RATING):
            continue
        title = normalize_label(f.title)
        best, best_score = None, 0.0
        for pkey in profile:
            phrases = ALIASES.get(pkey, []) + [normalize_label(pkey)]
            s = max(_score(title, normalize_label(ph)) for ph in phrases)
            if normalize_label(pkey) == normalize_label(f.key):
                s = 1.0
            if s > best_score:
                best, best_score = pkey, s
        if best is None or best_score < 0.6:
            continue
        value = profile[best]
        if f.is_choice and not f.multi:
            opt, _ = match_option(f, str(value))
            if opt is None and not f.has_other:
                continue
            value = opt or value
        out[f.key] = value
    return out
