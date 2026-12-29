"""Highlight all matching articles without moving the parcel detail viewport."""
from PySide6.QtGui import QPalette, QTextCursor
from PySide6.QtWidgets import QTextBrowser, QTextEdit


def highlight_articles(details: QTextBrowser, query: str, article_count: int) -> None:
    document = details.document()
    palette = details.palette()
    marks = []
    term = query.strip()
    block = document.begin()
    while block.isValid() and not block.textList():
        block = block.next()
    articles = block.textList() if article_count else None
    cursor = document.find(term) if term else QTextCursor()
    while not cursor.isNull():
        if articles and cursor.block().textList() == articles:
            mark = QTextEdit.ExtraSelection()
            mark.cursor = cursor
            mark.format.setBackground(palette.brush(QPalette.ColorRole.Highlight))
            mark.format.setForeground(palette.brush(QPalette.ColorRole.HighlightedText))
            marks.append(mark)
        cursor = document.find(term, cursor)
    details.setExtraSelections(marks)
