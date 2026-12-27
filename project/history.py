"""Historial global de Deshacer/Rehacer, basado en QUndoStack.

Toda operación que modifique el proyecto se registra envolviéndola así:

    with history.transaction("Nombre"):
        ...                      # modificar el modelo y refrescar la UI

o decorando un método con @recorded("Nombre"). Las interacciones de ratón usan
begin_interaction()/end_interaction(). Las transacciones anidadas se fusionan en
una sola entrada y lo que no cambia el estado no se registra.
"""

import copy
import functools
import inspect
import math
from contextlib import contextmanager
from dataclasses import dataclass, is_dataclass

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QUndoCommand, QUndoStack
from PySide6.QtWidgets import QApplication

UNDO_LIMIT = 200
FLOAT_TOLERANCE = 1e-9


@dataclass
class State:
    model: dict            # campos del Project
    view: dict             # estado de la vista que afecta al modelo (pistas magnéticas)
    selection: frozenset   # ids seleccionados (no cuenta como cambio)


class _Items:
    """Lista de objetos del modelo: conserva identidad, orden y propiedades."""

    def __init__(self, items):
        self.entries = [(obj, copy.deepcopy(vars(obj))) for obj in items]

    def by_id(self):
        return {data.get("id"): data for _obj, data in self.entries}


def snapshot_model(project) -> dict:
    model = {}
    for name, value in vars(project).items():
        if isinstance(value, list) and all(is_dataclass(v) for v in value):
            model[name] = _Items(value)
        else:
            model[name] = copy.deepcopy(value)
    return model


def restore_model(project, model: dict):
    for name, value in model.items():
        if not isinstance(value, _Items):
            setattr(project, name, copy.deepcopy(value))
            continue
        for obj, data in value.entries:
            vars(obj).clear()
            vars(obj).update(copy.deepcopy(data))
        getattr(project, name)[:] = [obj for obj, _data in value.entries]


def _same(a, b) -> bool:
    if isinstance(a, _Items):
        return (
            len(a.entries) == len(b.entries)
            and all(x[0] is y[0] and _same(x[1], y[1])
                    for x, y in zip(a.entries, b.entries))
        )
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a is b
        return math.isclose(a, b, rel_tol=0.0, abs_tol=FLOAT_TOLERANCE)
    return a == b


def _describe(before: State, after: State) -> str:
    """Nombre legible para las interacciones de ratón."""
    old, new = {}, {}
    for state, target in ((before, old), (after, new)):
        for value in state.model.values():
            if isinstance(value, _Items):
                target.update(value.by_id())
    if new.keys() - old.keys():
        return "Añadir clip"
    if old.keys() - new.keys():
        return "Eliminar"
    changed = {
        field
        for key in old
        for field in old[key]
        if not _same(old[key][field], new[key].get(field))
    }
    if changed & {"source_in", "source_out"}:
        return "Recortar"
    if changed & {"timeline_start", "track"}:
        return "Mover"
    if changed & {"x", "y", "width", "height", "rotation"}:
        return "Transformar"
    if changed & {"volume", "muted"}:
        return "Cambiar volumen"
    return "Editar"


class _SnapshotCommand(QUndoCommand):
    def __init__(self, text, before: State, after: State, apply_state):
        super().__init__(text)
        self._before = before
        self._after = after
        self._apply = apply_state
        self._applied = True   # push() llama a redo(): la operación ya está hecha

    def undo(self):
        self._apply(self._before)

    def redo(self):
        if self._applied:
            self._applied = False
            return
        self._apply(self._after)


class History(QObject):
    def __init__(self, capture, apply_state, parent=None):
        super().__init__(parent)
        self._capture = capture
        self._apply = apply_state
        self.stack = QUndoStack(self)
        self.stack.setUndoLimit(UNDO_LIMIT)
        self._depth = 0
        self._before = None
        self._label = None
        self._interacting = False

    # ------------------------------------------------------------ registro

    def _begin(self, label):
        if self._depth == 0:
            self._before = self._capture()
            self._label = label
        elif self._label is None:
            self._label = label
        self._depth += 1

    def _end(self):
        if self._depth == 0:     # el historial se limpió a mitad de operación
            return
        self._depth -= 1
        if self._depth:
            return
        before, label = self._before, self._label
        self._before = self._label = None
        after = self._capture()
        if _same(before.model, after.model) and _same(before.view, after.view):
            if not _same_exact(before.model, after.model):
                restore_values(after, before)
            return
        ids_before = _ids(before.model)
        if ids_before == _ids(after.model):
            before.selection = after.selection
        self.stack.push(_SnapshotCommand(
            label or _describe(before, after), before, after, self._apply
        ))

    @contextmanager
    def transaction(self, label=None):
        self._begin(label)
        try:
            yield
        finally:
            self._end()

    def begin_interaction(self):
        self.end_interaction()
        self._begin(None)
        self._interacting = True

    def end_interaction(self):
        if self._interacting:
            self._interacting = False
            self._end()

    # ---------------------------------------------------------- navegación

    def _ready(self) -> bool:
        if self._interacting:
            if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
                return False     # no deshacer en mitad de un arrastre
            self.end_interaction()
        return self._depth == 0

    def undo(self):
        if self._ready():
            self.stack.undo()

    def redo(self):
        if self._ready():
            self.stack.redo()

    def clear(self):
        self._depth = 0
        self._before = self._label = None
        self._interacting = False
        self.stack.clear()

    def add_menu_actions(self, menu):
        entries = (
            ("Deshacer", self.stack.undoText(), self.stack.canUndo(), "Ctrl+Z", self.undo),
            ("Rehacer", self.stack.redoText(), self.stack.canRedo(), "Ctrl+Y", self.redo),
        )
        actions = []
        for name, detail, enabled, keys, slot in entries:
            text = f"{name} {detail.lower()}" if enabled and detail else name
            action = menu.addAction(f"{text}\t{keys}")
            action.setEnabled(enabled)
            # Diferido: el refresco puede retirar el ítem que abrió el menú.
            action.triggered.connect(
                lambda _checked=False, s=slot: QTimer.singleShot(0, s)
            )
            actions.append(action)
        return actions


def _ids(model) -> set:
    return {
        data.get("id")
        for value in model.values() if isinstance(value, _Items)
        for _obj, data in value.entries
    }


def _same_exact(a, b) -> bool:
    return all(
        [d for _o, d in v.entries] == [d for _o, d in b[k].entries]
        for k, v in a.items() if isinstance(v, _Items)
    )


def restore_values(after: State, before: State):
    """Elimina residuos de coma flotante de una interacción sin cambios reales."""
    for name, value in before.model.items():
        if isinstance(value, _Items):
            for (obj, data) in value.entries:
                vars(obj).update(copy.deepcopy(data))


def recorded(label):
    """Registra un método como una operación del historial (self.history)."""
    def decorate(func):
        accepted = len(inspect.signature(func).parameters) - 1

        @functools.wraps(func)
        def wrapper(self, *args, **kwargs):
            args = args[:accepted]     # las señales Qt pueden enviar 'checked'
            history = getattr(self, "history", None)
            if history is None:
                return func(self, *args, **kwargs)
            with history.transaction(label):
                return func(self, *args, **kwargs)
        return wrapper
    return decorate
