"""Owner-approved local source snapshots and deterministic claim selection.

Approval means the candidate attests to the wording; it is not independent
verification of employment history. Never ingest job descriptions as claims.
"""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path

BULLET = re.compile(r"^\s*(?:[-•▪●]\s+)(\S.*)$")
TOKEN = re.compile(r"(?<!\w)(?:c\#|c\+\+|\.net|[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*)(?!\w)", re.I)
STOP = set("the a an and or with for of in to on by from as at is are was were be been this that it its using use used work team years experience".split())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def words(text):
    return {m.group().lower() for m in TOKEN.finditer(text or "")} - STOP


def draft_claims(text):
    """Only reorder contiguous single-line bullet runs. Never guess role boundaries.

    Wrapped/nonbullet paragraphs remain exactly as written. A run immediately
    followed by nonblank nonbullet text may contain wrapped claims: leave it
    unchanged. Each claim retains its line index and source wording.
    """
    lines = text.splitlines()
    groups = []
    i = 0
    while i < len(lines):
        if not BULLET.match(lines[i]):
            i += 1
            continue
        start = i
        while i < len(lines) and BULLET.match(lines[i]):
            i += 1
        if i < len(lines) and lines[i].strip():
            continue
        # Exclude singleton runs from reordering, but retain their exact wording
        # for selection only if the bullet is complete and clearly delimited.
        groups.append({"start": start, "claims": [
            {"id": f"line-{n+1}", "line": n, "text": lines[n],
             "tags": sorted(words(BULLET.match(lines[n]).group(1)))}
            for n in range(start, i)
        ]})
    return {"version": 1, "source_text_sha256": sha(text.encode("utf-8")), "groups": groups}


def validate_claims(text, library):
    expected = draft_claims(text)
    if not isinstance(library, dict) or set(library) not in ({"version", "source_text_sha256", "groups"}, {"version", "source_text_sha256", "groups", "cover_style"}):
        raise ValueError("Invalid claim library schema")
    if library.get("cover_style","direct") not in ("direct","hello","formal","brief"):
        raise ValueError("Unknown cover style")
    # Accept the exact source or its uniform LF/CRLF representation.
    # Snapshot manifests still authenticate the original bytes and library.
    hashes = {expected["source_text_sha256"]}
    lf = text.replace("\r\n", "\n")
    crlf = lf.replace("\n", "\r\n")
    if "\r" not in lf and text in (lf, crlf):
        hashes.update(sha(value.encode("utf-8")) for value in (lf, crlf))
    if library["version"] != 1 or library["source_text_sha256"] not in hashes:
        raise ValueError("Claim library does not match the approved original text")
    if not isinstance(library["groups"], list):
        raise ValueError("Invalid claim groups")
    # The candidate may remove groups, but cannot add, move or rewrite a claim.
    available = {g["start"]: g for g in expected["groups"]}
    used = set()
    for group in library["groups"]:
        if not isinstance(group, dict) or set(group) != {"start", "claims"}:
            raise ValueError("Invalid claim group")
        start = group["start"]
        if type(start) is not int or start not in available or start in used:
            raise ValueError("Unknown or duplicate source group")
        used.add(start)
        original = available[start]["claims"]
        claims = group["claims"]
        if not isinstance(claims, list) or len(claims) != len(original):
            raise ValueError("Approved runs must retain every source bullet")
        for actual, source in zip(claims, original, strict=True):
            if not isinstance(actual, dict) or set(actual) != {"id", "line", "text", "tags"}:
                raise ValueError("Invalid claim")
            if any(actual[k] != source[k] for k in ("id", "line", "text")):
                raise ValueError("Claim wording or source scope changed")
            if not isinstance(actual["tags"], list) or any(
                not isinstance(tag, str) or tag not in source["tags"] for tag in actual["tags"]
            ):
                raise ValueError("Claim tags must be supported by the source text")
    return library


def select(text, library, posting):
    validate_claims(text, library)
    lines = text.splitlines()
    title_words = words(posting.get("title"))
    desc_words = words(posting.get("full_description"))
    selected = []
    for group in library["groups"]:
        ranked = sorted(group["claims"], key=lambda c: (
            -(3*len(set(c["tags"]) & title_words) + len(set(c["tags"]) & desc_words)), c["line"]))
        start = group["start"]
        lines[start:start+len(ranked)] = [c["text"] for c in ranked]
        selected.extend(c["id"] for c in ranked)
    ending = "\n" if text.endswith(("\n", "\r")) else ""
    return "\n".join(lines)+ending, selected


def valid_pdf(data):
    from io import BytesIO
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(data), strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 10:
        raise ValueError("Expected an unencrypted PDF of 1–10 pages")
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    if not extracted.strip():
        raise ValueError("PDF must contain readable text")
    return extracted, len(reader.pages)


def snapshot(root, text_path, pdf_path, claims_path=None, cover_style=None, expected_hashes=None):
    """Only invoked by the explicit local approval command."""
    text_bytes = Path(text_path).read_bytes()
    text = text_bytes.decode("utf-8-sig")
    pdf = Path(pdf_path).read_bytes()
    if expected_hashes is not None and (sha(text_bytes), sha(pdf)) != tuple(expected_hashes):
        raise ValueError("Source files changed after review")
    if not text.strip() or len(text_bytes)>100_000 or len(pdf)>20_000_000:
        raise ValueError("Missing or unusually large resume source")
    valid_pdf(pdf)
    library = validate_claims(text, read_json(claims_path)) if claims_path else {
        "version": 1, "source_text_sha256": sha(text.encode("utf-8")), "groups": []}
    if cover_style is not None:
        library["cover_style"] = cover_style
    validate_claims(text, library)
    manifest = {"version": 1, "text_sha256": sha(text_bytes), "pdf_sha256": sha(pdf),
                "claims_sha256": sha(canonical(library)), "approval": "candidate_attested"}
    approval_id = sha(canonical(manifest))
    directory = Path(root) / "approvals" / approval_id
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in (("resume.txt", text_bytes), ("resume.pdf", pdf),
                       ("claims.json", canonical(library)), ("approval.json", canonical(manifest))):
        atomic_write(directory / name, data)
    # The pointer is switched last; incomplete approvals cannot be active.
    atomic_write(Path(root) / "active-approval.txt", approval_id.encode("ascii"))
    return approval_id


def atomic_write(path, data):
    import os
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_approval(root):
    root = Path(root)
    try:
        aid = (root / "active-approval.txt").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        raise ValueError("No approved resume. Run jobgetter_materials approve first.") from None
    if not re.fullmatch(r"[0-9a-f]{64}", aid):
        raise ValueError("Invalid approval pointer")
    base = root / "approvals" / aid
    manifest = read_json(base / "approval.json")
    if sha(canonical(manifest)) != aid or manifest.get("approval") != "candidate_attested":
        raise ValueError("Approval manifest integrity failure")
    text_bytes = (base / "resume.txt").read_bytes()
    pdf = (base / "resume.pdf").read_bytes()
    claims = read_json(base / "claims.json")
    if (sha(text_bytes) != manifest["text_sha256"] or sha(pdf) != manifest["pdf_sha256"]
            or sha(canonical(claims)) != manifest["claims_sha256"]):
        raise ValueError("Approved source integrity failure; reapprove deliberately")
    text = text_bytes.decode("utf-8-sig")
    validate_claims(text, claims)
    return aid, text, pdf, claims
