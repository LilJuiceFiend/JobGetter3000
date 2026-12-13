"""Explicitly reviewed local application answers; no credential or LLM access."""
from pathlib import Path
import re
import unicodedata

from applypilot.materials_claims import canonical, sha, atomic_write, read_json

FACTS = {
    "first_name", "last_name", "full_name", "email", "phone", "city", "state",
    "country", "postal_code", "linkedin", "github", "portfolio", "website",
    "current_title", "authorized_us", "sponsorship_us",
}
LABELS = {
    "first name": "first_name", "given name": "first_name",
    "last name": "last_name", "family name": "last_name", "surname": "last_name",
    "full name": "full_name", "name": "full_name",
    "email": "email", "email address": "email", "phone": "phone",
    "phone number": "phone", "mobile phone": "phone",
    "city": "city", "state": "state", "state province": "state",
    "country": "country", "zip code": "postal_code", "postal code": "postal_code",
    "linkedin": "linkedin", "linkedin url": "linkedin", "linkedin profile": "linkedin",
    "github": "github", "github url": "github", "portfolio": "portfolio",
    "portfolio url": "portfolio", "website": "website", "personal website": "website",
    "current job title": "current_title", "current title": "current_title",
    "are you legally authorized to work in the united states": "authorized_us",
    "are you authorized to work in the united states": "authorized_us",
    "will you now or in the future require sponsorship to work in the united states": "sponsorship_us",
    "will you now or in the future require visa sponsorship in the united states": "sponsorship_us",
}
NEVER = re.compile(r"\b(consent|certify|certification of accuracy|attest|agree|acknowledg\w*|signature|"
                   r"background check|terms|privacy policy|captcha|password|social security|"
                   r"ssn|date of birth|birthdate|bank account|credit card|passport|"
                   r"gender|race|ethnicity|disability|veteran|sexual orientation|pronouns)\b",re.I)


def label_key(label):
    value = "".join(c for c in unicodedata.normalize("NFKD",str(label or "").casefold()) if not unicodedata.combining(c))
    value = re.sub(r"\b(required|optional)\b", "", value)
    return " ".join(re.sub(r"[^a-z0-9+#.]+"," ",value).split()).strip(".")


def draft(profile):
    p = profile.get("personal", {})
    full = p.get("full_name") or ""
    parts = full.split()
    a = profile.get("work_authorization", {})
    e = profile.get("experience", {})
    facts = {"full_name":full, "first_name":parts[0] if len(parts)>1 else "",
             "last_name":" ".join(parts[1:]) if len(parts)>1 else "",
             "email":p.get("email"),"phone":p.get("phone"),"city":p.get("city"),
             "state":p.get("province_state"),"country":p.get("country"),
             "postal_code":p.get("postal_code"),"linkedin":p.get("linkedin_url"),
             "github":p.get("github_url"),"portfolio":p.get("portfolio_url"),
             "website":p.get("website_url"),"current_title":e.get("current_title")}
    # The existing profile's target country is not necessarily the work-authorized
    # country. Do not infer US answers: owner adds these explicitly after review.
    return {"version":1,"facts":{k:v for k,v in facts.items() if isinstance(v,str) and v.strip()},
            "approved_routes":[],"job_answers":{}}


def validate(data):
    if not isinstance(data,dict) or set(data)!={"version","facts","approved_routes","job_answers"} or data["version"]!=1:
        raise ValueError("Invalid application answer schema")
    facts=data["facts"]
    if not isinstance(facts,dict) or not set(facts)<=FACTS:
        raise ValueError("Unknown or sensitive profile field")
    for key,value in facts.items():
        if key in {"authorized_us","sponsorship_us"}:
            if type(value) is not bool:
                raise ValueError("US authorization answers must be explicitly true or false")
        elif not isinstance(value,str) or not value.strip() or len(value)>500 or any(ord(c)<32 for c in value):
            raise ValueError("Invalid approved profile value")
    routes=data["approved_routes"]
    if not isinstance(routes,list) or any(not isinstance(x,str) or not re.fullmatch(r"(greenhouse|lever|lever_eu):[A-Za-z0-9_-]{1,100}",x) for x in routes):
        raise ValueError("Routes must be exact provider:tenant approvals")
    if not isinstance(data["job_answers"],dict):
        raise ValueError("Invalid job answer map")
    for key, answers in data["job_answers"].items():
        if not re.fullmatch(r"ats:(greenhouse|lever|lever_eu):[a-z0-9_-]+:[a-f0-9-]+",key) or not isinstance(answers,dict):
            raise ValueError("Answers must be scoped to exact ATS requisition")
        for label, value in answers.items():
            if not isinstance(label,str) or not label.strip() or len(label)>500 or NEVER.search(label):
                raise ValueError("Sensitive/consent answer must be handled manually")
            if not isinstance(value,str) or not value.strip() or len(value)>2000 or any(ord(c)<32 and c!="\n" for c in value):
                raise ValueError("Invalid reviewed job answer")
    return data


def approve(root, data):
    validate(data)
    blob=canonical(data)
    ident=sha(blob)
    root=Path(root)
    atomic_write(root/"answer-approvals"/(ident+".json"),blob)
    atomic_write(root/"active-answers.txt",ident.encode("ascii"))
    return ident


def load(root):
    root=Path(root)
    aid=(root/"active-answers.txt").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}",aid):
        raise ValueError("Invalid answer approval")
    data=read_json(root/"answer-approvals"/(aid+".json"))
    if sha(canonical(data))!=aid:
        raise ValueError("Answer approval integrity failure")
    return aid,validate(data)


def answer(label, data, route):
    if NEVER.search(label):
        return None
    # Exact job-scoped overrides only, no fuzzy inference from a resume.
    specific=data["job_answers"].get(route.key,{})
    if label in specific:
        return specific[label]
    key=LABELS.get(label_key(label))
    value=data["facts"].get(key)
    if type(value) is bool:
        return "Yes" if value else "No"
    return value
