"""Reads the specs of a pair out of its title and description.

A description is prose followed by a spec list ("Protección UV ... Medidas: ... Forma: ..."). The
two can disagree on the shape; the spec list wins and the prose shapes are kept apart.
"""

import html
import re
from dataclasses import dataclass, field
from enum import StrEnum

# Raise it when the rules below change: opening the database then reparses the stored texts.
PARSER_VERSION = 3


class Shape(StrEnum):
    AVIADOR = "aviador"
    CAT_EYE = "cat-eye"
    CUADRADA = "cuadrada"
    ENVOLVENTE = "envolvente"
    GEOMETRICA = "geométrica"
    OVALADA = "ovalada"
    OVERSIZED = "oversized"
    PANTALLA = "pantalla"
    RECTANGULAR = "rectangular"
    REDONDA = "redonda"


@dataclass(frozen=True, slots=True)
class Size:
    width_mm: int | None = None
    height_mm: int | None = None
    temple_mm: int | None = None


@dataclass(frozen=True, slots=True)
class Specs:
    model: str
    name_colour: str  # the colour words of the name, which can disagree with the text
    shape: Shape | None
    shape_text: str | None  # what the spec list says, whether or not it is a known shape
    prose_shapes: list[Shape]
    polarized: bool | None  # None: not stated
    lens_category: int | None
    lens_colour: str | None
    frame_colour: str | None
    sizes: dict[str | None, Size] = field(default_factory=dict)  # by size label; None: only one

    def size_for(self, label: str | None) -> Size:
        """The measures of one variant. Two sizes are never guessed apart by their order."""
        if label in self.sizes:
            return self.sizes[label]
        return self.sizes.get(None, Size())


_SHAPE_WORDS = {
    Shape.AVIADOR: r"aviador",
    Shape.CAT_EYE: r"cat[ -]?eye",
    Shape.RECTANGULAR: r"rectangular",
    Shape.CUADRADA: r"cuadrad[ao]",
    Shape.ENVOLVENTE: r"envolvente",
    Shape.GEOMETRICA: r"geom[eé]tric[ao]",
    Shape.OVALADA: r"ovalad[ao]",
    Shape.OVERSIZED: r"oversized?",
    Shape.PANTALLA: r"pantalla",
    Shape.REDONDA: r"redond[ao]s?\b",
}

_TITLE_PREFIX = re.compile(r"lentes de sol\W*", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[\ufeff\s]+")
_SPEC_LIST = re.compile(r"protecci[oó]n\W*uv|\b(?:lente|material|medidas|forma)\s*:", re.IGNORECASE)
_NEXT_FIELD = (
    r"\s*\.?\s*(?=color|dise[ñn]o|material|medidas|\bforma|protecci|lente\s*:|estilo|\.|\*|$)"
)
# The colon is optional: some texts say "FormaCuadrada".
_SHAPE_FIELD = re.compile(rf"\bforma\s*:?\s*(.{{1,40}}?){_NEXT_FIELD}", re.IGNORECASE)
_LENS_COLOUR = re.compile(
    r"color(?:es)? del?(?: las?| los)? (?:lentes?|cristal(?:es)?)"
    rf"\s*:?\s*(.{{1,40}}?){_NEXT_FIELD}",
    re.IGNORECASE,
)
_FRAME_COLOUR = re.compile(
    rf"color(?:es)? del?(?: la)? (?:armaz[oó]n|montura|marco)\s*:?\s*(.{{1,40}}?){_NEXT_FIELD}",
    re.IGNORECASE,
)
_CATEGORY = re.compile(r"categor[ií]a\W*(\d)", re.IGNORECASE)
_POLARIZED = re.compile(r"polarizad", re.IGNORECASE)
_NOT_POLARIZED = re.compile(r"\b(?:no|sin)\b[^.]{0,20}polariza", re.IGNORECASE)
_SIZE_LABEL = re.compile(r"\b([A-Z]{1,3})\s*[-:]\s*(?=(?i:ancho|frontal))")
# The whole number or nothing: "11O mm", with a letter O, is unknown rather than 11.
_MILLIMETRES = r"\W{0,5}(\d{2,3})(?=\s*mm|(?![.,]\d)\W|$)"
_WIDTH = re.compile(rf"\b(?:ancho|frontal){_MILLIMETRES}", re.IGNORECASE)
_HEIGHT = re.compile(rf"\b(?:altura|alto){_MILLIMETRES}", re.IGNORECASE)
_TEMPLE = re.compile(rf"\b(?:patillas?|profundidad){_MILLIMETRES}", re.IGNORECASE)
_MEASURE_STARTS = [
    re.compile(rf"\b(?:{names})\W{{0,5}}\d", re.IGNORECASE)
    for names in ("ancho|frontal", "altura|alto", "patillas?|profundidad")
]


def parse_specs(title: str, description: str) -> Specs:
    text = _SPACE.sub(" ", html.unescape(_TAG.sub(" ", description))).strip()
    start = _SPEC_LIST.search(text)
    split_at = start.start() if start else len(text)
    prose, spec_list = text[:split_at], text[split_at:]
    model, _, name_colour = _TITLE_PREFIX.sub("", title, count=1).strip().partition(" ")
    shape_text = _first(_SHAPE_FIELD, spec_list)
    category = _first(_CATEGORY, spec_list)
    return Specs(
        model=model,
        name_colour=name_colour.strip(),
        shape=next(iter(_shapes(shape_text or "")), None),
        shape_text=shape_text,
        prose_shapes=_shapes(prose),
        polarized=_polarized(text),
        lens_category=int(category) if category else None,
        lens_colour=_first(_LENS_COLOUR, spec_list),
        frame_colour=_first(_FRAME_COLOUR, spec_list),
        sizes=_sizes(spec_list),
    )


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match[1].strip() if match else None


def _shapes(text: str) -> list[Shape]:
    return [shape for shape, words in _SHAPE_WORDS.items() if re.search(words, text, re.IGNORECASE)]


def _polarized(text: str) -> bool | None:
    if _NOT_POLARIZED.search(text):
        return False
    return True if _POLARIZED.search(text) else None


def _sizes(spec_list: str) -> dict[str | None, Size]:
    labels = list(_SIZE_LABEL.finditer(spec_list))
    if not labels:
        return {None: _size(spec_list)}
    ends = [label.start() for label in labels[1:]] + [len(spec_list)]
    return {
        label[1]: _size(spec_list[label.end() : end])
        for label, end in zip(labels, ends, strict=True)
    }


def _size(text: str) -> Size:
    if any(len(start.findall(text)) > 1 for start in _MEASURE_STARTS):
        return Size()  # two sizes that no label tells apart
    width, height, temple = (_first(p, text) for p in (_WIDTH, _HEIGHT, _TEMPLE))
    return Size(
        int(width) if width else None,
        int(height) if height else None,
        int(temple) if temple else None,
    )
