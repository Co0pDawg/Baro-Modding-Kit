"""Record which in-game checks were run on a package, so publish.py can refuse an untested one.

  checks.py new SEL --row "F6: Hold a two-handed item" [--row ...]
                    [--testing TESTING.md --ids F6,U0] [--force]
                             Write the record for the package now in LocalMods, every check not run.
  checks.py status SEL       Say whether the record lets publish.py upload, and list each open check.

SEL is a selector as in publish.py. --mod-dir LOCALMODS_FOLDER names the package when several match.
The record is `<prefix> - in-game checks <version>.md` in the mod's text folder. It holds the
package's hash, so any later change to an uploaded file asks for a new record. --testing takes the
check's area and "Do" text from the Markdown tables of a test script.
A person marks the rows in the file: no command here marks one as passed or skipped. `new` refuses to
replace a record that has a marked row unless --force is given.

Usage: python -I checks.py new|status SEL [options] [--config FILE]
Exit codes: 0 written, or ready to publish; 1 not ready, or a marked record was kept; 2 usage,
config or read error.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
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
_ROW = re.compile(r"^- \[(?P<mark>[^\]]*)\] (?P<ident>[^\s:|]+): (?P<text>\S.*)$")
_IDENT = re.compile(r"[^\s:|]+")
_CELL_END = re.compile(r"(?<!\\)\|")


@dataclass(frozen=True)
class Check:
    """One row of a record."""

    ident: str
    text: str
    mark: str = NOT_RUN
    reason: str = ""


@dataclass(frozen=True)
class Record:
    """A record file: the package hash and game version it was made for, and its rows."""

    package: str
    game: str
    rows: list[Check]

    def marked(self, mark: str) -> list[Check]:
        """Return the rows carrying `mark`."""
        return [row for row in self.rows if row.mark == mark]


@dataclass
class Verdict:
    """What a mod's record says about publishing its package. No problems means it may go."""

    command: str
    path: Path | None = None
    record: Record | None = None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> list[str]:
        """Return the counts and every skipped row, as printable lines."""
        if self.record is None:
            return ["checks: no usable record"]
        skipped = self.record.marked(SKIPPED)
        passed = len(self.record.marked(PASSED))
        return [
            f"checks: {passed} passed, {len(skipped)} skipped",
            *(f"    skipped {r.ident}: {r.text} | {r.reason}" for r in skipped),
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
            "use letters, digits, '.', '-', '+' and '_' in modversion"
        )
    return name


def format_record(title: str, record: Record) -> str:
    """Return the text of a new record: every row is written as not run, whatever its mark."""
    lines = [
        f"# In-game checks: {title}",
        "",
        "> A person marks each row after doing it in the game: [x] passed, [fail] failed, or",
        '> [skip] with the reason at the end of the row after " | ".',
        "> publish.py uploads only when no row is open or failed, at least one passed, and the",
        "> package has not changed since this file was made. Start your own notes with >.",
        "",
        f"Package: sha256:{record.package}",
        f"Game: {record.game}",
        "",
    ]
    lines += [f"- [{NOT_RUN}] {row.ident}: {row.text}" for row in record.rows]
    return "\n".join(lines) + "\n"


