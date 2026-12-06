"""Theme-aware inline status text without local color styles."""
from __future__ import annotations

from typing import Literal

from PySide6.QtWidgets import QLabel


def set_text_role(label: QLabel, role: Literal["muted", "success", "warning", "danger", "normal"]) -> None:
    """Repolish after a dynamic property change; preserve the label's content."""
    label.setProperty("desktopTextRole", role)
    label.style().unpolish(label)
    label.style().polish(label)
    label.update()
