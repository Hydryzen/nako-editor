
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional


@dataclass(frozen=True)
class SnapTarget:
    """Punto de referencia al que puede alinearse un elemento."""
    x: float
    source: object = None
    kind: str = "edge"


@dataclass(frozen=True)
class SnapResult:
    """Resultado de una operación de snapping."""
    x: float
    target_x: Optional[float] = None
    offset: float = 0.0
    snapped: bool = False
    source: object = None


class SnapManager:
    """
    Motor central de snapping de la timeline.

    No mueve elementos ni modifica modelos.
    Recibe posiciones propuestas y devuelve posiciones ajustadas.
    """

    def __init__(
        self,
        timeline,
        acquire_px: float = 8.0,
        release_px: float = 13.0,
    ):
        self.timeline = timeline

        self.acquire_px = max(0.0, float(acquire_px))
        self.release_px = max(
            self.acquire_px,
            float(release_px),
        )

        self._active = {}

    # ---------------------------------------------------------
    # CONFIGURACIÓN
    # ---------------------------------------------------------

    def reset(self, key=None):
        """Libera una alineación activa."""
        if key is None:
            self._active.clear()
        else:
            self._active.pop(key, None)

        if not self._active:
            self.hide_guides()

    def hide_guides(self):
        """Oculta las guías magnéticas."""
        view = self.timeline

        if hasattr(view, "snap_line"):
            view.snap_line.setVisible(False)

        if hasattr(view, "snap_hline"):
            view.snap_hline.setVisible(False)

        ruler = getattr(view, "_ruler", None)
        if ruler is not None:
            ruler.update()

    # ---------------------------------------------------------
    # OBJETIVOS
    # ---------------------------------------------------------

    def collect_targets(self, exclude=()):
        """
        Recoge referencias horizontales de todos los elementos.

        Los objetivos pueden pertenecer a cualquier tipo de pista.
        """
        view = self.timeline
        excluded = set(exclude)

        targets = [
            SnapTarget(0.0, None, "origin"),
        ]

        cursor_x = getattr(view, "cursor_x", 0.0)
        if cursor_x > 0:
            targets.append(
                SnapTarget(cursor_x, None, "cursor")
            )

        try:
            from timeline.items import ClipItem, AudioBlockItem
            from timeline.text_track import TextTimelineItem

            accepted = (
                ClipItem,
                AudioBlockItem,
                TextTimelineItem,
            )
        except ImportError:
            accepted = ()

        for item in view.scene.items():
            if item in excluded or not isinstance(item, accepted):
                continue

            x = item.pos().x()
            width = item.rect().width()

            targets.append(SnapTarget(x, item, "left"))
            targets.append(SnapTarget(x + width, item, "right"))

            if isinstance(item, ClipItem):
                targets.append(
                    SnapTarget(x + width / 2.0, item, "center")
                )

        return targets

    # ---------------------------------------------------------
    # RESOLUCIÓN
    # ---------------------------------------------------------

    def resolve(
        self,
        key,
        proposed_x: float,
        offsets: Iterable[float] = (0.0,),
        targets=None,
        exclude=(),
        threshold_px: Optional[float] = None,
        validator: Optional[Callable[[float], bool]] = None,
    ) -> SnapResult:
        """
        Busca la mejor alineación horizontal.

        proposed_x:
            Posición X propuesta del borde izquierdo.

        offsets:
            Puntos del elemento que pueden alinearse.
            Ejemplo: (0, width) para ambos extremos.

        validator:
            Función que devuelve True si la posición candidata
            respeta las restricciones de movimiento.
        """
        view = self.timeline
        pps = getattr(view, "pps", 0.0)

        if pps <= 0:
            self.reset(key)
            return SnapResult(proposed_x)

        acquire = (
            self.acquire_px
            if threshold_px is None
            else max(0.0, float(threshold_px))
        ) / pps

        release = self.release_px / pps

        offsets = tuple(float(value) for value in offsets)

        if not offsets:
            self.reset(key)
            return SnapResult(proposed_x)

        if targets is None:
            targets = self.collect_targets(exclude)

        active = self._active.get(key)

        # Primero intentamos conservar la alineación actual.
        if active is not None:
            target_x = active["target"]
            offset = active["offset"]
            candidate = target_x - offset

            distance = abs(
                (proposed_x + offset) - target_x
            )

            if (
                distance <= release
                and candidate >= -1e-9
                and (validator is None or validator(candidate))
            ):
                result = SnapResult(
                    x=max(0.0, candidate),
                    target_x=target_x,
                    offset=offset,
                    snapped=True,
                    source=active.get("source"),
                )

                self._show_guide(result)
                return result

            self._active.pop(key, None)

        # Si no hay alineación activa, buscamos una nueva.
        best = None
        best_distance = acquire

        for target in targets:
            for offset in offsets:
                distance = abs(
                    (proposed_x + offset) - target.x
                )

                if distance >= best_distance:
                    continue

                candidate = target.x - offset

                if candidate < -1e-9:
                    continue

                if validator is not None and not validator(candidate):
                    continue

                best_distance = distance
                best = SnapResult(
                    x=max(0.0, candidate),
                    target_x=target.x,
                    offset=offset,
                    snapped=True,
                    source=target.source,
                )

        if best is None:
            self._active.pop(key, None)
            if not self._active:
                self.hide_guides()

            return SnapResult(proposed_x)

        self._active[key] = {
            "target": best.target_x,
            "offset": best.offset,
            "source": best.source,
        }

        self._show_guide(best)
        return best

    # ---------------------------------------------------------
    # GUÍAS
    # ---------------------------------------------------------

    def _show_guide(self, result: SnapResult):
        view = self.timeline

        if result.target_x is None:
            self.hide_guides()
            return

        if hasattr(view, "snap_line"):
            height = view.scene.sceneRect().height()

            view.snap_line.setLine(
                result.target_x,
                0,
                result.target_x,
                height,
            )
            view.snap_line.setVisible(True)

        if hasattr(view, "snap_hline"):
            view.snap_hline.setVisible(False)

        ruler = getattr(view, "_ruler", None)
        if ruler is not None:
            ruler.update()
