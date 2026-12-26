"""Record which in-game checks were run on a package, so publish.py can warn about an untested one.

  checks.py new SEL --row "F6: Hold a two-handed item" [--row ...]
                    [--testing TESTING.md --ids F6,U0] [--force]
                             Write the record for the package now in LocalMods, every check not run.
  checks.py new SEL --again [--force]
                             The same checks once more, all not run, for a package that changed.
  checks.py status SEL       Say whether the checks are complete, and list each open or failed one.

SEL is a selector as in publish.py. --mod-dir LOCALMODS_FOLDER names the package when several match.
The record is `<prefix> - in-game checks <version>.md` in the mod's text folder. It holds the
package's hash, so any later change to an uploaded file asks for a new record, and the ids of its
checks, so a row cannot go missing. --testing takes checks from a test script's Markdown tables that
have a `#` column: the "Area" and "Do" cells, or every cell after the id in a table without them. The
record then also lists the script's checks that were left out: which of those say they were never run
in game, and which stand under a text that says so for some or all of its section.
A person marks the rows in the file: no command here marks one as passed or skipped. `new` refuses to
replace a record that has a marked row unless --force is given.
publish.py shows whatever is missing here as a warning and uploads all the same.

Usage: python -I checks.py new|status SEL [options] [--config FILE]
Exit codes: 0 written, or the checks are complete; 1 not complete, or a marked record was kept;
2 usage, config or read error.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import layout
import screens

NOT_RUN, PASSED, FAILED, SKIPPED = " ", "x", "fail", "skip"
MARKS = (NOT_RUN, PASSED, FAILED, SKIPPED)
FILELIST = "filelist.xml"
# Root attributes of filelist.xml that a publish, or a first upload that failed halfway, rewrites.
REWRITTEN = (
    "name", "modversion", "gameversion", "steamworkshopid", "expectedhash", "installtime",
)  # fmt: skip

_PACKAGE = re.compile(r"^Package: sha256:(?P<hash>[0-9a-f]{64})$")
_GAME = re.compile(rf"^Game: (?P<version>{layout.VERSION})$")
_CHECKS = re.compile(r"^Checks: (?P<idents>\S.*)$")
_LEFT_OUT = re.compile(r"^Not included: (?P<idents>\S.*)$")
_NEVER_RUN = re.compile(r"^Not included, never run in game: (?P<idents>\S.*)$")
_MAYBE_RUN = re.compile(r"^Not included, maybe never run in game: (?P<idents>\S.*)$")
_ROW = re.compile(r"^- \[(?P<mark>[^\]]*)\] (?P<ident>[^\s:|,]+): (?P<text>\S.*)$")
_HEADING = re.compile(r"^#{1,6}(?:\s|$)")
# A check in any list style, to find one that was commented out.
_LIKE_ROW = re.compile(r"^(?:[-*+]\s*)?\[[^\]]*\]\s*[^\s:|,]+\s*:")
_NOTE_SIGNS = re.compile(r"^[>#\s]+")
_IDENT = re.compile(r"[^\s:|,]+")
_CELL_END = re.compile(r"(?<!\\)\|")
_RULE_CELL = re.compile(r":?-+:?")
_NUMBERED = re.compile(r"(?P<part>.*?)(?P<number>0|[1-9]\d*)")
# How a test script says a check, or some checks of a section, were not run in the game. It is read
# widely: naming a check too many costs a glance, and missing one hides it. "does not run" is about
# something else. Markdown signs and line breaks are taken out first (_plain).
_DONE = r"(?:run|tested|tried|checked|played|confirmed|verified)"
_SAYS_NOT_RUN = re.compile(
    r"(?<!do )(?<!does )(?<!will )(?<!can )(?<!could )(?<!must )(?<!should )(?<!would )"
    rf"\b(?:not|never) {_DONE}\b"
    rf"|(?:\bnot|\bnever|n't) (?:yet )?been (?:{_DONE}|called)\b"
    rf"|(?:\bnot yet|\byet to be|\b(?:is|are|was|were)n't(?: yet)?) (?:{_DONE}|called)\b"
    r"|\buntested\b"
    r"|\bno (?:other )?(?:row|check)s? (?:is|are|was|were|has been|have been) confirmed\b"
    rf"|\bnone (?:of|is|are|was|were|has|have)\b[^.]{{0,60}}\b{_DONE}\b",
    re.IGNORECASE,
)
NO_IDENTS = "none"
NO_SCRIPT = "unknown (no test script given)"
FORMS = (
    "a check is '- [ ] ID: text' (not run), '- [x] ID: text' (passed), '- [fail] ID: text' or "
    "'- [skip] ID: text | reason'; other lines are headings (#), notes (>), Package:, Game:, "
    "Checks: and Not included:"
)


@dataclass(frozen=True)
class Check:
    """One row of a record."""

    ident: str
    text: str
    mark: str = NOT_RUN
    reason: str = ""


@dataclass(frozen=True)
class Record:
    """A record file: the package hash and game version it was made for, and its rows.

    left_out holds the test script's checks that are not rows here, or None when no script was
    given; never_run holds those of them that say they were never run in game, and maybe_run those
    whose section says it of some or all of its checks.
    """

    package: str
    game: str
    rows: list[Check]
    left_out: list[str] | None = None
    never_run: list[str] = field(default_factory=list)
    maybe_run: list[str] = field(default_factory=list)

    def marked(self, mark: str) -> list[Check]:
        """Return the rows carrying `mark`."""
        return [row for row in self.rows if row.mark == mark]


class MalformedRecordError(layout.LayoutError):
    """A record breaks a rule of its format. `rows` holds the checks that could still be read."""

    def __init__(self, message: str, rows: list[Check]) -> None:
        super().__init__(message)
        self.rows = rows


@dataclass
class Verdict:
    """What a mod's record says about the package.

    `failed` and `problems` say why its checks are not complete; they warn and never stop an upload.
    `unreadable` is set when the package itself cannot be read, which does stop one.
    `outdated` is True when the record was made for another state of the package.
    """

    command: str
    path: Path | None = None
    record: Record | None = None
    failed: list[Check] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unreadable: str | None = None
    outdated: bool = False

    @property
    def complete(self) -> bool:
        """True when a person ran the checks on exactly this package and none failed."""
        return not (self.failed or self.problems or self.unreadable)

    def state(self) -> str:
        """Return the verdict in a few words, for a heading."""
        if self.failed:
            return "in-game checks FAILED"
        return f"in-game checks {'complete' if self.complete else 'not complete'}"

    def alerts(self) -> list[str]:
        """Return a labelled line for each failed row, then one for each other problem."""
        return [
            f"CHECK FAILED: {row.ident}: {row.text}"
            + (f" | {row.reason}" if row.reason else "")
            for row in self.failed
        ] + [f"CHECKS WARNING: {problem}" for problem in self.problems]

    def summary(self) -> list[str]:
        """Return the counts, every skipped row and the checks left out, as printable lines."""
        if self.record is None:
            return ["checks: no usable record"]
        skipped = self.record.marked(SKIPPED)
        counts = f"{len(self.record.marked(PASSED))} passed, {len(skipped)} skipped"
        for mark, word in ((FAILED, "FAILED"), (NOT_RUN, "not run")):
            if rows := self.record.marked(mark):
                counts += f", {len(rows)} {word}"
        if self.outdated:
            counts += " - on an earlier state of the package, not on this one"
        return [
            f"checks: {counts}",
            *(f"    skipped {r.ident}: {r.text} | {r.reason}" for r in skipped),
            *self.left_out(),
        ]

    def left_out(self) -> list[str]:
        """Return the checks the record leaves out, those never run in game first and in full."""
        if self.record is None or self.record.left_out is None:
            return [f"not included: {NO_SCRIPT}"]
        never, maybe = self.record.never_run, self.record.maybe_run
        rest = [i for i in self.record.left_out if i not in never and i not in maybe]
        return [
            f"not included, never run in game: {len(never)} ({_listed(never)})",
            (
                f"not included, maybe never run in game (their section says so): {len(maybe)} "
                f"({_listed(id_ranges(maybe))})"
            ),
            f"not included, others: {len(rest)} ({_listed(id_ranges(rest))})",
        ]


# The package


def staged_files(folder: Path, base: str = "") -> Iterator[tuple[str, Path]]:
    """Yield (relative path with `/`, path) for each file an upload stages, in no set order.

    The same rule as Staging.CopyTree in the uploader: files and folders whose name starts with a
    dot are left out, and so are *.tmp files. Linked folders are followed, as it follows them.
    """
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            path = folder / entry.name
            if entry.is_dir():
                yield from staged_files(path, f"{base}{entry.name}/")
            elif not entry.name.lower().endswith(".tmp"):
                yield f"{base}{entry.name}", path


def package_hash(folder: Path) -> str:
    """Return the SHA-256 over the staged files' relative paths and bytes, in path order.

    The attributes publishing rewrites on the root of filelist.xml are left out, so the hash is the
    same before and after an upload. Raises OSError or ValueError when a file cannot be read.
    """
    total = hashlib.sha256()
    for name, path in sorted(staged_files(folder)):
        data = path.read_bytes()
        if name == FILELIST:
            text = layout.set_root_attributes(data.decode("utf-8"), {}, REWRITTEN)
            data = text.encode("utf-8")
        total.update(os.fsencode(name) + b"\0" + hashlib.sha256(data).digest())
    return total.hexdigest()


# The record


def record_name(prefix: str, version: str) -> str:
    """Return the record's file name for a package version.

    Raises layout.LayoutError when the version cannot be part of a file name.
    """
    name = f"{prefix} - {layout.CHECKS_KIND} {version}.md"
    parsed = layout.parse_draft(Path(name))
    if parsed is None or (parsed.prefix, parsed.version) != (prefix, version):
        raise layout.LayoutError(
            f"no record can be named for {prefix!r} version {version!r}: "
            "a file name cannot hold every character of this modversion"
        )
    return name


def _listed(idents: list[str]) -> str:
    return ", ".join(idents) or NO_IDENTS


def _split(listed: str) -> list[str]:
    if listed == NO_IDENTS:
        return []
    return [ident.strip() for ident in listed.split(",")]


def id_ranges(idents: list[str]) -> list[str]:
    """Shorten runs of three or more ids that count up by one: U1, U2, U3, U7b -> U1-U3, U7b."""
    runs: list[list[str]] = []
    last: tuple[str, int] | None = None
    for ident in idents:
        m = _NUMBERED.fullmatch(ident)
        this = (m.group("part"), int(m.group("number"))) if m is not None else None
        if last is not None and this == (last[0], last[1] + 1):
            runs[-1].append(ident)
        else:
            runs.append([ident])
        last = this
    out: list[str] = []
    for run in runs:
        out += [f"{run[0]}-{run[-1]}"] if len(run) > 2 else run
    return out


def format_record(title: str, record: Record) -> str:
    """Return the text of a new record: every row is written as not run, whatever its mark."""
    lines = [
        f"# In-game checks: {title}",
        "",
        "> A person marks each row after doing it in the game: [x] passed, [fail] failed, or",
        '> [skip] with the reason at the end of the row after " | ".',
        "> publish.py warns when a row is open or failed, when none passed, and when the package",
        "> changed after this file was made. Start your own notes with >.",
        "> Never remove or reword a row, or edit the lines below by hand: checks.py writes them.",
        "",
        f"Package: sha256:{record.package}",
        f"Game: {record.game}",
        f"Checks: {_listed([row.ident for row in record.rows])}",
    ]
    if record.left_out is None:
        lines.append(f"Not included: {NO_SCRIPT}")
    else:
        lines += [
            f"Not included, never run in game: {_listed(record.never_run)}",
            f"Not included, maybe never run in game: {_listed(record.maybe_run)}",
            f"Not included: {_listed(record.left_out)}",
        ]
    lines.append("")
    lines += [f"- [{NOT_RUN}] {row.ident}: {row.text}" for row in record.rows]
    return "\n".join(lines) + "\n"


def _parse_row(row: re.Match[str]) -> Check:
    mark, text, reason = row.group("mark"), row.group("text"), ""
    if mark == "X":
        mark = PASSED
    # What follows the last " | " is the person's own words, whatever the mark.
    # The space keeps an empty last part, so "a | b |" has no reason, instead of "b |".
    if " | " in f"{text} ":
        text, _, reason = (part.strip() for part in f"{text} ".rpartition(" | "))
    return Check(row.group("ident"), text, mark, reason)


def _row_differences(listed: list[str], rows: list[Check]) -> list[str]:
    """Say where the rows are not exactly the checks the record was made with."""
    here = [row.ident for row in rows]
    found = {
        "missing": [i for i in dict.fromkeys(listed) if i not in here],
        "extra": [i for i in dict.fromkeys(here) if i not in listed],
        "repeated": [i for i, n in Counter(here).items() if n > 1],
    }
    return [
        f"the rows are not those of its Checks: line ({what}: {', '.join(idents)})"
        for what, idents in found.items()
        if idents
    ]


def read_record(path: Path) -> Record:
    """Read a record file.

    Every line must be blank, a heading, a `>` note, one of the lines `new` writes, or a row, and
    the rows must be exactly those on the Checks line. A mistyped, commented-out or deleted row is
    an error and never a check that silently went missing.
    Raises layout.LayoutError when the file cannot be read, and MalformedRecordError when it breaks
    one of these rules.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError) as err:
        raise layout.LayoutError(f"cannot read {path}: {err}") from err
    single = {
        "Package: sha256:<hex>": _PACKAGE,
        "Game: <version>": _GAME,
        "Checks: <ids>": _CHECKS,
        "Not included: <ids>": _LEFT_OUT,
        "Not included, never run in game: <ids>": _NEVER_RUN,
        "Not included, maybe never run in game: <ids>": _MAYBE_RUN,
    }
    values: dict[str, list[str]] = {form: [] for form in single}
    rows: list[Check] = []
    wrong: list[str] = []
    for number, line in enumerate((raw.rstrip() for raw in lines), start=1):
        if not line:
            continue
        if line.startswith(">") or _HEADING.match(line):
            if _LIKE_ROW.match(_NOTE_SIGNS.sub("", line)):
                wrong.append(f"line {number} hides a check as a note: {line[:60]!r}")
        elif row := _ROW.match(line):
            check = _parse_row(row)
            if check.mark not in MARKS:
                wrong.append(f"line {number} has the unknown mark [{check.mark}]")
            rows.append(check)
        else:
            for form, pattern in single.items():
                if m := pattern.match(line):
                    values[form].append(m.group(1))
                    break
            else:
                wrong.append(f"line {number} is not a check: {line[:60]!r}")
    if wrong:
        wrong.append(FORMS)
    package, game, listed, left, never, maybe = values.values()
    if left == [NO_SCRIPT] and not never and not maybe:
        never, maybe = [NO_IDENTS], [NO_IDENTS]
    wrong += [
        f"it needs exactly one '{form}' line"
        for form, found in zip(single, (package, game, listed, left, never, maybe))
        if len(found) != 1
    ]
    if len(listed) == 1:
        wrong += _row_differences(_split(listed[0]), rows)
    if wrong:
        raise MalformedRecordError(
            f"{path.name} is malformed: {'; '.join(wrong)}", rows
        )
    left_out = None if left == [NO_SCRIPT] else _split(left[0])
    return Record(
        package[0], game[0], rows, left_out, _split(never[0]), _split(maybe[0])
    )