def read_record(path: Path) -> Record:
    """Read a record file.

    Every line must be blank, a heading, a `>` note, the Package or Game line, or a row, so a
    mistyped row is an error and never a check that silently went missing.
    Raises layout.LayoutError when the file cannot be read or a line is none of these.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError) as err:
        raise layout.LayoutError(f"cannot read {path}: {err}") from err
    packages: list[str] = []
    games: list[str] = []
    rows: list[Check] = []
    wrong: list[str] = []
    for number, line in enumerate((raw.rstrip() for raw in lines), start=1):
        if not line or line.startswith(("# ", ">")):
            continue
        if package := _PACKAGE.match(line):
            packages.append(package.group("hash"))
        elif game := _GAME.match(line):
            games.append(game.group("version"))
        elif row := _ROW.match(line):
            mark, text, reason = row.group("mark"), row.group("text"), ""
            if mark not in MARKS:
                wrong.append(f"line {number} has the unknown mark [{mark}]")
            if mark == SKIPPED:
                text, _, reason = (part.strip() for part in text.partition("|"))
            rows.append(Check(row.group("ident"), text, mark, reason))
        else:
            wrong.append(f"line {number} is not a check row: {line[:60]!r}")
    if len(packages) != 1:
        wrong.append("it needs exactly one 'Package: sha256:<hex>' line")
    if len(games) != 1:
        wrong.append("it needs exactly one 'Game: <version>' line")
    if wrong:
        raise layout.LayoutError(f"{path.name} is malformed: {'; '.join(wrong)}")
    return Record(package=packages[0], game=games[0], rows=rows)


def new_command(selector: str, mod_dir: Path | None = None) -> str:
    """Return the command that makes a record for this package, for messages."""
    where = f' --mod-dir "{mod_dir}"' if mod_dir is not None else ""
    return f'checks.py new "{selector}"{where} --row "ID: what to do"'


def evaluate(
    mod: layout.ModText, local: layout.LocalMod, game_version: str, command: str
) -> Verdict:
    """Judge a package by its record; anything that cannot be read is a problem, never a pass.

    `command` is the command that makes a new record, named in the problems it solves.
    """
    verdict = Verdict(command)
    fits = [
        d.path
        for d in mod.drafts
        if d.kind == layout.CHECKS_KIND and d.version == local.version
    ]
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
        verdict.problems.append(f"{why} (make one with {command})")
        return verdict
    verdict.path = fits[0]
    name = verdict.path.name
    try:
        record = read_record(verdict.path)
    except layout.LayoutError as err:
        verdict.problems.append(str(err))
        return verdict
    verdict.record = record

    def stop(rows: list[Check], what: str) -> None:
        if rows:
            verdict.problems.append(
                f"{what}: {', '.join(r.ident for r in rows)} ({name})"
            )

    stop(record.marked(NOT_RUN), "in-game checks not run")
    stop(record.marked(FAILED), "in-game checks failed")
    unexplained = [r for r in record.marked(SKIPPED) if not re.search(r"\w", r.reason)]
    stop(unexplained, "in-game checks skipped without a reason after ' | '")
    if not record.rows:
        verdict.problems.append(f"{name} lists no checks")
    elif not record.marked(PASSED):
        verdict.problems.append(f"no in-game check passed ({name})")
    try:
        package = package_hash(local.folder)
    except (OSError, ValueError, RecursionError) as err:
        verdict.problems.append(f"cannot hash the package {local.folder}: {err}")
    else:
        if package != record.package:
            verdict.problems.append(
                f"the package changed after {name} was made (sha256 {record.package[:12]} then, "
                f"{package[:12]} now): test it again on a new record ({command} --force)"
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
        raise layout.LayoutError(f"check id {ident!r} may not hold spaces, ':' or '|'")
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


def testing_rows(path: Path, idents: list[str]) -> list[Check]:
    """Take the named checks from a test script's tables that have `#`, `Area` and `Do` columns.

    Raises layout.LayoutError when the file cannot be read, or a check is not there, is there more
    than once, or sits in a row whose cells do not match its table's columns.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError) as err:
        raise layout.LayoutError(f"cannot read {path}: {err}") from err
    found: dict[str, list[tuple[int, dict[str, str] | None]]] = {}
    header: list[str] = []
    for number, line in enumerate(lines, start=1):
        if not line.lstrip().startswith("|"):
            header = []
            continue
        cells = _cells(line)
        if not header:
            header = [cell.casefold() for cell in cells]
        elif {"#", "area", "do"} <= set(header) and len(cells) > header.index("#"):
            row = dict(zip(header, cells)) if len(cells) == len(header) else None
            found.setdefault(cells[header.index("#")], []).append((number, row))
    rows: list[Check] = []
    for ident in idents:
        hits = found.get(ident, [])
        if not hits:
            raise layout.LayoutError(f"{path} has no check {ident}")
        if len(hits) > 1:
            where = ", ".join(str(number) for number, _ in hits)
            raise layout.LayoutError(
                f"{path} has several checks {ident}: lines {where}"
            )
        number, row = hits[0]
        if row is None:
            raise layout.LayoutError(
                f"{path} line {number}: check {ident} does not have one cell per column"
            )
        rows.append(_new_check(ident, f"{row['area']} - {row['do']}"))
    return rows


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
    rows: list[Check],
    force: bool,
) -> int:
    path = mod.folder / record_name(mod.prefix, local.version)
    if not force and _keeps_marks(path):
        print(
            f"kept {path}: it has marked rows or cannot be read; --force replaces it",
            file=sys.stderr,
        )
        return 1
    record = Record(package_hash(local.folder), game_version, rows)
    text = format_record(f"{mod.prefix} {local.version}", record)
    path.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {path}")
    print(f"  package: {local.folder} (sha256 {record.package[:12]})")
    print(f"  {len(rows)} checks, none run: a person marks each one in that file")
    return 0


def _status(verdict: Verdict, prefix: str) -> int:
    print(f"== {prefix}: {'STOPPED' if verdict.problems else 'READY'}")
    if verdict.path is not None:
        print(f"  record: {verdict.path}")
    lines = verdict.summary()
    if verdict.record is not None:
        lines += [
            f"    {'failed' if row.mark == FAILED else 'not run'} {row.ident}: {row.text}"
            for row in verdict.record.rows
            if row.mark in (NOT_RUN, FAILED)
        ]
    lines += [f"warning: {w}" for w in verdict.warnings]
    lines += [f"STOP: {p}" for p in verdict.problems]
    print("\n".join(f"  {line}" for line in lines))
    return 1 if verdict.problems else 0


def main(argv: list[str] | None = None) -> int:
    """Run the checks command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    new = commands.add_parser("new", help="write a record with every check not run")
    status = commands.add_parser(
        "status", help="say whether the record allows a publish"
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
        "--force", action="store_true", help="replace a record that has marked rows"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            idents = [i.strip() for i in (args.ids or "").split(",") if i.strip()]
            if bool(idents) != (args.testing is not None):
                new.error("--testing and --ids go together")
            rows = testing_rows(args.testing, idents) if args.testing else []
            rows += [parse_new_row(text) for text in args.row]
            if not rows:
                new.error("name the checks to run with --row, or --testing and --ids")
            twice = [i for i, n in Counter(r.ident for r in rows).items() if n > 1]
            if twice:
                new.error(f"check given more than once: {', '.join(twice)}")
        config = layout.load_config(args.config)
        game_version = layout.installed_game_version(Path(config["gameDir"]))
        mod, local = _select(config, args.selector, args.mod_dir)
        if args.command == "new":
            return _new(mod, local, game_version, rows, args.force)
        command = new_command(args.selector, args.mod_dir)
        return _status(evaluate(mod, local, game_version, command), mod.prefix)
    except (layout.LayoutError, OSError, ValueError, RecursionError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
