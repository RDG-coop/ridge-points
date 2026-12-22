"""The field guide (docs/SCANNING-TECHNIQUE.md, copied into the plugin as field_guide.md by tools/build.py) as a
PDF, with Qt's own Markdown and PDF writer: nothing to install (Fen 261215: "can that be something the interface
can print out as a PDF? Maybe there could be a link under advanced?")."""

from __future__ import annotations

from pathlib import Path

SOURCE = Path(__file__).parent / "field_guide.md"
FALLBACK = Path(__file__).resolve().parents[2] / "docs" / "SCANNING-TECHNIQUE.md"  # working from the repository


def write_pdf(path: str) -> str:
    """Write the guide to path (a PDF, letter size) and return it. Raises ValueError when the guide is missing."""
    from qgis.PyQt.QtCore import QMarginsF
    from qgis.PyQt.QtGui import QFont, QPageLayout, QPageSize, QPdfWriter, QTextDocument

    src = SOURCE if SOURCE.is_file() else FALLBACK
    if not src.is_file():
        raise ValueError("the guide isn't in this copy of the plugin")
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Helvetica", 10))
    doc.setMarkdown(src.read_text(encoding="utf-8"))
    out = QPdfWriter(str(path))
    out.setTitle("Ridge Points field guide: scanning technique")
    out.setCreator("Ridge Points")
    out.setPageSize(QPageSize(QPageSize.PageSizeId.Letter))
    out.setPageMargins(QMarginsF(18, 18, 18, 18), QPageLayout.Unit.Millimeter)
    (getattr(doc, "print", None) or doc.print_)(out)  # PyQt6 calls it print, PyQt5 print_
    return str(path)
