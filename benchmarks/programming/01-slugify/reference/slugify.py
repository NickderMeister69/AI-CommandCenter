import re

_MAP = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(_MAP)).strip("-")
    if not slug:
        raise ValueError("leer")
    return slug
