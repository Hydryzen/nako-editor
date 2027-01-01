import os
from pathlib import Path
from PySide6.QtCore import Qt, QMimeData
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel, QApplication
from media.media import get_thumb
from platform_support import CARD_DRAG
from timeline.timecode import fmt_time


class MediaCard(QFrame):
    def __init__(self, path: str, duration: float, on_add, on_select):
        super().__init__()
        self.path = path
        self.on_add = on_add
        self.on_select = on_select
        self.selected = False
        self.setFixedSize(106, 118)
        self.setObjectName("mediaCard")
        
        # Estilos específicos de tarjeta
        style_path = Path(__file__).with_name("media_card.qss")
        self.setStyleSheet(style_path.read_text(encoding="utf-8"))

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(3)

        self.thumb_label = QLabel()
        self.thumb_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   
        self.thumb_label.setFixedSize(98, 56)
        self.thumb_label.setObjectName("thumbLabel")
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        pix = get_thumb(path, 0.5, 98, 56)
        if not pix.isNull():
            self.thumb_label.setPixmap(pix.scaled(98, 56, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))

        name = os.path.basename(path)
        short = name if len(name) <= 13 else name[:11] + "..."

        self.name_label = QLabel(short)
        self.name_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.name_label.setObjectName("nameLabel")

        self.dur_label = QLabel(fmt_time(duration))
        self.dur_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.dur_label.setObjectName("durationLabel")

        v.addWidget(self.thumb_label)
        v.addWidget(self.name_label)
        v.addWidget(self.dur_label)

    def _update_style(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_selected(self, selected):
        self.selected = selected
        self._update_style(selected)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_select(self)
            self._drag_start = event.position().toPoint()
            self.setFocus()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not CARD_DRAG or not (event.buttons() & Qt.MouseButton.LeftButton) or not hasattr(self, "_drag_start"):
            return
        distance = (event.position().toPoint() - self._drag_start).manhattanLength()
        if distance < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setText(self.path)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)

