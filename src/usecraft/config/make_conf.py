"""Safe editing of literal USE assignments in make.conf."""

import re
from dataclasses import dataclass, replace
from typing import Collection, Dict, List, Sequence, Tuple

from usecraft.config.document import LineDocument, split_line_ending
from usecraft.models import FlagSetting


_ASSIGNMENT_RE = re.compile(
    r"^(?P<leading>\s*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<before_eq>\s*)="
    r"(?P<after_eq>\s*)(?P<rhs>.*)$"
)
_EXPORT_RE = re.compile(r"^\s*export\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+-]*$")
_SPECIAL_WILDCARD = "*"
_SHELL_CHARACTERS = frozenset("$`\\;|&<>")


class UnsupportedConfigSyntax(ValueError):
    """Raised when a managed make.conf assignment cannot be safely edited."""


@dataclass(frozen=True)
class _Assignment:
    line_indices: Tuple[int, ...]
    variable: str
    prefix: str
    value_leading: str
    quote: str
    inner_leading: str
    line_indents: Tuple[str, ...]
    inner_trailing: str
    value_trailing: str
    comment: str
    line_endings: Tuple[str, ...]
    capacities: Tuple[int, ...]
    settings: Tuple[FlagSetting, ...]

    def render(self, values: Sequence[FlagSetting]) -> Tuple[str, ...]:
        tokens = [_serialize_setting(value) for value in values]
        lines = _distribute(tokens, self.capacities)
        rendered = []
        last = len(lines) - 1
        for index, line_tokens in enumerate(lines):
            body = " ".join(line_tokens)
            if last == 0:
                content = (
                    self.prefix
                    + self.value_leading
                    + self.quote
                    + self.inner_leading
                    + body
                    + self.inner_trailing
                    + self.quote
                    + self.value_trailing
                    + self.comment
                )
            elif index == 0:
                content = (
                    self.prefix
                    + self.value_leading
                    + self.quote
                    + self.inner_leading
                    + body
                )
            elif index == last:
                content = (
                    self.line_indents[index]
                    + body
                    + self.inner_trailing
                    + self.quote
                    + self.value_trailing
                    + self.comment
                )
            else:
                content = self.line_indents[index] + body
            rendered.append(content + self.line_endings[index])
        return tuple(rendered)


class MakeConfDocument:
    """A parsed make.conf document with only literal target assignments editable."""

    def __init__(
        self,
        document: LineDocument,
        managed_variables: Collection[str],
        assignments: Dict[str, _Assignment],
    ):
        self._document = document
        self._managed_variables = frozenset(managed_variables)
        self._assignments = assignments

    def values(self, variable: str) -> Tuple[FlagSetting, ...]:
        assignment = self._assignments.get(variable)
        return assignment.settings if assignment is not None else ()

    def set_values(self, variable: str, values: Sequence[FlagSetting]) -> str:
        if variable not in self._managed_variables:
            raise UnsupportedConfigSyntax(
                "Variable {!r} is not managed by this editor".format(variable)
            )
        for value in values:
            _validate_setting(value)

        assignment = self._assignments.get(variable)
        if assignment is not None:
            rendered = assignment.render(values)
            self._document.replace_lines(
                assignment.line_indices[0],
                len(assignment.line_indices),
                rendered,
            )
            self._assignments[variable] = replace(
                assignment,
                settings=tuple(values),
            )
        else:
            line = '{}="{}"'.format(
                variable,
                " ".join(_serialize_setting(value) for value in values),
            )
            self._document.append_line(line)
            line_index = len(self._document.lines()) - 1
            assignment, _ = _parse_assignment_block(
                self._document.lines(),
                line_index,
                variable,
            )
            self._assignments[variable] = assignment
        return self._document.render()


def parse_make_conf(
    text: str,
    managed_variables: Collection[str],
) -> MakeConfDocument:
    """Parse supported literal assignments, including multiline quoted values."""
    document = LineDocument(text)
    assignments: Dict[str, _Assignment] = {}
    variables = frozenset(managed_variables)
    lines = document.lines()
    line_index = 0
    while line_index < len(lines):
        content, _ = split_line_ending(lines[line_index])
        match = _ASSIGNMENT_RE.match(content)
        if match is None:
            _reject_unsupported_target_assignment(content, variables, line_index)
            line_index += 1
            continue

        variable = match.group("name")
        if variable not in variables:
            line_index += 1
            continue
        if variable in assignments:
            raise UnsupportedConfigSyntax(
                "Duplicate assignment for {} on line {}".format(
                    variable, line_index + 1
                )
            )
        assignment, end_index = _parse_assignment_block(
            lines,
            line_index,
            variable,
        )
        assignments[variable] = assignment
        line_index = end_index + 1

    return MakeConfDocument(document, variables, assignments)


