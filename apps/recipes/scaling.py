import re
from fractions import Fraction

MIN_SERVINGS = 1
MAX_SERVINGS = 12
DEFAULT_SERVINGS = 2

_QTY = re.compile(
    r"^\s*(?P<qty>"
    r"\d+\s+\d+\s*/\s*\d+"
    r"|\d+\s*/\s*\d+"
    r"|\d+[.,]\d+"
    r"|\d+"
    r"|[½¼¾⅓⅔]"
    r")(?P<rest>\s+.*)?$"
)
_UNICODE = {
    "½": Fraction(1, 2),
    "¼": Fraction(1, 4),
    "¾": Fraction(3, 4),
    "⅓": Fraction(1, 3),
    "⅔": Fraction(2, 3),
}
_FIXED_UNITS = {"kg", "g", "mg", "l", "ml", "cl"}
_UNIT_FORMS = {
    "taza": ("taza", "tazas"),
    "tazas": ("taza", "tazas"),
    "cucharada": ("cucharada", "cucharadas"),
    "cucharadas": ("cucharada", "cucharadas"),
    "cucharadita": ("cucharadita", "cucharaditas"),
    "cucharaditas": ("cucharadita", "cucharaditas"),
    "diente": ("diente", "dientes"),
    "dientes": ("diente", "dientes"),
    "lata": ("lata", "latas"),
    "latas": ("lata", "latas"),
    "pizca": ("pizca", "pizcas"),
    "pizcas": ("pizca", "pizcas"),
}


def base_servings(recipe):
    if recipe.servings:
        return recipe.servings
    return DEFAULT_SERVINGS


def parse_servings(raw, fallback):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return fallback
    return max(MIN_SERVINGS, min(MAX_SERVINGS, value))


def viewed_servings(recipe, raw):
    return parse_servings(raw, base_servings(recipe))


def servings_label(count):
    if count == 1:
        return "1 ración"
    return f"{count} raciones"


def viewed_meta(recipe, servings):
    parts = [recipe.get_category_display()]
    if recipe.servings or recipe.ingredient_lines:
        parts.append(servings_label(servings))
    if recipe.prep_time_minutes:
        parts.append(f"{recipe.prep_time_minutes} min")
    return " · ".join(parts)


def scaled_ingredient_lines(recipe, servings):
    base = base_servings(recipe)
    return [scale_ingredient_line(line, base, servings) for line in recipe.ingredient_lines]


def scale_ingredient_line(line, base, servings):
    if base <= 0 or servings == base:
        return line
    match = _QTY.match(line)
    if not match:
        return line
    quantity = _parse_quantity(match.group("qty"))
    if quantity is None:
        return line
    scaled = quantity * Fraction(servings, base)
    rest = match.group("rest") or ""
    return f"{_format_quantity(scaled)}{_adjust_rest(rest, scaled)}".strip()


def _parse_quantity(text):
    raw = (text or "").strip()
    if raw in _UNICODE:
        return _UNICODE[raw]
    raw = raw.replace(",", ".")
    if " " in raw and "/" in raw:
        whole, frac = raw.split(None, 1)
        piece = _parse_fraction(frac)
        if piece is None:
            return None
        return Fraction(int(whole)) + piece
    if "/" in raw:
        return _parse_fraction(raw)
    try:
        return Fraction(raw)
    except (ValueError, ZeroDivisionError):
        return None


def _parse_fraction(text):
    parts = text.replace(" ", "").split("/")
    if len(parts) != 2:
        return None
    try:
        return Fraction(int(parts[0]), int(parts[1]))
    except (ValueError, ZeroDivisionError):
        return None


def _format_quantity(value):
    value = Fraction(value).limit_denominator(8)
    if value.denominator == 1:
        return str(value.numerator)
    if value.numerator > value.denominator and value.denominator in {2, 3, 4, 8}:
        whole = value.numerator // value.denominator
        rest = value - whole
        return f"{whole} {_format_quantity(rest)}"
    if value.denominator in {2, 3, 4, 8}:
        return f"{value.numerator}/{value.denominator}"
    decimal = (value.numerator / value.denominator)
    text = f"{decimal:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _adjust_rest(rest, quantity):
    if not rest:
        return ""
    stripped = rest.lstrip()
    lead = rest[: len(rest) - len(stripped)]
    parts = stripped.split(None, 1)
    word = parts[0]
    tail = f" {parts[1]}" if len(parts) > 1 else ""
    return f"{lead}{_agree_word(word, quantity)}{tail}"


def _agree_word(word, quantity):
    lower = word.lower()
    plural = quantity > 1
    if lower in _FIXED_UNITS:
        return word
    if lower in _UNIT_FORMS:
        singular, many = _UNIT_FORMS[lower]
        chosen = many if plural else singular
        return _match_case(word, chosen)
    if not word.isalpha():
        return word
    if plural:
        return _plural(word)
    return _singular(word)


def _plural(word):
    lower = word.lower()
    if lower.endswith("s"):
        return word
    if lower.endswith("z"):
        return _match_case(word, lower[:-1] + "ces")
    if lower[-1] in "aeiouáéíóú":
        return word + ("s" if word[-1].islower() else "S")
    return word + ("es" if word[-1].islower() else "ES")


def _singular(word):
    lower = word.lower()
    if lower.endswith("ces") and len(lower) > 3:
        return _match_case(word, lower[:-3] + "z")
    if lower.endswith("s") and len(lower) > 2 and lower[-2] in "aeiouáéíóú":
        return word[:-1]
    return word


def _match_case(original, replacement):
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement
