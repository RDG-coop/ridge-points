"""Qt widgets for the RidgePoints panel: option forms drawn from points_core.panel's description.

Copied from Ridge's qgis/ridge_qgis/panel_qt.py (its form parts: OneLine, options_form, choice_box and
their helpers), so both plugins' panels look alike; the two may differ (Fen 261220). The changes: it
reads points_core.panel, logs to QGIS's message log, and (Fen 261213) lays every form out the same way:
the labels in one column on the left, left-aligned, the inputs to their right with their left edges in one
line across the whole panel (align_columns), and a field's note on its own line under its input.
"""

from __future__ import annotations

from functools import partial

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class ridge_log:  # noqa: N801 (the name Ridge's code uses)
    """Caught errors go to QGIS's message log (Ridge has its own log module)."""

    @staticmethod
    def caught(error, where=""):
        try:
            from qgis.core import Qgis, QgsMessageLog

            QgsMessageLog.logMessage(f"{where}: {error}", "RidgePoints", Qgis.MessageLevel.Warning)
        except Exception:  # noqa: S110 (logging must never fail the caller)
            pass


LABEL_COLUMN = 175  # where the inputs start, in pixels from the panel's left edge (Fen 261213: "a clear column")
LABEL_PROPERTY = "ridge_form_label"


def form_layout(parent=None):
    """A form: labels on the left, left-aligned; the inputs to their right, widening with the panel."""
    form = QFormLayout(parent) if parent is not None else QFormLayout()
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(6)
    form.setVerticalSpacing(4)
    return form


def form_label(text, tip=""):
    """A label in the left column (wraps when long; its width is set by align_columns)."""
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setToolTip(tip)
    lab.setProperty(LABEL_PROPERTY, True)
    lab.setFixedWidth(LABEL_COLUMN - 20)
    return lab


def note_label(text, tip=""):
    """A short note under an input (Fen 261213: "the extra info ... aligned just under the inputs")."""
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setToolTip(tip or text)
    lab.setStyleSheet("color: palette(mid);")
    lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    lab.setMinimumWidth(10)
    return lab


def add_row(form, label, widget, note="", tip=""):
    """A row of a form: label | input, and the note (a text or a label) under the input. Returns the note."""
    form.addRow(form_label(label, tip), widget)
    if not note:
        return None
    lab = note if isinstance(note, QLabel) else note_label(note)
    form.addRow(form_label(""), lab)
    return lab


def align_columns(root):
    """Every form label under root as wide as it takes for its input to start LABEL_COLUMN pixels from
    root's left edge, however deep in carets its form is. Called after drawing and when a caret opens."""
    from qgis.PyQt.QtCore import QPoint

    for lab in root.findChildren(QLabel):
        if not lab.property(LABEL_PROPERTY) or lab.parentWidget() is None:
            continue
        x = lab.parentWidget().mapTo(root, QPoint(lab.geometry().x(), 0)).x()
        if lab.parentWidget().isVisible():
            lab.setFixedWidth(max(60, LABEL_COLUMN - x - 6))


def small_button(text, slot, tip="", height=None):
    """A compact button (the height of a dropdown when given)."""
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    if height:
        b.setFixedHeight(height)
    b.clicked.connect(slot)
    return b


def theme_icon(name):
    """A QGIS theme icon (the ones QGIS's own lists use), or None outside QGIS."""
    try:
        from qgis.core import QgsApplication

        icon = QgsApplication.getThemeIcon(name)
        return icon if not icon.isNull() else None
    except Exception as ridge_error:
        ridge_log.caught(ridge_error, "panel_qt.theme_icon")
        return None


class OneLine(QLabel):
    """An info line (Fen's principle 14, 0.8.7): one line, never wrapped; when the text is longer
    than the panel is wide it ends in "…", and the whole text is in the hover text (with any
    extra detail given)."""

    def __init__(self, text="", detail="", parent=None):
        super().__init__(parent)
        self._full, self._detail = "", detail
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(10)
        self.setText(text)

    def setText(self, text, detail=None):  # noqa: N802 (Qt's name)
        self._full = str(text or "")
        if detail is not None:
            self._detail = detail
        self.setToolTip("\n\n".join(t for t in (self._full, self._detail) if t))
        self._elide()

    def text(self):
        return self._full

    def setWordWrap(self, on):  # noqa: N802 -- never wraps (kept so older calls do no harm)
        super().setWordWrap(False)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        plain = self._full.replace("\n", "  ")
        w = max(10, self.width() - 4)
        super().setText(self.fontMetrics().elidedText(plain, Qt.TextElideMode.ElideRight, w))


def _later(call, *_signal):
    """call once the current click is over (an action that redraws the form it was clicked in)."""
    from qgis.PyQt.QtCore import QTimer

    QTimer.singleShot(0, call)


def options_form(view, set_value, act=None, keep_last=False) -> QWidget:
    """A form for panel.OptionsView: fields (spin boxes, checkboxes; grouped fields in a
    collapsed QGIS group box such as "Advanced (TIN)"), then info lines. The Advanced sections
    come last; with keep_last the caller places them (in .last), below its buttons and lists."""
    from qgis.gui import QgsCollapsibleGroupBox
    from qgis.PyQt.QtCore import QTimer

    from .points_core import panel

    outer = QWidget()
    ol = QVBoxLayout(outer)
    ol.setContentsMargins(0, 0, 0, 0)
    outer.last = []  # the Advanced sections, drawn last (panel.drawn_last)
    widgets, rows, boxes = {}, {}, {}
    outer.widgets = widgets  # (a value changed from elsewhere is shown: Leave out doubled passes, 261221)

    def text_line(lines):
        text, hover = panel.one_line(lines)  # one line, the rest on hover (principle 14; Fen 0.9.0)
        if text:
            w = OneLine(text)
            w.setToolTip(hover)
            ol.addWidget(w)

    text_line(getattr(view, "summary", []))  # above the fields (a TIN's inputs, RDG request 0.8.5)

    def form_for(parent):
        return form_layout(parent)

    def current():
        out = {}
        for k, w in widgets.items():
            if isinstance(w, QCheckBox):
                out[k] = w.isChecked()
            elif hasattr(w, "currentData"):
                out[k] = w.currentData()
        return out

    def _deps():
        now = current()
        for key, (label, ed, dep, form) in rows.items():
            if dep:
                on = panel.depends_met(next(f for f, _v in view.fields if f.key == key), now)
                box = boxes.get(key)
                if box is not None and box.isCollapsed():  # (shown when it opens: see below)
                    on = False
                if hasattr(form, "setRowVisible"):  # Qt 6: no gap left by hidden rows
                    form.setRowVisible(ed, on)
                else:
                    label.setVisible(on)
                    ed.setVisible(on)

    for group, fields in panel.grouped(view.fields):
        if group:
            box = QgsCollapsibleGroupBox(group)
            box.setObjectName("ridge_group_" + "".join(c for c in group if c.isalnum()))
            box.setCollapsed(True)
            # opened or closed: its dependent rows again (once the box has finished changing)
            box.collapsedStateChanged.connect(lambda _c: QTimer.singleShot(0, _deps))
            form = form_for(box)
            holder = box
        else:
            holder = QWidget()
            form = form_for(holder)
        besides = {}  # host key: [(field, value)] drawn on its line (Fen 261130: feather and its side)
        for f, value in fields:
            if f.beside:
                besides.setdefault(f.beside, []).append((f, value))

        def editor(f, value):
            if f.type == "bool":
                ed = QCheckBox()
                ed.setChecked(bool(value))
                ed.toggled.connect(lambda on, k=f.key: (set_value(k, bool(on)), _deps()))
            elif f.type == "choice":
                ed = choice_box(f.choices, value)
                ed.activated.connect(lambda _n, k=f.key, cb=ed: (set_value(k, cb.currentData()), _deps()))
            elif f.type == "str":
                from qgis.PyQt.QtWidgets import QLineEdit

                ed = QLineEdit(str(value or ""))
                ed.editingFinished.connect(lambda k=f.key, le=ed: set_value(k, le.text().strip()))
            elif f.type == "date":  # a month and day picker, no year (0.22, Fen 261203)
                ed = date_edit(value, lambda v, k=f.key: set_value(k, v))
            elif f.type == "color":  # a colour button (0.18.7: Slope Analysis's classes)
                from qgis.gui import QgsColorButton
                from qgis.PyQt.QtGui import QColor

                ed = QgsColorButton()
                ed.setAllowOpacity(False)
                if str(value or "").strip():
                    ed.setColor(QColor(str(value)))
                else:  # (none picked yet, e.g. a plant's bloom colour: shown as none, not as grey)
                    ed.setShowNull(True)
                    ed.setToNull()
                ed.colorChanged.connect(
                    lambda colour, k=f.key: set_value(k, colour.name() if colour.isValid() else "")
                )
                # as wide as the other fields (Fen 261203)
                ed.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            else:
                ed = QDoubleSpinBox()
                ed.setDecimals(f.decimals)
                ed.setRange(f.min, f.max)
                ed.setSingleStep(f.step)
                ed.setValue(float(value if value is not None else 0.0))
                ed.setKeyboardTracking(False)
                ed.valueChanged.connect(lambda v, k=f.key: set_value(k, float(v)))
            ed.setToolTip(f.tip)
            return ed

        for f, value in fields:
            if f.beside:
                continue
            if f.type == "button":  # an action inside its section (Fen 261202: "everything related to each action
                # should be under its carrot interface")
                b = QPushButton(panel.LABELS.get(f.key, f.label))
                b.setObjectName(f"ridge_button_{f.key}")
                b.setToolTip(panel.TIPS.get(f.key, f.tip))
                if act is not None:  # once the click is over: the action redraws this form, button and all
                    b.clicked.connect(partial(_later, partial(act, f.key)))
                else:
                    b.setEnabled(False)
                form.addRow(b)
                continue
            if f.type == "note":  # a line of status text inside its section
                lab = note_label(str(value or ""))  # under the inputs, like every note (Fen 261213)
                lab.setObjectName(f"ridge_note_{f.key}")
                form.addRow(form_label(""), lab)
                continue
            ed = editor(f, value)
            if f.key in getattr(view, "disabled", ()):  # worked out from the others: greyed (Fen 261122)
                ed.setEnabled(False)
            label = form_label(panel.field_label(f, getattr(view, "length", "ft")), f.tip)  # with its unit
            if f.inherited:  # the level above's value: grey, and still editable (0.29, Fen 261205)
                grey = "color: palette(mid);"
                label.setStyleSheet(grey)
                ed.setStyleSheet(grey)
                ed.setProperty("ridge_inherited", True)
            if f.heading:  # a heading inside the group ("Rails")
                form.addRow(QLabel(f"<b>{f.heading}</b>"))
            shown = ed
            if f.buttons and act is not None:  # small buttons beside it (Cross-section: New…, Edit…)
                shown = QWidget()
                hl = QHBoxLayout(shown)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(2)
                hl.addWidget(ed, 1)
                for action, text in f.buttons:
                    icon = theme_icon(panel.FIELD_ICONS.get(action, {}).get("qgis", ""))
                    if icon is not None:  # a plus and a pencil, not words (Fen 261123)
                        b = QToolButton()
                        b.setIcon(icon)
                        b.setAutoRaise(True)
                    else:
                        b = QPushButton(panel.LABELS.get(action, text))
                    b.setObjectName(f"ridge_field_{action}")
                    b.setToolTip(panel.TIPS.get(action, text))
                    b.clicked.connect(lambda _=False, a=action: act(a))
                    hl.addWidget(b)
            if besides.get(f.key):
                host = QWidget()
                hl = QHBoxLayout(host)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(4)
                hl.addWidget(shown, 1)
                for g, gv in besides[f.key]:
                    ged = editor(g, gv)
                    widgets[g.key] = ged
                    hl.addWidget(ged, 1)
                shown = host
            form.addRow(label, shown)
            if getattr(f, "note", ""):  # under its input (Fen 261213)
                form.addRow(form_label(""), note_label(f.note, f.tip))
            widgets[f.key] = ed
            rows[f.key] = (label, shown, f.depends, form)
            if group:
                boxes[f.key] = box
        if fields:
            if group and panel.drawn_last(group):  # placed by the caller, below buttons and lists
                outer.last.append(holder)
            else:
                ol.addWidget(holder)
    _deps()
    text_line(view.lines)
    if not keep_last:  # nobody else places them: at the end here
        for w in outer.last:
            ol.addWidget(w)
    return outer


