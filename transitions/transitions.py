from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPen, QBrush, QColor
from PySide6.QtWidgets import QGraphicsRectItem

from timeline.items import TRACK_Y, CLIP_H

class TransitionItem(QGraphicsRectItem):

    HANDLE_WIDTH = 9.0

    MIN_SIDE = 0.05



    def __init__(self, previous_clip, next_clip, timeline_view, pps):

        super().__init__()



        self.previous_clip = previous_clip

        self.next_clip = next_clip

        self.timeline_view = timeline_view

        self.pps = pps



        self.setFlag(

            QGraphicsRectItem.GraphicsItemFlag.ItemIsSelectable,

            True

        )

        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)

        self.setZValue(5)



        self.drag_mode = None

        self.press_scene_x = 0.0

        self.initial_left = 0.0

        self.initial_right = 0.0



        trans = previous_clip.transition_after or {}

        total = float(trans.get("duration", 0.5))



        self.left_duration = float(

            trans.get("left", total / 2)

        )

        self.right_duration = float(

            trans.get("right", total / 2)

        )



        self.update_geometry()



    def boundary_time(self):

        return (

            self.previous_clip.timeline_start

            + self.previous_clip.duration

        )



    def update_geometry(self):

        total = self.left_duration + self.right_duration



        x = (

            self.boundary_time() - self.left_duration

        ) * self.pps



        self.setPos(x, TRACK_Y)

        self.setRect(0, 0, max(1.0, total * self.pps), CLIP_H)



        self.previous_clip.transition_after.update({

            "left": self.left_duration,

            "right": self.right_duration,

            "duration": total

        })



        self.update()



    def paint(self, painter, option, widget=None):

        r = self.rect()



        painter.setRenderHint(QPainter.RenderHint.Antialiasing)



        painter.setPen(QPen(QColor("#d6b8ff"), 1.5))

        painter.setBrush(QBrush(QColor("#7c3aed")))

        painter.drawRoundedRect(r, 5, 5)



        # Visual divider at the original cut point.

        cut_x = self.left_duration * self.pps

        painter.setPen(QPen(QColor("#ffffff"), 1.5))

        painter.drawLine(

            QPointF(cut_x, 3),

            QPointF(cut_x, r.height() - 3)

        )



        # Drag handles.

        painter.setPen(Qt.PenStyle.NoPen)

        painter.setBrush(QBrush(QColor("#ffffff")))



        painter.drawRoundedRect(

            QRectF(1, 5, 5, r.height() - 10),

            2, 2

        )

        painter.drawRoundedRect(

            QRectF(r.width() - 6, 5, 5, r.height() - 10),

            2, 2

        )



        if self.isSelected():

            painter.setPen(QPen(QColor("#ffffff"), 2))

            painter.setBrush(Qt.BrushStyle.NoBrush)

            painter.drawRoundedRect(

                r.adjusted(1, 1, -1, -1), 5, 5

            )



    def mousePressEvent(self, event):

        x = event.pos().x()

        width = self.rect().width()



        if x <= self.HANDLE_WIDTH:

            self.drag_mode = "left"

        elif x >= width - self.HANDLE_WIDTH:

            self.drag_mode = "right"

        else:

            self.drag_mode = "center"



        self.press_scene_x = event.scenePos().x()

        self.initial_left = self.left_duration

        self.initial_right = self.right_duration



        self.setSelected(True)

        event.accept()



    def mouseMoveEvent(self, event):

        delta = (

            event.scenePos().x() - self.press_scene_x

        ) / self.pps



        max_left = max(

            self.MIN_SIDE,

            self.previous_clip.duration

        )

        max_right = max(

            self.MIN_SIDE,

            self.next_clip.duration

        )



        if self.drag_mode == "left":

            self.left_duration = max(

                self.MIN_SIDE,

                min(max_left, self.initial_left - delta)

            )



        elif self.drag_mode == "right":

            self.right_duration = max(

                self.MIN_SIDE,

                min(max_right, self.initial_right + delta)

            )



        elif self.drag_mode == "center":

            new_left = self.initial_left + delta



            new_left = max(

                max(self.MIN_SIDE, self.initial_left + self.initial_right - max_right),

                min(

                    min(max_left, self.initial_left + self.initial_right - self.MIN_SIDE),

                    new_left

                )

            )



            self.left_duration = new_left

            self.right_duration = (

                self.initial_left + self.initial_right - new_left

            )



        self.update_geometry()

        event.accept()



    def mouseReleaseEvent(self, event):

        self.drag_mode = None

        event.accept()

