"""Motor único de snapping magnético de la timeline.

Todas las distancias están en píxeles de escena (la timeline no escala la vista:
el zoom cambia ``pps``).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from PySide6.QtWidgets import QGraphicsItem

# A igual distancia gana el primero.
_PRIORITY = {"left": 0, "right": 0, "cursor": 1, "origin": 2, "center": 3}
# Ventaja mínima para que otro objetivo arrebate la alineación activa.
_SWITCH_PX = 1.0


@dataclass(frozen=True)
class SnapTarget:
    """Punto de referencia al que puede alinearse un elemento."""
    x: float
    source: object = None
    kind: str = "left"


@dataclass(frozen=True)
class SnapResult:
    """``x`` es la posición (borde izquierdo) que debe adoptar el elemento."""
    x: float
    target_x: Optional[float] = None
    snapped: bool = False


class SnapManager:
    """Recoge objetivos, resuelve alineaciones y dibuja la guía.

    No mueve elementos ni modifica modelos.
    """

    def __init__(self, timeline, acquire_px: float = 8.0,
                 release_px: float = 13.0, guide_top: float = 0.0):
        self.timeline = timeline
        self.acquire_px = max(0.0, float(acquire_px))
        self.release_px = max(self.acquire_px, float(release_px))
        self.guide_top = float(guide_top)
        self._active = None   # (key, source, kind, offset)

    # ------------------------------------------------------------- geometría
    def span(self, item) -> tuple[float, float]:
        """(x, ancho) temporal de un elemento, en píxeles.

        El ancho sale del modelo: el rectángulo dibujado tiene un mínimo y en
        clips muy cortos no coincide con su duración real.
        """
        model = getattr(item, "audio_clip", None) or getattr(item, "clip", None)
        duration = getattr(model, "duration", None)
        width = item.rect().width() if duration is None else duration * self.timeline.pps
        return item.pos().x(), width

    def moving_items(self, lead) -> list:
        """Elementos que Qt desplaza junto con ``lead`` (selección arrastrable)."""
        movable = QGraphicsItem.GraphicsItemFlag.ItemIsMovable
        others = [
            it for it in self.timeline.scene.selectedItems()
            if it is not lead and it.flags() & movable
        ]
        return [lead, *others]

    # ------------------------------------------------------------- objetivos
    def collect_targets(self, exclude=()) -> list[SnapTarget]:
        """Referencias horizontales de todos los elementos, de cualquier pista."""
        from timeline.items import AudioBlockItem, ClipItem
        from timeline.text_track import TextTimelineItem

        view = self.timeline
        excluded = set(exclude)
        targets = [SnapTarget(0.0, None, "origin")]
        if view.cursor_x > 0:
            targets.append(SnapTarget(view.cursor_x, None, "cursor"))

        for item in view.scene.items():
            if item in excluded or not isinstance(
                    item, (ClipItem, AudioBlockItem, TextTimelineItem)):
                continue
            x, width = self.span(item)
            targets.append(SnapTarget(x, item, "left"))
            targets.append(SnapTarget(x + width, item, "right"))
            if isinstance(item, ClipItem):
                targets.append(SnapTarget(x + width / 2.0, item, "center"))
        return targets

    # ------------------------------------------------------------- resolución
    def snap(self, key, proposed_x: float, offsets: Iterable[float] = (0.0,),
             exclude=(), validator: Optional[Callable[[float], bool]] = None,
             threshold_px: Optional[float] = None) -> SnapResult:
        """Busca la mejor alineación para la posición propuesta por el ratón.

        offsets: puntos del elemento que pueden alinearse, desde su borde izquierdo.
        validator: True si la posición candidata respeta las restricciones.
        """
        acquire = self.acquire_px if threshold_px is None else max(0.0, threshold_px)
        offsets = tuple(float(o) for o in offsets)
        targets = self.collect_targets(exclude)

        def allowed(x):
            return x >= -1e-6 and (validator is None or validator(max(0.0, x)))

        # Alineación activa: se relee su objetivo, que puede haberse movido o borrado.
        active = None
        if self._active is not None and self._active[0] == key:
            _key, source, kind, offset = self._active
            target = next((t for t in targets
                           if t.source is source and t.kind == kind), None)
            if target is not None and offset in offsets:
                distance = abs(proposed_x + offset - target.x)
                if distance <= self.release_px and allowed(target.x - offset):
                    active = (distance, target, offset)

        best = None   # ((distancia, prioridad), objetivo, offset)
        for target in targets:
            for offset in offsets:
                distance = abs(proposed_x + offset - target.x)
                rank = (distance, _PRIORITY[target.kind])
                if distance >= acquire or (best is not None and rank >= best[0]):
                    continue
                if allowed(target.x - offset):
                    best = (rank, target, offset)

        if active is not None and (best is None or best[0][0] > active[0] - _SWITCH_PX):
            _distance, target, offset = active
        elif best is not None:
            _rank, target, offset = best
        else:
            self.reset()
            return SnapResult(proposed_x)

        self._active = (key, target.source, target.kind, offset)
        self._show_guide(target.x)
        return SnapResult(max(0.0, target.x - offset), target.x, True)

    def reset(self):
        """Libera la alineación y oculta las guías (inicio y fin de cada gesto)."""
        self._active = None
        self.hide_guides()

    # ------------------------------------------------------------- guías
    def hide_guides(self):
        view = self.timeline
        view.snap_line.setVisible(False)
        view.snap_hline.setVisible(False)
        view._ruler.update()

    def _show_guide(self, x: float):
        view = self.timeline
        view.snap_line.setLine(x, self.guide_top, x, view.scene.sceneRect().height())
        view.snap_line.setVisible(True)
        view.snap_hline.setVisible(False)
        view._ruler.update()