def choice_box(choices, value=None):
    """A dropdown for a "choice" field: ((value, label), ...). Typing filters the list (any
    part of a label), so a long list stays quick to use; nothing new can be typed in."""
    from qgis.PyQt.QtWidgets import QComboBox, QCompleter

    box = QComboBox()
    for key, label in choices:
        box.addItem(label, key)
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    box.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    box.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    index = box.findData(value)
    box.setCurrentIndex(index if index >= 0 else 0)
    return box


def narrow(widget):
    """Let every dropdown and label under widget shrink with the panel (no sideways overflow)."""
    from qgis.PyQt.QtWidgets import QComboBox

    for c in widget.findChildren(QComboBox):
        c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(6)
        c.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    for lab in widget.findChildren(QLabel):
        if lab.wordWrap() and not lab.property(LABEL_PROPERTY):  # (the label column keeps its width)
            lab.setMinimumWidth(10)
            lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)


def add_to_box(layout, widget):
    """Add a widget to a layout, laid out properly even when its caret section is closed (Fen 261203:
    "sometimes the carrot panels render text behind them": a widget added to a closed QGIS group box
    was drawn over its title). The box is opened, the widget added, and the box closed again."""
    from qgis.gui import QgsCollapsibleGroupBox

    box = layout.parentWidget()
    closed = isinstance(box, QgsCollapsibleGroupBox) and box.isCollapsed()
    if closed:
        box.blockSignals(True)
        box.setCollapsed(False)
    layout.addWidget(widget)
    if closed:
        box.setCollapsed(True)
        box.blockSignals(False)


