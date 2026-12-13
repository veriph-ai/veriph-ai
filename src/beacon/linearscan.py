"""A small regex-shaped matcher whose time grows with the length of the text.

Python's `re` backtracks: a pattern with runs of optional spaces next to each other can
try every way of splitting a run of spaces among them, and a planted run of spaces then
takes seconds or minutes. This matcher holds a pattern as a tree (characters, sequences,
alternatives, optional parts, greedy or lazy repeats), compiles it to a few instructions,
and explores each (place in the pattern, place in the text) pair once, so the work is
bounded by the pattern's size times the text's length.

It takes the same first match at each start as `re` (leftmost first, greedy before lazy),
because it tries alternatives in the same order and never revisits a pair that already
failed. It has no captures, no backreferences and no lookaround, and a pattern must not
hold a repeat whose body can match the empty string.

`quote_integrity` holds its own copy of this engine for the quotation header step; this
module serves `textutil`, which `quote_integrity` imports.
"""

from __future__ import annotations

import re
from functools import cache, lru_cache


@cache
def char_class(pattern: str, ci: bool):
    """A one-character test, by `re.fullmatch` on that character, so its meaning is `re`'s."""
    rx = re.compile(pattern, re.I if ci else 0)
    return lru_cache(maxsize=4096)(lambda c: rx.fullmatch(c) is not None)


def char(pattern: str, ci: bool = True):
    return ("c", char_class(pattern, ci))


def lit(text: str, ci: bool = True):
    return ("s", tuple(char(re.escape(ch), ci) for ch in text))


def seq(*parts):
    return ("s", parts)


def alt(*parts):
    return ("a", parts)


def star(p, lazy: bool = False):
    return ("*", p, lazy)


def plus(p):
    return seq(p, star(p))


def opt(p):
    return ("?", p)


def rep(p, lo: int, hi: int):
    tail = None
    for _ in range(hi - lo):
        tail = opt(seq(p, tail) if tail else p)
    return seq(*([p] * lo + ([tail] if tail else [])))


class _Prog:
    """Instructions: ('c', test), ('split', x, y) trying x first, ('jmp', x), ('m',)."""

    def __init__(self, node):
        self.code: list = []
        self._emit(node)
        self.code.append(("m",))

    def _emit(self, n):
        k = n[0]
        code = self.code
        if k == "c":
            code.append(n)
        elif k == "s":
            for p in n[1]:
                self._emit(p)
        elif k == "a":
            jumps = []
            for i, p in enumerate(n[1]):
                if i < len(n[1]) - 1:
                    at = len(code)
                    code.append(None)
                    self._emit(p)
                    jumps.append(len(code))
                    code.append(None)
                    code[at] = ("split", at + 1, len(code))
                else:
                    self._emit(p)
            for j in jumps:
                code[j] = ("jmp", len(code))
        elif k == "?":
            at = len(code)
            code.append(None)
            self._emit(n[1])
            code[at] = ("split", at + 1, len(code))
        elif k == "*":
            at = len(code)
            code.append(None)
            self._emit(n[1])
            code.append(("jmp", at))
            code[at] = ("split", len(code), at + 1) if n[2] else ("split", at + 1, len(code))
        else:  # pragma: no cover
            raise ValueError(k)

    def run(self, s: str, start: int, seen: set) -> int:
        """The end of the first match at `start`, or -1.

        `seen` holds the (pc, pos) pairs already explored. With no captures and no empty
        repeats, a pair reached again cannot lead to a match its first visit missed."""
        code, n = self.code, len(s)
        stack = [(0, start)]
        while stack:
            pc, pos = stack.pop()
            while True:
                if (pc, pos) in seen:
                    break
                seen.add((pc, pos))
                op = code[pc]
                k = op[0]
                if k == "c":
                    if pos < n and op[1](s[pos]):
                        pc, pos = pc + 1, pos + 1
                        continue
                    break
                if k == "split":
                    stack.append((op[2], pos))
                    pc = op[1]
                    continue
                if k == "jmp":
                    pc = op[1]
                    continue
                return pos  # "m"
        return -1


class Span:
    """A match: `start`, `end`, `span` and `group(0)`, as a `re.Match` gives them."""

    __slots__ = ("_a", "_b", "_s")

    def __init__(self, s: str, a: int, b: int):
        self._s, self._a, self._b = s, a, b

    def start(self) -> int:
        return self._a

    def end(self) -> int:
        return self._b

    def span(self) -> tuple[int, int]:
        return self._a, self._b

    def group(self, i: int = 0) -> str:
        if i != 0:
            raise IndexError("no such group")
        return self._s[self._a : self._b]


class LinearScanner:
    """`search`, `finditer`, `findall` and `sub` for a pattern tree, in time linear in the text.

    `start` is a regex that finds every place a match can begin: it must match at each
    such place, and it is searched forward, so it should be short and cheap."""

    def __init__(self, node, start: re.Pattern[str]):
        self._prog = _Prog(node)
        self._start = start

    def spans(self, s: str):
        pos, seen = 0, set()
        while True:
            m = self._start.search(s, pos)
            if m is None:
                return
            at = m.start()
            end = self._prog.run(s, at, seen)
            if end < 0:
                pos = at + 1
                continue
            yield at, end
            seen = set()
            pos = end

    def finditer(self, s: str):
        return (Span(s, a, b) for a, b in self.spans(s))

    def search(self, s: str) -> Span | None:
        return next(self.finditer(s), None)

    def findall(self, s: str) -> list[str]:
        return [s[a:b] for a, b in self.spans(s)]

    def sub(self, repl: str, s: str) -> str:
        out, pos = [], 0
        for a, b in self.spans(s):
            out.append(s[pos:a])
            out.append(repl)
            pos = b
        out.append(s[pos:])
        return "".join(out)
