import json
from PySide6.QtCore import Qt, QMimeData, QPoint
from PySide6.QtGui import QDrag, QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QDoubleSpinBox, QPushButton, QWidget
)

from transitions.transitions import TRANSITION_MIME


class _TransitionCard(QFrame):
    def __init__(self, title: str, subtitle: str, trans_type: str, media_type: str, color_hex: str, get_duration):
        super().__init__()
        self.trans_type = trans_type
        self.media_type = media_type
        self.get_duration = get_duration
        self.color_hex = color_hex
        self._press_pos = QPoint()

        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setStyleSheet(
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)

        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("font-weight: 600; color: #f3f0ff; border: none; background: transparent;")
        lbl_sub = QLabel(subtitle)
        lbl_sub.setStyleSheet("font-size: 11px; color: #a7a0c8; border: none; background: transparent;")
        layout.addWidget(lbl_title)
        layout.addWidget(lbl_sub)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < 6:
            return

        payload = {
            "type": self.trans_type,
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
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "Dissolve" if self.media_type == "video" else "Crossfade")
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

        layout.addWidget(
            _TransitionCard(
                "Cross Dissolve",
                "Vídeo · Fundido cruzado entre dos clips",
                "cross_dissolve",
                "video",
                "#7c3aed",
                self.duration_spin.value,
            )
        )
        layout.addWidget(
            _TransitionCard(
                "Crossfade",
                "Audio · Mezcla cruzada entre dos clips",
                "crossfade",
                "audio",
                "#0d9488",
                self.duration_spin.value,
            )
        )
        layout.addStretch(1)