"""Qt binding compatibility layer (prefers PySide6, falls back to PyQt6)."""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Signal

    QT_BINDING = "PySide6"
except ImportError:
    from PyQt6 import QtCore, QtGui, QtWidgets
    from PyQt6.QtCore import pyqtSignal as Signal

    QT_BINDING = "PyQt6"

__all__ = ["QT_BINDING", "QtCore", "QtGui", "QtWidgets", "Signal"]