def new_command(selector: str, mod_dir: Path | None = None) -> str:
    """Return the start of the command that makes a record for this package, for messages."""
    where = f' --mod-dir "{mod_dir}"' if mod_dir is not None else ""
    return f'checks.py new "{selector}"{where}'


def _unused(path: Path) -> str:
    """Return the warning for a record of another version, with its failed and open checks."""
    try:
        record = read_record(path)
    except layout.LayoutError as err:
        return f"not used: {err}"
    marks = ((FAILED, "failed"), (NOT_RUN, "not run"))
    open_rows = [
        f"{word}: {', '.join(row.ident for row in record.marked(mark))}"
        for mark, word in marks
        if record.marked(mark)
    ]
    return f"not used: {path.name}" + (
        f" ({'; '.join(open_rows)})" if open_rows else ""
    )


def evaluate(
    mod: layout.ModText, local: layout.LocalMod, game_version: str, command: str
) -> Verdict:
    """Judge a package by its record; anything that cannot be read is named, never taken as a pass.

    `command` is new_command's text, for the problems a new record solves.
    """
    verdict = Verdict(command)
    package: str | None = None
    try:
        package = package_hash(local.folder)
    except (OSError, ValueError, RecursionError) as err:
        verdict.unreadable = f"cannot hash the package {local.folder}: {err}"
    records = [d for d in mod.drafts if d.kind == layout.CHECKS_KIND]
    fits = [d.path for d in records if d.version == local.version]
    # A check that failed on a version that never went out must not vanish with its number.
    verdict.warnings += [_unused(d.path) for d in records if d.version != local.version]
    if len(fits) != 1:
        if fits:
            why = f"several records of in-game checks for {local.version}"
        elif any(
            d.kind == layout.CHECKS_KIND and d.version == local.version
            for d in mod.done
        ):
            why = (
                f"the in-game checks for {local.version} are already in done/: "
                f"is {local.version} already published?"
            )
        else:
            why = f"no record of in-game checks for {local.version}"
        verdict.problems.append(
            f'{why} (make one with {command} --row "ID: what to do", or --testing and --ids)'
        )
        return verdict
    verdict.path = fits[0]
    name = verdict.path.name
    try:
        record = read_record(verdict.path)
    except layout.LayoutError as err:
        verdict.problems.append(str(err))
        if isinstance(err, MalformedRecordError):
            verdict.failed = [row for row in err.rows if row.mark == FAILED]
        return verdict
    verdict.record = record
    verdict.failed = record.marked(FAILED)

    def warn(rows: list[Check], what: str) -> None:
        if rows:
            verdict.problems.append(
                f"{what}: {', '.join(r.ident for r in rows)} ({name})"
            )

    warn(record.marked(NOT_RUN), "in-game checks not run")
    unexplained = [r for r in record.marked(SKIPPED) if not re.search(r"\w", r.reason)]
    warn(
        unexplained,
        "in-game checks skipped without a reason, written '- [skip] ID: text | reason'",
    )
    if not record.marked(PASSED):
        verdict.problems.append(f"no in-game check passed ({name})")
    if package is not None and package != record.package:
        verdict.outdated = True
        verdict.problems.append(
            f"the package changed after {name} was made (sha256 {record.package[:12]} then, "
            f"{package[:12]} now): to test it again, make a new record of the same checks "
            f"({command} --again --force)"
        )
    if record.game != game_version:
        verdict.warnings.append(
            f"the in-game checks were run on game {record.game}; {game_version} is installed"
        )
    return verdict


