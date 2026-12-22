"""How far a long job has got, in plain words and a real percentage.

Started from Ridge's (ridge_core/progress.py); the two may differ (Fen 261220). QGIS shows it through
Processing's progress bar and text. Long work in the core takes a Progress and reports into it;
nested steps take a part of the parent's range, so the bar always moves forward and shows
an actual status (RDG principle 9: "status bars should always show actual status").
"""

from __future__ import annotations


class Progress:
    """fn(percent 0-100, text) reporting for a range [lo, hi] of the whole job."""

    def __init__(self, fn=None, lo: float = 0.0, hi: float = 100.0, prefix: str = ""):
        self.fn = fn
        self.lo, self.hi = float(lo), float(hi)
        self.prefix = prefix
        self.last = lo

    @classmethod
    def of(cls, p) -> Progress:
        """A Progress from None, a callable fn(pct, text) or a Progress."""
        if isinstance(p, Progress):
            return p
        return cls(p)

    def __call__(self, frac: float, text: str | None = None):
        """Report frac (0-1) of this range done."""
        pct = self.lo + (self.hi - self.lo) * min(1.0, max(0.0, float(frac)))
        pct = max(pct, self.last)  # never goes backwards
        self.last = pct
        if self.fn is not None:
            self.fn(pct, (self.prefix + text) if text else None)

    def part(self, a: float, b: float, prefix: str = "") -> Progress:
        """The sub-range a..b (fractions of this range) for a nested step."""
        span = self.hi - self.lo
        return Progress(self.fn, self.lo + span * a, self.lo + span * b, self.prefix + prefix)

    def each(self, items, text=None):
        """Iterate items, reporting before each one: text(item, i, n) -> str."""
        items = list(items)
        n = max(len(items), 1)
        for i, it in enumerate(items):
            self(i / n, text(it, i, len(items)) if callable(text) else text)
            yield self.part(i / n, (i + 1) / n), it
        self(1.0)

    def done(self, text: str | None = None):
        self(1.0, text)


def label(pct: float, text: str) -> str:
    """The text both apps show beside (or instead of) the bar: "Rebuilding terrain… 42%"."""
    return f"{text}  {int(round(pct))}%" if text else f"{int(round(pct))}%"