def _reject_unsupported_target_assignment(
    line: str,
    variables: Collection[str],
    line_index: int,
) -> None:
    export_match = _EXPORT_RE.match(line)
    if export_match and export_match.group("name") in variables:
        variable = export_match.group("name")
        raise UnsupportedConfigSyntax(
            "Unsupported export assignment for {} on line {}".format(
                variable, line_index + 1
            )
        )

    for variable in variables:
        malformed = re.match(
            r"^\s*{}\s*(?:\+|:|\?)=".format(re.escape(variable)),
            line,
        )
        if malformed:
            raise UnsupportedConfigSyntax(
                "Unsupported assignment operator for {} on line {}".format(
                    variable, line_index + 1
                )
            )


def _parse_assignment_block(
    lines: Sequence[str],
    line_index: int,
    expected_variable: str,
) -> Tuple[_Assignment, int]:
    content, line_ending = split_line_ending(lines[line_index])
    match = _ASSIGNMENT_RE.match(content)
    if match is None or match.group("name") != expected_variable:
        raise UnsupportedConfigSyntax(
            "Unsupported assignment for {} on line {}".format(
                expected_variable, line_index + 1
            )
        )

    prefix = content[: match.start("rhs")]
    rhs = match.group("rhs")
    value_leading = rhs[: len(rhs) - len(rhs.lstrip())]
    trimmed = rhs.lstrip()
    if not trimmed:
        return _unquoted_assignment(
            lines,
            line_index,
            expected_variable,
            prefix,
            value_leading,
            "",
            line_ending,
        )

    quote = trimmed[0] if trimmed[0] in ("'", '"') else ""
    if not quote:
        value_text, comment = _split_comment(trimmed, expected_variable, line_index)
        return _unquoted_assignment(
            lines,
            line_index,
            expected_variable,
            prefix,
            value_leading,
            value_text,
            line_ending,
            comment,
        )

    inner_parts = [trimmed[1:]]
    line_endings = [line_ending]
    closing_index = None
    closing_offset = None

    first_part = inner_parts[0]
    closing_offset = _closing_quote_offset(first_part, quote)
    if closing_offset is not None:
        closing_index = line_index
    else:
        for candidate in range(line_index + 1, len(lines)):
            candidate_content, candidate_ending = split_line_ending(lines[candidate])
            if any(character in candidate_content for character in _SHELL_CHARACTERS):
                raise _syntax_error(
                    expected_variable,
                    line_index,
                    "shell expansion or operator",
                )
            inner_parts.append(candidate_content)
            line_endings.append(candidate_ending)
            closing_offset = _closing_quote_offset(candidate_content, quote)
            if closing_offset is not None:
                closing_index = candidate
                break

    if closing_index is None:
        raise _syntax_error(
            expected_variable,
            line_index,
            "unterminated quoted value",
        )

    if any(character in part for part in inner_parts for character in _SHELL_CHARACTERS):
        raise _syntax_error(
            expected_variable,
            line_index,
            "shell expansion or operator",
        )

    first_inner = inner_parts[0]
    last_inner = inner_parts[-1]
    if closing_index == line_index:
        before_quote = first_inner[:closing_offset]
        after_quote = first_inner[closing_offset + 1 :]
    else:
        before_quote = last_inner[:closing_offset]
        after_quote = last_inner[closing_offset + 1 :]

    inner_leading = (
        before_quote[: len(before_quote) - len(before_quote.lstrip())]
        if closing_index == line_index
        else first_inner[: len(first_inner) - len(first_inner.lstrip())]
    )
    inner_trailing = before_quote[len(before_quote.rstrip()) :]
    trailing_text, comment = _split_trailing(after_quote, expected_variable, line_index)

    token_parts = []
    capacities = []
    line_indents = []
    for part_index, part in enumerate(inner_parts):
        absolute_index = line_index + part_index
        if part_index == 0:
            text = part if closing_index != line_index else part[:closing_offset]
            indent = ""
        elif absolute_index == closing_index:
            text = part[:closing_offset]
            indent = part[: len(part) - len(part.lstrip())]
        else:
            text = part
            indent = part[: len(part) - len(part.lstrip())]
        line_indents.append(indent)
        capacities.append(len(text.split()))
        token_parts.extend(text.split())

    settings = tuple(
        _parse_setting(token, expected_variable, line_index)
        for token in token_parts
    )
    assignment = _Assignment(
        line_indices=tuple(range(line_index, closing_index + 1)),
        variable=expected_variable,
        prefix=prefix,
        value_leading=value_leading,
        quote=quote,
        inner_leading=inner_leading,
        line_indents=tuple(line_indents),
        inner_trailing=inner_trailing,
        value_trailing=trailing_text,
        comment=comment,
        line_endings=tuple(line_endings),
        capacities=tuple(capacities),
        settings=settings,
    )
    return assignment, closing_index


