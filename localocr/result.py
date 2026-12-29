"""What an engine returns for one page."""
from dataclasses import dataclass, field


@dataclass
class Line:
    text: str
    box: list  # four [x, y] corners in image pixels, clockwise from top-left
    score: float = None  # 0-1, or None when the engine doesn't say


@dataclass
class Page:
    text: str
    engine: str
    number: int = 1
    seconds: float = 0.0
    lines: list = field(default_factory=list)  # [Line]; empty for engines that return only text
    note: str = ""  # e.g. "Claude failed (...); read on this computer instead"
    error: str = ""
    format: str = "text"
    size: tuple = None  # of the picture that was read; what the boxes in ``lines`` refer to
    layouts: dict = field(default_factory=dict)  # {joined?: text}, for engines that say where lines are

    def relayout(self, join_lines):
        self.text = self.layouts.get(bool(join_lines), self.text)

    @property
    def confidence(self):
        if not self.lines or any(line.score is None for line in self.lines):
            return None
        weight = sum(len(line.text) for line in self.lines) or 1
        return sum(line.score * len(line.text) for line in self.lines) / weight

    def to_dict(self):
        out = {"page": self.number, "text": self.text, "engine": self.engine,
               "seconds": round(self.seconds, 2)}
        if self.lines:
            if self.confidence is not None:
                out["confidence"] = round(self.confidence, 4)
            out["lines"] = [{"text": line.text, "score": None if line.score is None else round(float(line.score), 4),
                             "box": [[round(float(x), 1), round(float(y), 1)] for x, y in line.box]}
                            for line in self.lines]
        if self.note:
            out["note"] = self.note
        if self.error:
            out["error"] = self.error
        return out


def join_pages(pages):
    return "\n\n".join(p.text.strip("\n") for p in pages if p.text.strip())
