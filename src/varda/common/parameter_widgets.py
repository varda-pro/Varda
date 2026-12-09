"""Qt widgets for editing parameters (``varda.common.parameter``).

Each widget class is registered for the parameter type it edits; build one
with ``parameterWidget(param)``, or a whole form with ``groupWidget(group)``.
Widgets subscribe to their parameter only while they exist (see
``connectWhileAlive``), so a closed dialog's widgets are never called.
"""

from __future__ import annotations

import inspect
import os
import weakref
from collections.abc import Callable, Iterable, Mapping

from psygnal import SignalInstance
from PyQt6 import sip
from PyQt6.QtCore import QObject, QPoint, QSignalBlocker, Qt
from PyQt6.QtGui import QValidator
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolTip,
    QWidget,
)

from varda.common.entities import Color, VardaRaster
from varda.common.parameter import (
    BoolParameter,
    ColorParameter,
    EnumParameter,
    FilePathParameter,
    FloatParameter,
    ImageParameter,
    IntParameter,
    MultiChoiceParameter,
    Parameter,
    ParameterGroup,
    StringParameter,
    Vec2Parameter,
    parsePositions,
)
from varda.common.ui import (
    FlowLayout,
    FloatSlider,
    HBoxBuilder,
    SliderBuilder,
    VBoxBuilder,
    WrapperWidget,
    notListedLabel,
)
from varda.common.vec2 import Vec2

type WidgetFactory = Callable[..., QWidget]

_factories: dict[type, WidgetFactory] = {}


def widgetFor[F: WidgetFactory](paramType: type[Parameter]) -> Callable[[F], F]:
    """Register a widget class (called with ``(param, parent)``) as the editor
    for ``paramType`` and its subclasses."""

    def register(factory: F) -> F:
        _factories[paramType] = factory
        return factory

    return register


def parameterWidget(param: Parameter, parent: QWidget | None = None) -> QWidget:
    """The editing widget for ``param``."""
    for cls in type(param).__mro__:
        if cls in _factories:
            return _factories[cls](param, parent)
    raise TypeError(f"No widget is registered for {type(param).__name__}")


def formWidget(
    params: Iterable[Parameter | ParameterGroup], parent: QWidget | None = None
) -> QWidget:
    """A labeled form editing ``params``; nested groups are flattened in."""
    return _form({str(i): param for i, param in enumerate(params)}, parent)


def groupWidget(
    group: ParameterGroup, parent: QWidget | None = None, wrapRows: bool = False
) -> QWidget:
    """A labeled form editing every parameter in ``group``. A parameter
    ``enabledWhen`` another of its group's is disabled, label and all,
    until that one is set. With ``wrapRows``, a label goes above its field
    when both don't fit, so the form can get as narrow as its widest label
    or field (for a narrow panel; a dialog sized to its minimum would
    rather keep them side by side)."""
    return _form(group.params, parent, wrapRows)


