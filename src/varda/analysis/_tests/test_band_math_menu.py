"""Band Math sits with Image Arithmetic under Processing → Image Math (it was
under Spectral Parameters, where someone making a band ratio didn't look),
and Image Arithmetic points to it."""

from varda.analysis.band_math import BandMathAnalysis
from varda.analysis.image_math import CATEGORY, ImageArithmeticAnalysis
from varda.analysis.registry import ANALYSES


def test_band_math_is_the_first_image_math_entry():
    assert BandMathAnalysis.category == CATEGORY == "Image Math"
    imageMath = [a for a in ANALYSES if a.category == CATEGORY]
    assert imageMath[:2] == [BandMathAnalysis, ImageArithmeticAnalysis]


def test_image_arithmetic_points_to_band_math_for_band_ratios():
    assert "Band Math" in ImageArithmeticAnalysis.description
    assert "ratio" in ImageArithmeticAnalysis.description
