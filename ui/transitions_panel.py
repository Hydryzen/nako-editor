import json
from PySide6.QtCore import Qt, QMimeData, QPoint
from PySide6.QtGui import QDrag, QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget
)

from transitions.transitions import TRANSITION_MIME


class _TransitionCard(QFrame):
    def __init__(self, title: str, subtitle: str, get_type, media_type: str, color_hex: str, get_duration,
                 on_selected=None):
        super().__init__()
        self.title = title
        self.get_type = get_type
        self.on_selected = on_selected
        self.media_type = media_type
        self.get_duration = get_duration
        self.color_hex = color_hex
        self._press_pos = QPoint()

        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._style = (
            f"""
            QFrame {{
                background: #221e38;
                border: 1px solid #38325c;
                border-left: 4px solid {color_hex};
                border-radius: 6px;
            }}
            QFrame:hover {{
                background: #2b2548;
                border-color: {color_hex};
            }}
            """
        )
        self.set_selected(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)

        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("font-weight: 600; color: #f3f0ff; border: none; background: transparent;")
        lbl_sub = QLabel(subtitle)
        lbl_sub.setStyleSheet("font-size: 11px; color: #a7a0c8; border: none; background: transparent;")
        layout.addWidget(lbl_title)
        layout.addWidget(lbl_sub)

    def set_selected(self, selected: bool):
        extra = "QFrame { background: #3a3163; border-color: #fde047; }" if selected else ""
        self.setStyleSheet(self._style + extra)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            if self.on_selected is not None:
                self.on_selected(self)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < 6:
            return

        payload = {
            "type": self.get_type(),
            "media_type": self.media_type,
            "duration": float(self.get_duration()),
        }
        mime = QMimeData()
        mime.setData(TRANSITION_MIME, json.dumps(payload).encode("utf-8"))

        drag = QDrag(self)
        drag.setMimeData(mime)

        pix = QPixmap(128, 30)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self.color_hex)
        c.setAlpha(215)
        p.setBrush(c)
        p.setPen(QColor("#ffffff"))
        p.drawRoundedRect(1, 1, 126, 28, 5, 5)
        f = QFont("Segoe UI", 9)
        f.setBold(True)
        p.setFont(f)
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, self.title)
        p.end()

        drag.setPixmap(pix)
        drag.setHotSpot(QPoint(pix.width() // 2, pix.height() // 2))
        drag.exec(Qt.DropAction.CopyAction)


class TransitionsPanel(QWidget):
    """Panel lateral de transiciones arrastrables hacia cortes en la timeline."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        hint = QLabel("Arrastra una transición sobre el corte entre dos clips consecutivos de la misma pista:")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9e96c4; font-size: 11px;")
        layout.addWidget(hint)

        dur_row = QHBoxLayout()
        dur_lbl = QLabel("Duración:")
        self.duration_spin = QDoubleSpinBox()
        self.duration_spin.setRange(0.1, 5.0)
        self.duration_spin.setSingleStep(0.1)
        self.duration_spin.setValue(1.0)
        self.duration_spin.setSuffix(" s")
        dur_row.addWidget(dur_lbl)
        dur_row.addWidget(self.duration_spin, 1)
        layout.addLayout(dur_row)

        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("Dirección:"))
        self.direction_combo = QComboBox()
        for name, key in (("Izquierda", "left"), ("Derecha", "right"), ("Arriba", "up"), ("Abajo", "down")):
            self.direction_combo.addItem(name, key)
        self.direction_combo.setToolTip("Se usa en Barrido y Deslizamiento")
        dir_row.addWidget(self.direction_combo, 1)
        layout.addLayout(dir_row)

        cards = QWidget()
        cards_layout = QVBoxLayout(cards)
        cards_layout.setContentsMargins(0, 0, 0, 0)
        cards_layout.setSpacing(6)

        def fixed(value):
            return lambda: value

        def directed(family):
            return lambda: f"{family}_{self.direction_combo.currentData()}"

        video = (
            ("Fundido cruzado", "Mezcla un clip con el siguiente", fixed("cross_dissolve")),
            ("Fundido a negro", "Sale a negro y entra desde negro", fixed("fade")),
            ("Fundido a blanco", "Sale a blanco y entra desde blanco", fixed("fade_white")),
            ("Barrido", "El siguiente clip aparece barriendo", directed("wipe")),
            ("Deslizamiento", "El siguiente clip empuja al anterior", directed("slide")),
            ("Círculo (abrir)", "Se abre desde el centro", fixed("circle_open")),
            ("Círculo (cerrar)", "Se cierra hacia el centro", fixed("circle_close")),
        )
        self._video_cards = []
        for title, subtitle, get_type in video:
            card = _TransitionCard(title, subtitle, get_type, "video", "#7c3aed",
                                   self.duration_spin.value, self._select)
            self._video_cards.append(card)
            cards_layout.addWidget(card)
        cards_layout.addWidget(
            _TransitionCard("Crossfade de audio", "Mezcla cruzada entre dos audios", fixed("crossfade"),
                            "audio", "#0d9488", self.duration_spin.value)
        )
        cards_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(260)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(cards)
        layout.addWidget(scroll, 1)

        self._selected_card = None
        self._select(self._video_cards[0])

    def _select(self, card):
        if self._selected_card is not None:
            self._selected_card.set_selected(False)
        self._selected_card = card
        card.set_selected(True)

    def selected_video_type(self) -> str:
        return self._selected_card.get_type()