def tidy_closed_boxes(root) -> int:
    """Hide whatever is showing inside a closed caret section under root (Fen 261203 and again
    261204: text from inside a closed section drawn over its title). QGIS's group box hides its
    contents once, when it closes; anything added or shown inside it afterwards is drawn on top
    of the title. add_to_box guards one way in; this guards them all, after every redraw of the
    panel. Hidden the way QGIS hides them, so opening the section shows them again. Returns how
    many widgets it hid."""
    from qgis.gui import QgsCollapsibleGroupBox
    from qgis.PyQt.QtCore import Qt as _Qt
    from qgis.PyQt.QtWidgets import QToolButton

    n = 0
    for box in root.findChildren(QgsCollapsibleGroupBox):
        if not box.isCollapsed():
            continue
        for w in box.findChildren(QWidget, options=_Qt.FindChildOption.FindDirectChildrenOnly):
            if isinstance(w, QToolButton) or w.isHidden():  # (its own caret button stays)
                continue
            w.setProperty("CollGrpBxHide", True)
            w.hide()
            n += 1
    return n


def date_edit(value, changed):
    """A date picker showing the month and day only (its calendar pops up), "—" for none: the first
    day it allows stands for none. changed("MMDD" or "")."""
    from qgis.PyQt.QtCore import QDate
    from qgis.PyQt.QtWidgets import QDateEdit

    from .points_core import panel

    ed = QDateEdit()
    none = QDate(2000, 12, 31)  # (2001 has no Feb 29: the pickable days are a common year's)
    ed.setDateRange(none, QDate(2001, 12, 31))
    ed.setSpecialValueText("—")
    ed.setDisplayFormat("MMM d")
    ed.setCalendarPopup(True)
    month, day = panel.date_parts(value)
    ed.setDate(QDate(2001, month, day) if month else none)

    def picked(d):
        changed("" if d == none else panel.date_value(d.month(), d.day()))

    ed.dateChanged.connect(picked)
    return ed