def _unquoted_assignment(
    lines: Sequence[str],
    line_index: int,
    expected_variable: str,
    prefix: str,
    value_leading: str,
    value_text: str,
    line_ending: str,
    comment: str = "",
) -> Tuple[_Assignment, int]:
    trimmed = value_text.strip()
    value_trailing = value_text[len(value_text.rstrip()) :]
    if any(character in trimmed for character in _SHELL_CHARACTERS):
        raise _syntax_error(
            expected_variable,
            line_index,
            "shell expansion or operator",
        )
    if any(character in trimmed for character in ("'", '"')):
        raise _syntax_error(
            expected_variable,
            line_index,
            "unbalanced quotes",
        )
    settings = tuple(
        _parse_setting(token, expected_variable, line_index)
        for token in trimmed.split()
    )
    assignment = _Assignment(
        line_indices=(line_index,),
        variable=expected_variable,
        prefix=prefix,
        value_leading=value_leading,
        quote="",
        inner_leading="",
        line_indents=("",),
        inner_trailing="",
        value_trailing=value_trailing,
        comment=comment,
        line_endings=(line_ending,),
        capacities=(len(settings),),
        settings=settings,
    )
    return assignment, line_index


def _closing_quote_offset(text: str, quote: str):
    for index, character in enumerate(text):
        if character == quote:
            return index
    return None


def _split_trailing(
    after_quote: str,
    variable: str,
    line_index: int,
) -> Tuple[str, str]:
    trailing = after_quote[: len(after_quote) - len(after_quote.lstrip())]
    remainder = after_quote[len(trailing) :]
    if not remainder:
        return trailing, ""
    if not remainder.startswith("#"):
        raise _syntax_error(
            variable,
            line_index,
            "unexpected text after closing quote",
        )
    return trailing, remainder


def _split_comment(rhs: str, variable: str, line_index: int) -> Tuple[str, str]:
    quote = ""
    for index, character in enumerate(rhs):
        if character == "\\":
            raise _syntax_error(variable, line_index, "continuation or escape")
        if quote:
            if character == quote:
                quote = ""
            continue
        if character in ("'", '"'):
            quote = character
        elif character == "#" and (index == 0 or rhs[index - 1].isspace()):
            return rhs[:index], rhs[index:]
    if quote:
        raise _syntax_error(variable, line_index, "unbalanced quotes")
    return rhs, ""


def _distribute(tokens: Sequence[str], capacities: Sequence[int]) -> List[List[str]]:
    remaining = list(tokens)
    result = []
    capacity_indices = [index for index, capacity in enumerate(capacities) if capacity]
    last_capacity = capacity_indices[-1] if capacity_indices else len(capacities) - 1
    for index, capacity in enumerate(capacities):
        if index == last_capacity:
            take = len(remaining)
        else:
            take = min(capacity, len(remaining))
        result.append(remaining[:take])
        remaining = remaining[take:]
    return result


def _parse_setting(token: str, variable: str, line_index: int) -> FlagSetting:
    if token == "-*":
        return FlagSetting("*", False)
    if token.startswith("-"):
        name, enabled = token[1:], False
    elif token.startswith("+"):
        name, enabled = token[1:], True
    else:
        name, enabled = token, True
    if name != _SPECIAL_WILDCARD and not _TOKEN_RE.fullmatch(name):
        raise _syntax_error(variable, line_index, "invalid flag token {!r}".format(token))
    if name == _SPECIAL_WILDCARD and enabled:
        raise _syntax_error(variable, line_index, "invalid positive wildcard")
    return FlagSetting(name, enabled)


def _serialize_setting(setting: FlagSetting) -> str:
    if setting.name == _SPECIAL_WILDCARD:
        if setting.enabled:
            raise UnsupportedConfigSyntax("The wildcard USE token cannot be enabled")
        return "-*"
    _validate_setting(setting)
    return setting.name if setting.enabled else "-" + setting.name


def _validate_setting(setting: FlagSetting) -> None:
    if setting.name == _SPECIAL_WILDCARD and not setting.enabled:
        return
    if not _TOKEN_RE.fullmatch(setting.name):
        raise UnsupportedConfigSyntax(
            "Invalid USE flag name: {!r}".format(setting.name)
        )


def _syntax_error(variable: str, line_index: int, reason: str) -> UnsupportedConfigSyntax:
    return UnsupportedConfigSyntax(
        "Unsupported {} assignment on line {}: {}".format(
            variable,
            line_index + 1,
            reason,
        )
    )