# The rows of a new record


def _new_check(ident: str, text: str) -> Check:
    """Return an open check on one line and without "|", the sign that starts a skip's reason."""
    if not _IDENT.fullmatch(ident):
        raise layout.LayoutError(
            f"check id {ident!r} may not hold spaces, ',', ':' or '|'"
        )
    if ident == NO_IDENTS:
        raise layout.LayoutError(f"check id {ident!r} stands for an empty list")
    text = " ".join(text.replace("|", "/").split())
    if not text:
        raise layout.LayoutError(f"check {ident} has no text")
    return Check(ident, text)


def parse_new_row(value: str) -> Check:
    """Read a --row value, `ID: what to do`. Raises layout.LayoutError when it is not one."""
    ident, colon, text = value.partition(":")
    if not colon:
        raise layout.LayoutError(f'--row {value!r} is not "ID: what to do"')
    return _new_check(ident.strip(), text)


def _cells(line: str) -> list[str]:
    cells = _CELL_END.split(line.strip().removeprefix("|"))
    if not cells[-1].strip():
        cells.pop()
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _is_rule(cells: list[str]) -> bool:
    """Return True for the cells of the line of dashes under a table's header."""
    return all(_RULE_CELL.fullmatch(cell) for cell in cells)


@dataclass(frozen=True)
class ScriptRow:
    """One table row of a test script, by its `#` cell, with the text of its section before it."""

    ident: str
    line: int
    header: list[str]
    cells: list[str]
    intro: str = ""

    def text(self) -> str:
        """Return what to do: the Area and Do cells, or all cells after the id without those.

        Raises ValueError when an Area/Do row does not have one cell per column.
        """
        if not {"area", "do"} <= set(self.header):
            after = self.cells[self.header.index("#") + 1 :]
            return " - ".join(cell for cell in after if cell)
        if len(self.cells) != len(self.header):
            raise ValueError(
                f"it has {len(self.cells)} cells for {len(self.header)} columns "
                "(an unescaped '|' in its text?)"
            )
        row = dict(zip(self.header, self.cells))
        return f"{row['area']} - {row['do']}"


