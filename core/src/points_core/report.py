"""What a run did, skipped and warned about, in plain words (never fail silently).

Every step adds lines; the QGIS algorithm shows them in Processing's log as they come, and the
whole report goes into the outputs (`run_info.notes`).
"""

from __future__ import annotations

from dataclasses import dataclass, field


class Stop(RuntimeError):
    """The run can't go on; the message says why and what to do."""


@dataclass
class Report:
    """Plain-language lines: info, warnings and things skipped, in the order they happened."""

    lines: list = field(default_factory=list)
    sink: object = None  # callable(kind, text), e.g. Processing's feedback

    def _add(self, kind: str, text: str):
        self.lines.append((kind, text))
        if self.sink is not None:
            self.sink(kind, text)

    def info(self, text: str):
        """Something done, or a fact found."""
        self._add("info", text)

    def warn(self, text: str):
        """Something the person should check."""
        self._add("warning", text)

    def skipped(self, text: str):
        """Something left out, with why."""
        self._add("skipped", text)

    def stop(self, text: str):
        """Record why the run stops and raise Stop."""
        self._add("stopped", text)
        raise Stop(text)

    @property
    def warnings(self) -> list:
        """The warning texts."""
        return [t for k, t in self.lines if k == "warning"]

    def text(self) -> str:
        """The whole report as text."""
        tag = {"info": "", "warning": "Check: ", "skipped": "Skipped: ", "stopped": "Stopped: "}
        return "\n".join(f"{tag[k]}{t}" for k, t in self.lines)
