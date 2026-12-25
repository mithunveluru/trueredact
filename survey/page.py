"""Shared vocabulary and helpers for the layouts of both sets."""

import random
from dataclasses import dataclass, field

from .draw import BLACK, Sheet, Text, has_glyphs, width


@dataclass
class Words:
    names: list
    lines: list
    """Filler with nothing hidden in it."""
    sentences: list
    """One {n} each, always with a space or the line end on both sides."""
    fonts: list
    sizes: list
    script: str = "latin"


@dataclass
class Plan:
    """A sheet and its answer, fixed before anything is drawn."""

    sheet: Sheet
    verdict: str
    text: str | None
    why: str
    hide: list = field(default_factory=list)
    """Boxes that must look like one flat colour once drawn, checked after building."""
    accept: tuple = ()
    """Other verdicts that would also be honest."""
    only: tuple = ()
    """Libraries to use. Empty means a rotating choice."""
    code: str | None = None
    script: str = "latin"
    place: list = field(default_factory=list)
    """Boxes of the text the answer is about, when it cannot be found by its words."""
    bare: Sheet | None = None
    """The same text with nothing over it, when that is more than leaving out the marks."""
    labels: list = field(default_factory=list)
    """Text that belongs to the cover, not to the page under it."""
    after: object = None
    """Work on the finished file: form fields and layers."""


class Pad:
    """Writes lines down a page."""

    def __init__(
        self, rng: random.Random, words: Words, size=None, font=None, margin=50
    ):
        self.rng, self.words, self.margin = rng, words, margin
        self.font = font or rng.choice(words.fonts)
        self.size = size or rng.choice(words.sizes)
        self.sheet = Sheet()
        self.y = 60 + self.size
        self.lead = rng.uniform(1.3, 1.6)
        self._names = rng.sample(words.names, len(words.names))

    def name(self):
        return self._names.pop()

    def line(self, s, x=None, color=BLACK, size=None, font=None, **kw):
        x = self.margin if x is None else x
        font, size = font or self.font, size or self.size
        assert has_glyphs(font, s), (font, s)
        room = self.sheet.size[0] - 25 - x
        size = round(min(size, size * room / width(font, size, s)), 2)
        t = self.sheet.add(Text(x, round(self.y, 2), s, font, size, color, **kw))
        self.y += self.size * self.lead
        return t

    def filler(self, n=2):
        for _ in range(n):
            if self.y < 780:
                self.line(self.rng.choice(self.words.lines))

    def sentence(self, name=None, **kw):
        name = name or self.name()
        t = self.line(self.rng.choice(self.words.sentences).format(n=name), **kw)
        return t, name

    def pad(self, t):
        """Slack a person leaves around a name without touching its neighbours."""
        return (
            self.rng.uniform(0.03, 0.2) * t.size,
            self.rng.uniform(0.05, 0.2) * t.size,
        )


def shrink(box, by=0.6):
    x0, y0, x1, y1 = box
    return (x0 + by, y0 + by, x1 - by, y1 - by)