def _form(
    named: Mapping[str, Parameter | ParameterGroup],
    parent: QWidget | None,
    wrapRows: bool = False,
) -> QWidget:
    formLayout = QFormLayout()
    formLayout.setContentsMargins(0, 0, 0, 0)
    formLayout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
    formLayout.setFieldGrowthPolicy(formLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    if wrapRows:
        formLayout.setRowWrapPolicy(formLayout.RowWrapPolicy.WrapLongRows)
    widget = QWidget(parent)

    def addRows(items: Mapping[str, Parameter | ParameterGroup]) -> None:
        for param in items.values():
            if isinstance(param, ParameterGroup):
                addRows(param.params)
                continue
            label = QLabel(param.name)
            field = parameterWidget(param)
            if param.description is not None:
                label.setToolTip(param.description)
                field.setToolTip(param.description)
            formLayout.addRow(label, field)
            controller = items.get(param.enabledBy or "")
            if isinstance(controller, Parameter):
                _enableWhileSet(controller, (label, field), widget)

    addRows(named)
    widget.setLayout(formLayout)
    return widget


def _enableWhileSet(
    controller: Parameter, widgets: tuple[QWidget, ...], owner: QWidget
) -> None:
    def update(value: object) -> None:
        for widget in widgets:
            widget.setEnabled(bool(value))

    update(controller.get())
    connectWhileAlive(controller.sigParameterChanged, update, owner)


class _SlotWhileAlive(QObject):
    """Calls a slot for ``connectWhileAlive``. A child of the owner, so Qt
    deletes it with the owner, and psygnal (which holds it weakly) then drops
    the connection."""

    def __init__(self, slot: Callable, owner: QObject) -> None:
        super().__init__(owner)
        self._owner = weakref.ref(owner)
        self._target = (
            weakref.WeakMethod(slot) if inspect.ismethod(slot) else lambda: slot
        )

    def call(self, *args) -> None:
        owner, function = self._owner(), self._target()
        # deleted, but its children (this one) not yet torn down
        if owner is None or sip.isdeleted(owner) or function is None:
            return
        function(*args)


def connectWhileAlive(signal: SignalInstance, slot: Callable, owner: QObject) -> None:
    """Connect ``slot`` to a parameter signal for as long as ``owner`` exists.

    Parameters often outlive the widgets showing them; once ``owner`` is
    deleted the connection removes itself instead of calling into it. A bound
    method is held weakly, so the connection never keeps its widget alive.

    Nothing here refers back to ``signal``: a slot holding the signal that
    holds it is a reference cycle, which only the cyclic garbage collector
    frees. Cycles left behind shift when that collector runs, and a collection
    during Qt's event dispatch can free pyqtgraph items Qt is still drawing (a
    segfault in the full test suite)."""
    signal.connect(_SlotWhileAlive(slot, owner).call)


def paramLayoutDefault() -> HBoxBuilder:
    return HBoxBuilder(
        alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, margins=0
    )


ENTER_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)


def _keepTyped(
    verdict: tuple[QValidator.State, str, int], text: str, pos: int
) -> tuple[QValidator.State, str, int]:
    """Qt's verdict on text typed in a spin box, except that text it can't
    read stays as typed (Qt dropped the rejected keystroke and kept the
    rest, so "-1" became 1 and "1e309" 1309); ``finishTyping`` refuses it."""
    if verdict[0] == QValidator.State.Invalid:
        return QValidator.State.Intermediate, text, pos
    return verdict


def _typed(box: QSpinBox | QDoubleSpinBox) -> tuple[str, str]:
    """The box's text, and what was typed in it (without prefix, suffix)."""
    edit = box.lineEdit()
    text = edit.text() if edit is not None else ""
    return text, text.removeprefix(box.prefix()).removesuffix(box.suffix()).strip()


def _refuse(box: QAbstractSpinBox, typed: str, why: str) -> str:
    """Say (in a tool tip under the box) why ``typed`` was refused; returns
    the message, "" for an emptied box (its value simply comes back)."""
    if not typed:
        return ""
    refusal = f"“{typed}” {why}"
    QToolTip.showText(box.mapToGlobal(QPoint(0, box.height())), refusal, box)
    return refusal


