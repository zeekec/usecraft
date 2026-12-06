"""Small line-preserving text document primitive."""

from typing import List, Sequence, Tuple


def split_line_ending(line: str) -> Tuple[str, str]:
    """Return a line's content and its original line ending."""
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n") or line.endswith("\r"):
        return line[:-1], line[-1:]
    return line, ""


class LineDocument:
    """Mutable lines that retain each line's original ending."""

    def __init__(self, text: str):
        self._lines: List[str] = text.splitlines(keepends=True)
        self._default_ending = self._find_default_ending()

    def _find_default_ending(self) -> str:
        for line in self._lines:
            _, ending = split_line_ending(line)
            if ending:
                return ending
        return "\n"

    def lines(self) -> List[str]:
        return list(self._lines)

    def replace_line(self, index: int, line: str) -> None:
        self._lines[index] = line

    def replace_lines(self, start: int, count: int, replacement: Sequence[str]) -> None:
        self._lines[start : start + count] = list(replacement)

    def append_line(self, line: str) -> None:
        if self._lines and not split_line_ending(self._lines[-1])[1]:
            self._lines[-1] += self._default_ending
        self._lines.append(line + self._default_ending)

    def render(self) -> str:
        return "".join(self._lines)
