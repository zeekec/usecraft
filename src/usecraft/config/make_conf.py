"""Safe editing of literal USE assignments in make.conf."""

import re
from dataclasses import dataclass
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
    line_index: int
    variable: str
    prefix: str
    value_leading: str
    quote: str
    inner_leading: str
    inner_trailing: str
    value_trailing: str
    comment: str
    line_ending: str
    settings: Tuple[FlagSetting, ...]

    def render(self, values: Sequence[FlagSetting]) -> str:
        tokens = " ".join(_serialize_setting(value) for value in values)
        content = self.inner_leading + tokens + self.inner_trailing
        if self.quote:
            content = self.quote + content + self.quote
        return (
            self.prefix
            + self.value_leading
            + content
            + self.value_trailing
            + self.comment
            + self.line_ending
        )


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
            self._document.replace_line(
                assignment.line_index,
                assignment.render(values),
            )
            updated_line = self._document.lines()[assignment.line_index]
            self._assignments[variable] = _parse_assignment_line(
                updated_line,
                assignment.line_index,
                variable,
            )
        else:
            line = '{}="{}"'.format(
                variable,
                " ".join(_serialize_setting(value) for value in values),
            )
            self._document.append_line(line)
            line_index = len(self._document.lines()) - 1
            self._assignments[variable] = _parse_assignment_line(
                self._document.lines()[line_index],
                line_index,
                variable,
            )
        return self._document.render()


def parse_make_conf(
    text: str,
    managed_variables: Collection[str],
) -> MakeConfDocument:
    """Parse only supported, single-line literal assignments for managed names."""
    document = LineDocument(text)
    assignments: Dict[str, _Assignment] = {}
    variables = frozenset(managed_variables)

    for line_index, line in enumerate(document.lines()):
        content, _ = split_line_ending(line)
        match = _ASSIGNMENT_RE.match(content)
        if match is None:
            _reject_unsupported_target_assignment(content, variables, line_index)
            continue

        variable = match.group("name")
        if variable not in variables:
            continue
        if variable in assignments:
            raise UnsupportedConfigSyntax(
                "Duplicate assignment for {} on line {}".format(
                    variable, line_index + 1
                )
            )
        assignments[variable] = _parse_assignment_line(line, line_index, variable)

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


def _parse_assignment_line(
    line: str,
    line_index: int,
    expected_variable: str,
) -> _Assignment:
    content, line_ending = split_line_ending(line)
    match = _ASSIGNMENT_RE.match(content)
    if match is None or match.group("name") != expected_variable:
        raise UnsupportedConfigSyntax(
            "Unsupported assignment for {} on line {}".format(
                expected_variable, line_index + 1
            )
        )

    rhs = match.group("rhs")
    value_text, comment = _split_comment(rhs, expected_variable, line_index)
    value_leading = value_text[: len(value_text) - len(value_text.lstrip())]
    trimmed = value_text.strip()
    value_trailing = value_text[len(value_text.rstrip()) :]
    quote = ""
    inner_leading = ""
    inner_trailing = ""

    if trimmed.startswith(("'", '"')):
        quote = trimmed[0]
        if len(trimmed) < 2 or trimmed[-1] != quote:
            raise _syntax_error(expected_variable, line_index, "unbalanced quotes")
        inner = trimmed[1:-1]
        inner_leading = inner[: len(inner) - len(inner.lstrip())]
        inner_trailing = inner[len(inner.rstrip()) :]
        value = inner.strip()
        if quote in value:
            raise _syntax_error(expected_variable, line_index, "nested quote")
    else:
        value = trimmed
        if "'" in value or '"' in value:
            raise _syntax_error(expected_variable, line_index, "unbalanced quotes")

    if any(character in value for character in _SHELL_CHARACTERS):
        raise _syntax_error(
            expected_variable,
            line_index,
            "shell expansion or operator",
        )
    if value and "#" in value:
        raise _syntax_error(expected_variable, line_index, "invalid flag token")

    settings = tuple(_parse_setting(token, expected_variable, line_index) for token in value.split())
    prefix = content[: match.start("rhs")]
    return _Assignment(
        line_index=line_index,
        variable=expected_variable,
        prefix=prefix,
        value_leading=value_leading,
        quote=quote,
        inner_leading=inner_leading,
        inner_trailing=inner_trailing,
        value_trailing=value_trailing,
        comment=comment,
        line_ending=line_ending,
        settings=settings,
    )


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