class NumberSpinBox(QSpinBox):
    """A whole-number box that takes only a value typed in full. A value
    is taken when typing ends (Return, or leaving the box), never partway
    (not 1, 13, 130 on the way to 1309); text that isn't a whole number in
    range stays as typed until then, and is then refused whole: the box
    keeps its value and says why (``refusal``). The arrows and the wheel
    step as usual."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setKeyboardTracking(False)
        self.refusal = ""  # why the last text typed was refused ("" if taken)

    def validate(self, input: str | None, pos: int) -> tuple:
        return _keepTyped(super().validate(input, pos), input or "", pos)

    def finishTyping(self) -> bool:
        """Take the text typed, or refuse it; False when refused."""
        text, typed = _typed(self)
        self.refusal = ""
        if QSpinBox.validate(self, text, 0)[0] != QValidator.State.Acceptable:
            self.setValue(self.value())  # shows the value it kept
            show = self.textFromValue
            self.refusal = _refuse(
                self,
                typed,
                f"isn't a whole number from {show(self.minimum())} to "
                f"{show(self.maximum())}; kept {show(self.value())}{self.suffix()}.",
            )
        return not self.refusal

    def focusOutEvent(self, e) -> None:
        self.finishTyping()
        super().focusOutEvent(e)

    def keyPressEvent(self, e) -> None:
        if e is not None and e.key() in ENTER_KEYS and not self.finishTyping():
            e.accept()  # refused: not on to the dialog's default button (Run)
            return
        super().keyPressEvent(e)


class NumberDoubleSpinBox(QDoubleSpinBox):
    """``NumberSpinBox`` for decimal numbers: text that isn't a number in
    range with at most ``decimals()`` decimals is refused whole."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setKeyboardTracking(False)
        self.refusal = ""

    def validate(self, input: str | None, pos: int) -> tuple:
        return _keepTyped(super().validate(input, pos), input or "", pos)

    def finishTyping(self) -> bool:
        text, typed = _typed(self)
        self.refusal = ""
        if QDoubleSpinBox.validate(self, text, 0)[0] != QValidator.State.Acceptable:
            self.setValue(self.value())
            show = self.textFromValue
            self.refusal = _refuse(
                self,
                typed,
                f"isn't a number from {show(self.minimum())} to "
                f"{show(self.maximum())} with at most {self.decimals()} "
                f"decimals; kept {show(self.value())}{self.suffix()}.",
            )
        return not self.refusal

    def focusOutEvent(self, e) -> None:
        self.finishTyping()
        super().focusOutEvent(e)

    def keyPressEvent(self, e) -> None:
        if e is not None and e.key() in ENTER_KEYS and not self.finishTyping():
            e.accept()
            return
        super().keyPressEvent(e)


