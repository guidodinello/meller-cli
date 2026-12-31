import pytest

from meller.specs import Shape, Size, parse_specs

TITLE = "Lentes de Sol - Zurvo Tigris Olive"


def specs(description: str, title: str = TITLE):
    return parse_specs(title, description)


@pytest.mark.parametrize(
    "description",
    [
        (
            "Un modelo. Protección UV: 400 - Categoría 3 Lente: Tac polarizado Material: Acetato "
            "Medidas: Ancho: 145mm, altura: 44mm, profundidad: 150mm Forma: Cuadrado "
            "Color del lente: Gris Oscuro Color del armazón: Carey"
        ),
        (
            "Un modelo. Protección UVUV400 - Categoría 3 Lente: TAC polarizada Material: Acetato "
            "Medidas - Frontal: 145 mm, Alto: 44 mm, Patillas: 150 mm. FormaCuadrada "
            "Color de la lente: Gris Oscuro Color de la montura: Carey DiseñoCómodo"
        ),
        (
            "UN MODELO. PROTECCION UVUV400 - CATEGORÍA 3 LENTE: TAC POLARIZADA MATERIAL: ACETATO "
            "MEDIDAS - Frontal: 145 mm, Alto: 44 mm, Patillas: 150 mm. FORMA: Cuadrada "
            "COLOR DE LA LENTE: Gris Oscuro COLOR DE LA MONTURA: Carey DISEÑO: Cómodo"
        ),
    ],
    ids=["ancho-armazon", "frontal-montura-no-colon", "upper-case"],
)
def test_every_layout_gives_the_same_specs(description):
    parsed = specs(description)
    assert parsed.size_for(None) == Size(145, 44, 150)
    assert parsed.shape is Shape.CUADRADA
    assert (parsed.polarized, parsed.lens_category) == (True, 3)
    assert (parsed.lens_colour, parsed.frame_colour) == ("Gris Oscuro", "Carey")


def test_the_name_and_the_text_keep_their_own_colours():
    parsed = specs("Protección UV: 400 Color del lente: Gris Color del armazón: Carey")
    assert (parsed.model, parsed.name_colour) == ("Zurvo", "Tigris Olive")
    assert parsed.lens_colour == "Gris"


def test_the_spec_list_shape_wins_and_the_prose_shape_is_kept():
    parsed = specs("Una forma rectangular clásica. Protección UV: 400 Forma: Cuadrado Color: x")
    assert parsed.shape is Shape.CUADRADA
    assert parsed.prose_shapes == [Shape.RECTANGULAR]


def test_a_shape_outside_the_list_is_unknown_and_keeps_its_words():
    parsed = specs("Su forma aporta estilo. Protección UV: 400 Forma: Trapezoidal Color: x")
    assert (parsed.shape, parsed.shape_text) == (None, "Trapezoidal")


def test_a_shape_named_only_in_the_prose_does_not_become_the_shape():
    parsed = specs("Un diseño redondo. Protección UV: 400 Color de la lente: Verde")
    assert (parsed.shape, parsed.shape_text) == (None, None)
    assert parsed.prose_shapes == [Shape.REDONDA]


@pytest.mark.parametrize(
    ("words", "shape"),
    [("3D Semi Cuadrados", Shape.CUADRADA), ("Cateye", Shape.CAT_EYE), ("Cat eye", Shape.CAT_EYE)],
)
def test_spelling_variants_map_to_a_known_shape(words, shape):
    assert specs(f"Protección UV: 400 Forma: {words} Color de la lente: Verde").shape is shape


@pytest.mark.parametrize(
    ("lens", "polarized"),
    [("TAC polarizada", True), ("Nylon, no polarizada", False), ("Nylon", None)],
)
def test_polarized_is_yes_no_or_not_stated(lens, polarized):
    assert specs(f"Protección UV: 400 Lente: {lens} Material: Metal").polarized is polarized


def test_two_sizes_are_told_apart_by_label():
    parsed = specs(
        "Protección UV: 400 Medidas: TALLE S: Ancho: 136mm, altura: 42mm, profundidad: 142mm "
        "TALLE L: Frontal: 141 mm, Alto: 46 mm, Patillas: 145 mm Forma: Ovalada"
    )
    assert parsed.size_for("L") == Size(141, 46, 145)
    assert parsed.size_for("S") == Size(136, 42, 142)
    assert parsed.size_for("M") == Size()  # never guessed


def test_missing_measures_are_unknown():
    assert specs("Protección UV: 400 Forma: Ovalada").size_for(None) == Size()


@pytest.mark.parametrize("number", ["11O mm", "1450 mm", "14.5 mm", "145cm"])
@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Frontal", Size(None, 44, 150)),
        ("Alto", Size(145, None, 150)),
        ("Patillas", Size(145, 44, None)),
    ],
)
def test_a_number_glued_to_something_else_is_unknown_not_cut(number, label, expected):
    measures = {"Frontal": "145 mm", "Alto": "44mm", "Patillas": "150"} | {label: number}
    text = ", ".join(f"{name}: {value}" for name, value in measures.items())
    assert specs(f"Protección UV: 400 Medidas: {text}. Forma: Ovalada").size_for(None) == expected


@pytest.mark.parametrize("first_width", ["136mm", "13Omm"])
def test_two_sets_of_measures_without_labels_are_unknown(first_width):
    parsed = specs(
        f"Protección UV: 400 Medidas: Ancho: {first_width}, altura: 42mm "
        "Ancho: 141mm, altura: 46mm, Patillas: 145 mm Forma: Ovalada"
    )
    assert parsed.size_for("S") == parsed.size_for("L") == Size()