def _plain(lines: list[str]) -> str:
    """Return a section's text on one line, without the Markdown signs that can split a phrase."""
    text = " ".join(line.lstrip(" >\t") for line in lines)
    return " ".join(re.sub(r"[*_`]", "", text).replace("\u2019", "'").split())


def _says_not_run(lines: list[str]) -> bool:
    return _SAYS_NOT_RUN.search(_plain(lines)) is not None


def read_script(path: Path) -> list[ScriptRow]:
    """Read every row of a test script's tables that have a `#` column.

    A table in a code fence is an example. Raises layout.LayoutError when the file cannot be read or
    has no such row, and when a table is not written as this reads tables, so no check goes missing:
    each row starts with `|`, and a line of dashes follows the header.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError) as err:
        raise layout.LayoutError(f"cannot read {path}: {err}") from err
    rows: list[ScriptRow] = []
    header: list[str] = []
    # The text so far under each open heading, by level: a subsection keeps what its section said, but
    # not what stands under the document's title, unless the table does too.
    intro: list[tuple[int, list[str]]] = [(0, [])]
    fenced = False
    for number, line in enumerate(lines, start=1):
        if fenced or not line.lstrip().startswith("|"):
            if "#" in header and "|" in line:
                raise layout.LayoutError(
                    f"{path}: start the table row on line {number} with '|'"
                )
            header = []
            if line.lstrip().startswith("```"):
                fenced = not fenced
            elif not fenced and "|" in line and _is_rule(_cells(line)):
                if number > 1 and "#" in _cells(lines[number - 2]):
                    raise layout.LayoutError(
                        f"{path}: start each row of the table on line {number - 1} with '|'"
                    )
            elif not fenced and _HEADING.match(line):
                level = len(line) - len(line.lstrip("#"))
                intro = [part for part in intro if part[0] < level] + [(level, [])]
            intro[-1][1].append(line)
            continue
        cells = _cells(line)
        if not header:
            header = [cell.casefold() for cell in cells]
            if number == len(lines) or not _is_rule(_cells(lines[number])):
                raise layout.LayoutError(
                    f"{path}: the table on line {number} has no line of dashes under its header"
                )
        elif "#" in header and not _is_rule(cells):
            # An id that a list of ids cannot hold is still named, never dropped.
            ident = "".join(cells[header.index("#") : header.index("#") + 1])
            ident = " ".join(ident.replace(",", ";").split())
            if ident in ("", NO_IDENTS):
                ident = f"line {number}"
            sections = [part for level, part in intro[:-1] if level > 1]
            said = _plain([text for part in [*sections, intro[-1][1]] for text in part])
            rows.append(ScriptRow(ident, number, header, cells, said))
    if not rows:
        raise layout.LayoutError(f"{path} has no table row with a '#' column")
    return rows


def testing_rows(script: list[ScriptRow], idents: list[str]) -> list[Check]:
    """Take the named checks from a test script.

    Raises layout.LayoutError when a check is not there, is there more than once, or cannot be read.
    """
    checks: list[Check] = []
    for ident in idents:
        hits = [row for row in script if row.ident == ident]
        if not hits:
            raise layout.LayoutError(f"the test script has no check {ident}")
        if len(hits) > 1:
            where = ", ".join(str(row.line) for row in hits)
            raise layout.LayoutError(
                f"the test script has several checks {ident}: lines {where}"
            )
        try:
            checks.append(_new_check(ident, hits[0].text()))
        except (ValueError, layout.LayoutError) as err:
            raise layout.LayoutError(
                f"cannot read check {ident} on line {hits[0].line} of the test script: {err}; "
                f'give it as --row "{ident}: what to do"'
            ) from err
    return checks


def left_out(
    script: list[ScriptRow], chosen: list[Check]
) -> tuple[list[str], list[str], list[str]]:
    """Return the script's checks that were not chosen, those of them that say they were never run,
    and the others whose section says it of some or all of its checks."""
    have = {check.ident for check in chosen}
    # An id the script uses twice stays listed: one --row cannot stand for both.
    twice = {i for i, n in Counter(row.ident for row in script).items() if n > 1}
    rest = [row for row in script if row.ident not in have or row.ident in twice]
    never = [row for row in rest if _says_not_run([" | ".join(row.cells)])]
    said = {row.ident for row in never}
    maybe = [r for r in rest if r.ident not in said and _says_not_run([r.intro])]
    return (
        list(dict.fromkeys(row.ident for row in rest)),
        list(dict.fromkeys(row.ident for row in never)),
        list(dict.fromkeys(row.ident for row in maybe)),
    )


# Command line


def _select(
    config: layout.Config, selector: str, mod_dir: Path | None
) -> tuple[layout.ModText, layout.LocalMod]:
    """Resolve SEL to its text and its one package, as publish.py does."""
    mod = layout.resolve_selector(Path(config["textRoot"]), selector)
    mods = layout.local_mods(Path(config["localMods"]))
    if mod_dir is not None:
        found = layout.package_at(mods, mod_dir)
    else:
        shots = screens.mod_folder(Path(config["screenshotRoot"]), mod)
        known_id = screens.load_published(shots)["workshopId"]
        found = layout.match_local_mod(mods, mod.name, known_id)
    if len(found) != 1:
        listed = "; ".join(str(m.folder) for m in found) or "none"
        raise layout.LayoutError(
            f"{selector}: need exactly one LocalMods package for {mod.name!r}, found {listed}; "
            "pass --mod-dir"
        )
    return mod, found[0]


def _keeps_marks(path: Path) -> bool:
    """Return True when `path` holds a marked row, or cannot be read well enough to tell."""
    if not path.exists():
        return False
    try:
        record = read_record(path)
    except layout.LayoutError:
        return True
    return len(record.marked(NOT_RUN)) != len(record.rows)


def _new(
    mod: layout.ModText,
    local: layout.LocalMod,
    game_version: str,
    chosen: Record | None,
    force: bool,
) -> int:
    """Write the record. `chosen` holds the checks and those left out; None takes the old ones."""
    path = mod.folder / record_name(mod.prefix, local.version)
    if not force and _keeps_marks(path):
        print(
            f"kept {path}: it has marked rows or cannot be read; --force replaces it",
            file=sys.stderr,
        )
        return 1
    if chosen is None:
        old = read_record(path)
        again = [_new_check(row.ident, row.text) for row in old.rows]
        chosen = replace(old, rows=again)
    record = replace(chosen, package=package_hash(local.folder), game=game_version)
    text = format_record(f"{mod.prefix} {local.version}", record)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {path}")
    print(f"  package: {local.folder} (sha256 {record.package[:12]})")
    print(
        f"  {len(record.rows)} checks, none run: a person marks each one in that file"
    )
    print("\n".join(f"  {line}" for line in Verdict("", record=record).left_out()))
    return 0


def _status(verdict: Verdict, prefix: str) -> int:
    print(f"== {prefix}: {verdict.state()}")
    if verdict.path is not None:
        print(f"  record: {verdict.path}")
    lines = verdict.summary()
    if verdict.record is not None:
        lines += [
            f"    not run {row.ident}: {row.text}"
            + (f" | {row.reason}" if row.reason else "")
            for row in verdict.record.marked(NOT_RUN)
        ]
    lines += verdict.alerts()
    lines += [f"warning: {w}" for w in verdict.warnings]
    if verdict.unreadable is not None:
        lines.append(f"STOP: {verdict.unreadable}")
    print("\n".join(f"  {line}" for line in lines))
    return 0 if verdict.complete else 1


def _chosen(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Record | None:
    """Return the checks the options of `new` name, or None for --again."""
    idents = [i.strip() for i in (args.ids or "").split(",") if i.strip()]
    if args.again:
        if idents or args.testing or args.row:
            parser.error("--again takes its checks from the record: give no others")
        return None
    if idents and args.testing is None:
        parser.error("--ids needs --testing")
    script = read_script(args.testing) if args.testing is not None else None
    rows = testing_rows(script or [], idents)
    rows += [parse_new_row(text) for text in args.row]
    if not rows:
        parser.error("name the checks to run with --row, or --testing and --ids")
    twice = [i for i, n in Counter(r.ident for r in rows).items() if n > 1]
    if twice:
        parser.error(f"check given more than once: {', '.join(twice)}")
    if script is None:
        return Record("", "", rows)
    return Record("", "", rows, *left_out(script, rows))


def main(argv: list[str] | None = None) -> int:
    """Run the checks command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="write a record with every check not run")
    status = commands.add_parser(
        "status", help="say whether the in-game checks are complete"
    )
    for sub in (new, status):
        sub.add_argument("selector", metavar="SEL", help="the mod, as in publish.py")
        sub.add_argument("--mod-dir", type=Path, help="LocalMods folder of the package")
        sub.add_argument(
            "--config",
            type=Path,
            help=f"config file (default: {layout.default_config_path()})",
        )
    new.add_argument(
        "--row",
        action="append",
        default=[],
        metavar='"ID: TEXT"',
        help="a check to run (repeatable)",
    )
    new.add_argument("--testing", type=Path, help="test script to take --ids from")
    new.add_argument("--ids", help="checks to take from --testing, e.g. F6,U0")
    new.add_argument(
        "--again",
        action="store_true",
        help="the checks of this version's record, all not run again",
    )
    new.add_argument(
        "--force", action="store_true", help="replace a record that has marked rows"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            chosen = _chosen(args, new)
        config = layout.load_config(args.config)
        game_version = layout.installed_game_version(Path(config["gameDir"]))
        mod, local = _select(config, args.selector, args.mod_dir)
        if args.command == "new":
            return _new(mod, local, game_version, chosen, args.force)
        command = new_command(args.selector, args.mod_dir)
        return _status(evaluate(mod, local, game_version, command), mod.prefix)
    except (layout.LayoutError, OSError, ValueError, RecursionError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