@widgetFor(IntParameter)
class IntParameterWidget(QWidget):
    def __init__(self, param: IntParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.spinBox = NumberSpinBox(self)
        self.spinBox.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        # as wide as its range needs (0: from its hint)
        self.spinBox.setMinimumSize(0, 30)
        self.spinBox.setRange(
            *(param.range if param.range is not None else (-100000, 100000))
        )
        self.spinBox.setValue(param.get())
        self.spinBox.setSingleStep(param.step)
        self.spinBox.valueChanged.connect(self.valueChanged)
        self.unitLabel = QLabel(param.units) if param.units is not None else None
        if param.range is not None:
            self.slider = (
                SliderBuilder()
                .orientation(Qt.Orientation.Horizontal)
                .range(param.range)
                .default(param.get())
                .binding(self.valueChanged)
                .build()
            )
            self.slider.setSingleStep(param.step)
        else:
            self.slider = None
        self.setLayout(
            paramLayoutDefault()
            .withWidget(self.spinBox)
            .withWidget(self.unitLabel)
            .withWidget(self.slider)
        )
        connectWhileAlive(param.sigRangeChanged, self.onRangeChanged, self)
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def onRangeChanged(self, range: tuple[int, int]) -> None:
        with QSignalBlocker(self.spinBox):
            self.spinBox.setRange(*range)
            self.spinBox.setValue(self.param.get())
        if self.slider is not None:
            with QSignalBlocker(self.slider):
                self.slider.setRange(*range)
                self.slider.setValue(self.param.get())

    def valueChanged(self, value: int) -> None:
        self.onParamChanged(value)
        self.param.set(value)

    def onParamChanged(self, value: int) -> None:
        if self.spinBox.value() != value:
            with QSignalBlocker(self.spinBox):
                self.spinBox.setValue(value)
        if self.slider is not None and self.slider.value() != value:
            with QSignalBlocker(self.slider):
                self.slider.setValue(value)


@widgetFor(FloatParameter)
class FloatParameterWidget(QWidget):
    def __init__(self, param: FloatParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        paramLayout = paramLayoutDefault()

        self.spinBox = NumberDoubleSpinBox(self)
        # decimals first: the spin box rounds its range and value to them
        if param.decimals is not None:
            self.spinBox.setDecimals(param.decimals)
        if param.range is not None:
            self.spinBox.setRange(param.range[0], param.range[1])
        else:
            self.spinBox.setRange(-100000.0, 100000.0)
        if param.step is not None:
            self.spinBox.setSingleStep(param.step)
        self.spinBox.setValue(param.get())
        self.spinBox.valueChanged.connect(self.param.set)
        paramLayout.addWidget(self.spinBox)

        if param.units is not None:
            paramLayout.addWidget(QLabel(param.units))

        if param.range is not None and param.showSlider:
            self.slider = FloatSlider(parent=self)
            self.slider.setOrientation(Qt.Orientation.Horizontal)
            self.slider.setRange(param.range[0], param.range[1])
            self.slider.setValue(param.get())
            self.slider.sigFloatValueChanged.connect(self.param.set)
            paramLayout.addWidget(self.slider)
        else:
            self.slider = None
        self.setLayout(paramLayout)
        # setting the parameter calls onParamChanged, which syncs both controls
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def onParamChanged(self, value: float) -> None:
        if self.spinBox.value() != value:
            with QSignalBlocker(self.spinBox):
                self.spinBox.setValue(value)
        if self.slider is not None and self.slider.value() != value:
            with QSignalBlocker(self.slider):
                self.slider.setValue(value)


@widgetFor(Vec2Parameter)
class Vec2ParameterWidget(QWidget):
    def __init__(self, param: Vec2Parameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.xSpinBox = self._makeSpinBox(param.range[0], param.get().x)
        self.xSpinBox.valueChanged.connect(self.onXChanged)
        self.ySpinBox = self._makeSpinBox(param.range[1], param.get().y)
        self.ySpinBox.valueChanged.connect(self.onYChanged)
        # Each value with its name; in a narrow panel the second wraps below
        pairs = [
            WrapperWidget(
                paramLayoutDefault().withWidget(QLabel(name)).withWidget(spinBox)
            )
            for name, spinBox in zip(param.valueNames, (self.xSpinBox, self.ySpinBox))
        ]
        self.setLayout(FlowLayout().withWidget(pairs[0]).withWidget(pairs[1]))
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def _makeSpinBox(self, range: Vec2, value: float) -> NumberDoubleSpinBox:
        spinBox = NumberDoubleSpinBox(self)
        # decimals first: the spin box rounds its range and value to them
        if self.param.decimals is not None:
            spinBox.setDecimals(self.param.decimals)
        spinBox.setRange(range.x, range.y)
        if self.param.step is not None:
            spinBox.setSingleStep(self.param.step)
        spinBox.setSuffix(self.param.suffix)
        spinBox.setValue(value)
        return spinBox

    def onXChanged(self, value: float) -> None:
        vec = self.param.get()
        vec.x = value
        self.param.set(vec)

    def onYChanged(self, value: float) -> None:
        vec = self.param.get()
        vec.y = value
        self.param.set(vec)

    def onParamChanged(self, value: Vec2) -> None:
        if self.xSpinBox.value() != value.x:
            with QSignalBlocker(self.xSpinBox):
                self.xSpinBox.setValue(value.x)
        if self.ySpinBox.value() != value.y:
            with QSignalBlocker(self.ySpinBox):
                self.ySpinBox.setValue(value.y)


@widgetFor(StringParameter)
class StringParameterWidget(QWidget):
    def __init__(self, param: StringParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.lineEdit = QLineEdit(self)
        self.lineEdit.setText(param.get())
        self.lineEdit.textChanged.connect(self.param.set)
        self.setLayout(paramLayoutDefault().withWidget(self.lineEdit))
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def onParamChanged(self, text: str) -> None:
        if self.lineEdit.text() != text:
            with QSignalBlocker(self.lineEdit):
                self.lineEdit.setText(text)


@widgetFor(FilePathParameter)
class FilePathParameterWidget(QWidget):
    """The path (typed, taken when editing finishes, or cleared with the
    field's clear button) and Browse…, which opens in the parameter's
    ``startFolder``."""

    def __init__(self, param: FilePathParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.lineEdit = QLineEdit(self)
        self.lineEdit.setText(param.get())
        self.lineEdit.setPlaceholderText(param.placeholder)
        self.lineEdit.setClearButtonEnabled(True)
        self.lineEdit.setToolTip(param.get())  # long paths show only a part
        self.lineEdit.editingFinished.connect(
            lambda: self._take(self.lineEdit.text().strip())
        )
        self.lineEdit.textChanged.connect(self._onTextChanged)
        self.browseButton = QPushButton("Browse…", self)
        self.browseButton.clicked.connect(self._browse)
        # the path takes the form's width (long CRISM paths)
        self.setLayout(
            HBoxBuilder(margins=0)
            .withWidget(self.lineEdit, 1)
            .withWidget(self.browseButton)
        )
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def _onTextChanged(self, text: str) -> None:
        if not text:  # cleared
            self._take("")

    def _take(self, path: str) -> None:
        if path != self.param.get():
            self.param.set(path)

    def _browse(self) -> None:
        current = self.param.get()
        start = os.path.dirname(current) if current else self.param.startFolder
        path, _ = QFileDialog.getOpenFileName(
            self, self.param.name, start, self.param.fileFilter
        )
        if path:
            self._take(path)

    def onParamChanged(self, path: str) -> None:
        self.lineEdit.setToolTip(path)
        if self.lineEdit.text() != path:
            with QSignalBlocker(self.lineEdit):
                self.lineEdit.setText(path)


@widgetFor(BoolParameter)
class BoolParameterWidget(QWidget):
    def __init__(self, param: BoolParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.checkBox = QCheckBox(self)
        self.checkBox.setChecked(param.get())
        self.checkBox.checkStateChanged.connect(self.stateChanged)
        self.setLayout(paramLayoutDefault().withWidget(self.checkBox))
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def stateChanged(self, state: Qt.CheckState) -> None:
        self.param.set(state == Qt.CheckState.Checked)

    def onParamChanged(self, isChecked: bool) -> None:
        with QSignalBlocker(self.checkBox):
            self.checkBox.setChecked(isChecked)


@widgetFor(EnumParameter)
class EnumParameterWidget(QWidget):
    def __init__(self, param: EnumParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.comboBox = QComboBox(self)
        self.comboBox.addItems(param.enumNames)
        self.refreshComboBox()
        self.comboBox.currentIndexChanged.connect(self.enumSelectionChanged)
        self.setLayout(paramLayoutDefault().withWidget(self.comboBox))
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def enumSelectionChanged(self, index: int) -> None:
        self.param.set(list(self.param.enumType)[index])

    def refreshComboBox(self) -> None:
        self.comboBox.setCurrentIndex(list(self.param.enumType).index(self.param.value))

    def onParamChanged(self, _value) -> None:
        with QSignalBlocker(self.comboBox):
            self.refreshComboBox()


@widgetFor(MultiChoiceParameter)
class MultiChoiceParameterWidget(QWidget):
    """A checkable list of the choices with All / None buttons."""

    LIST_HEIGHT = 180

    def __init__(self, param: MultiChoiceParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param

        self.listWidget = QListWidget(self)
        self.listWidget.setMaximumHeight(self.LIST_HEIGHT)
        self.allButton = QPushButton("All", self)
        self.noneButton = QPushButton("None", self)
        self._rebuild()

        # Select by position: "2-15, 22" (1-based, matching the list order)
        self.rangeEdit = QLineEdit(self)
        self.rangeEdit.setPlaceholderText("e.g. 3-19, 22")
        self.rangeEdit.setToolTip(
            "Select entries by their position in the list, e.g. 3-19, 22"
        )
        self.rangeButton = QPushButton("Select", self)

        self.listWidget.itemChanged.connect(self._itemChanged)
        self.allButton.clicked.connect(param.selectAll)
        self.noneButton.clicked.connect(param.selectNone)
        self.rangeButton.clicked.connect(self._selectRange)
        self.rangeEdit.returnPressed.connect(self._selectRange)
        connectWhileAlive(param.sigChoicesChanged, self.onChoicesChanged, self)
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

        self.setLayout(
            VBoxBuilder(margins=0)
            .withWidget(self.listWidget)
            .withLayout(
                HBoxBuilder(margins=0)
                .withWidget(self.allButton)
                .withWidget(self.noneButton)
                .withWidget(self.rangeEdit)
                .withWidget(self.rangeButton)
            )
        )

    def onChoicesChanged(self, _choices: list[str]) -> None:
        self._rebuild()

    def _selectRange(self) -> None:
        positions = parsePositions(self.rangeEdit.text(), len(self.param.choices))
        self.param.set([self.param.choices[i] for i in positions])

    def _rebuild(self) -> None:
        selected = set(self.param.get())
        with QSignalBlocker(self.listWidget):
            self.listWidget.clear()
            for choice in self.param.choices:
                item = QListWidgetItem(choice)
                item.setToolTip(self.param.tooltips.get(choice, ""))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(_checkState(choice in selected))
                self.listWidget.addItem(item)

    def _items(self) -> list[QListWidgetItem]:
        return [
            item
            for i in range(self.listWidget.count())
            if (item := self.listWidget.item(i)) is not None
        ]

    def _itemChanged(self, _item: QListWidgetItem) -> None:
        self.param.set(
            [
                item.text()
                for item in self._items()
                if item.checkState() == Qt.CheckState.Checked
            ]
        )

    def onParamChanged(self, value: list[str]) -> None:
        selected = set(value)
        with QSignalBlocker(self.listWidget):
            for item in self._items():
                item.setCheckState(_checkState(item.text() in selected))


def _checkState(checked: bool) -> Qt.CheckState:
    return Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked


@widgetFor(ColorParameter)
class ColorParameterWidget(QWidget):
    def __init__(self, param: ColorParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        self.colorButton = QPushButton(self)
        self.colorButton.setFixedSize(40, 40)
        self.updateColorDisplay()
        self.colorButton.clicked.connect(self.openColorDialog)
        self.setLayout(paramLayoutDefault().withWidget(self.colorButton))
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def updateColorDisplay(self) -> None:
        self.colorButton.setStyleSheet(
            f"background-color: {self.param.get().toQColor().name()}; "
            "border: 1px solid #000000; border-radius: 4px;"
        )

    def onParamChanged(self, _color: Color) -> None:
        self.updateColorDisplay()

    def openColorDialog(self) -> None:
        color = QColorDialog.getColor(self.param.get().toQColor(), self, "Select Color")
        if color.isValid():
            self.param.set(Color.fromQColor(color))


@widgetFor(ImageParameter)
class ImageParameterWidget(QWidget):
    def __init__(self, param: ImageParameter, parent: QWidget | None = None):
        super().__init__(parent)
        self.param = param
        images = list(param.imageProvider())
        assert images or param.optional, (
            "Image Parameter requires at least 1 available image!"
        )
        # an optional parameter's first choice is None
        self.imageList: list[VardaRaster | None] = (
            [None, *images] if param.optional else list(images)
        )
        self.comboBox = QComboBox(self)
        self.comboBox.addItems(
            [
                param.noneLabel if image is None else image.name
                for image in self.imageList
            ]
        )
        # Show the parameter's current value (it may have been set before
        # the widget existed) before wiring user changes back to it.
        self._showValue(param.get())
        self.comboBox.currentIndexChanged.connect(self.imageSelectionChanged)
        # the images left out of the dropdown, and why
        self.notListed = notListedLabel(param.explain(), self)
        self.setLayout(
            VBoxBuilder(margins=0)
            .withLayout(paramLayoutDefault().withWidget(self.comboBox))
            .withWidget(self.notListed)
        )
        connectWhileAlive(param.sigParameterChanged, self.onParamChanged, self)

    def imageSelectionChanged(self, index: int) -> None:
        self.param.setOrClear(self.imageList[index])

    def onParamChanged(self, value: VardaRaster | None) -> None:
        with QSignalBlocker(self.comboBox):
            self._showValue(value)

    def _showValue(self, value: VardaRaster | None) -> None:
        # identity, not equality: two rasters are distinct choices even if equal
        index = next(
            (i for i, image in enumerate(self.imageList) if image is value), -1
        )
        if index >= 0 and index != self.comboBox.currentIndex():
            self.comboBox.setCurrentIndex(index)
