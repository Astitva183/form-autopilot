"""Your saved personal details, matched to questions by title.

Stored in ``~/.formpilot/profile.yaml`` (or ``$FORMPILOT_PROFILE``). Any key
works; well-known keys also match common phrasings ("Your full name",
"Mobile number", "Roll no." ...).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .keys import normalize_label
from .schema import Form, QType
from .validator import match_option, normalize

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
    from .data_io import load_yaml, read_text

    data = load_yaml(read_text(p), str(p), as_text=True) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p}: expected key: value pairs")
    return data


def save_profile(data: Dict[str, Any], path: Optional[str] = None) -> Path:
    p = Path(path).expanduser() if path else profile_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=True), encoding="utf-8")
    return p


# words that say nothing about what is asked
_FILLER = set("""a an the of to in on at for is are and or as per your you yours my me i we us our please kindly enter
write type give provide fill mention tell share what whats which where how do does did have has with here below this it
no number num id details full complete current present permanent valid official personal active own live living based
residence records record block capital letters only required optional if any applicable""".split())
# the question is about somebody or something else
_SOMEONE_ELSE = set("""father mother parent parents guardian spouse husband wife partner child son daughter brother sister
sibling friend friends emergency nominee referrer referral reference referee supervisor manager teacher professor
instructor mentor hod principal coordinator pet dog cat event project team product course file user username nick
nickname bank account branch hotel hospital doctor previous last other secondary alternate alternative""".split())


def _aliases(pkey: str) -> List[str]:
    label = normalize_label(pkey)
    return ALIASES.get(label.replace(" ", "_"), []) + [label]


def _score(title: str, pkey: str) -> float:
    """How well a profile entry answers a question: the share of the title's
    meaningful words that its phrases cover. 0 when it asks about someone else."""
    phrases = [normalize_label(p) for p in _aliases(pkey)]
    if title in phrases:
        return 1.0
    words = title.split()
    known = {w for p in phrases for w in p.split()}
    if any(w in _SOMEONE_ELSE and w not in known for w in words):
        return 0.0
    covered = {w for p in phrases if re.search(rf"\b{re.escape(p)}\b", title) for w in p.split()}
    content = [w for w in words if w not in _FILLER or w in covered]
    return sum(w in covered for w in content) / len(content) if content else 0.0


def map_profile(form: Form, profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return {field key: value} for questions a profile entry clearly answers."""
    out: Dict[str, Any] = {}
    if not profile:
        return out
    for f in form.fillable:
        if f.type == QType.EMAIL:
            mail = next((v for k, v in profile.items() if "email" in _aliases(k)), None)
            if mail:
                out[f.key] = mail
            continue
        if f.row or f.type in (QType.LINEAR_SCALE, QType.RATING):
            continue
        title = normalize_label(f.title)
        best, best_score = None, 0.5  # more than half of the question must be about it
        for pkey in profile:
            s = 1.0 if normalize_label(pkey) == normalize_label(f.key) else _score(title, pkey)
            if s > best_score:
                best, best_score = pkey, s
        if best is None:
            continue
        value = profile[best]
        if f.multi:
            if any(i.level == "error" for i in normalize(f, value)[1]):
                continue
        elif f.is_choice:
            opt, _ = match_option(f, str(value))
            if opt is None and not f.has_other:
                continue
            value = opt or value
        out[f.key] = value
    return out
