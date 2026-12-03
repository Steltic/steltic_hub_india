"""Resolve IS 800 edition requests shared by the local QFM interfaces."""
import re


CURRENT = "IS_800_2026"
LEGACY = "IS_800_2007"
COLLECTIONS = {CURRENT: "engineering_standards_IS800", LEGACY: "engineering_standards_IS800_2007"}
_GROUPS = {"", "spec", "specification", "standards", "india", "is_bis", "all"}
_HOSTED = re.compile(r"^engineering_standards?_", re.I)
_REFERENCE = re.compile(
    r"(?<!\w)IS[\s_-]*800(?:[\s:_-]*\(?([0-9]{4})\)?)?(?!\w|\s*[:_-]\s*\d)", re.I
)


def scope(query="", *selectors):
    """Return (stem, query without inline designation, conflict note).

    A dated request pins that edition, even when only a different one is installed.
    An unrelated document selector may contain a cross-reference to IS 800 in its query.
    """
    years = set()
    named = False
    for selector in selectors:
        name = _HOSTED.sub("", str(selector or "").strip())
        if name.lower() in _GROUPS:
            continue
        match = _REFERENCE.fullmatch(name)
        if not match:
            if re.match(r"^IS[\s_-]*800(?!\d)", name, re.I):
                return None, query, f"Unrecognized IS 800 edition selector {name!r}"
            return None, query, ""
        named = True
        if match[1]:
            years.add(match[1])
    references = list(_REFERENCE.finditer(query))
    if not named and not references:
        return None, query, ""
    years.update(m[1] for m in references if m[1])
    if len(years) > 1:
        return None, query, "Conflicting IS 800 editions requested: " + ", ".join(sorted(years))
    stem = "IS_800_" + years.pop() if years else CURRENT
    # A stored record id contains the document name as part of its key.
    if references and not query.startswith(("spec:", "spec-page:", "spec-eq:", "spec-tbl:")):
        query = _REFERENCE.sub(" ", query).strip(" ,:;-") or query
    return stem, query, ""
