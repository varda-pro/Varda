"""Clear Plot takes every curve off a plot (ROI Plots had no way to)."""

import numpy as np
import pytest

from varda.plotting.pixel_spectra_plot import PixelSpectraPlotWidget
from varda.plotting.plot import VardaPlotWidget


@pytest.fixture
def widget(qtbot):
    widget = VardaPlotWidget()
    qtbot.addWidget(widget)
    return widget


def _twoCurves(widget):
    x = np.linspace(1000.0, 2500.0, 16)
    return widget.plot(x, x * 1e-4, name="a"), widget.plot(x, x * 2e-4, name="b")


def test_the_clear_plot_button_removes_every_curve(widget):
    a, _ = _twoCurves(widget)
    widget.selectPlot(a)
    assert widget.clearButton.isEnabled()
    widget.clearButton.click()
    assert widget.plots == []
    assert widget.selectedCurve is None
    assert widget.legend.items == []


def test_the_button_is_off_while_the_plot_is_empty(widget):
    assert not widget.clearButton.isEnabled()
    a, b = _twoCurves(widget)
    assert widget.clearButton.isEnabled()
    widget.removePlot(a)
    widget.removePlot(b)
    assert not widget.clearButton.isEnabled()


def test_clearing_a_pixel_plot_forgets_its_pixel_spectra(qtbot):
    widget = PixelSpectraPlotWidget()
    qtbot.addWidget(widget)
    _twoCurves(widget)
    widget.pixelCurves.extend(widget.plots)  # as if plotted from pixels
    widget.clearPlots()
    assert widget.pixelCurves == []
