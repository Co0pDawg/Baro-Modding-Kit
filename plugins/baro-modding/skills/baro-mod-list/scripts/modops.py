"""Planning, atomic writes, backups, rollback, profiles, and LocalMods cleanup for baro-mod-list."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import modfiles

MAX_BACKUPS = 20
PROFILE_SCHEMA_VERSION = 1
PREVIOUS_SUFFIX = ".previous"  # a dot, so it can never be the name of a profile
CORE_PACKAGE = "core package; select it in the game's menu"
_TIMESTAMP_DIR = re.compile(r"\d{8}-\d{6}(?:-\d{2,3})?")


def _clone_separators(
    separators: Sequence[modfiles.Separator],
) -> list[modfiles.Separator]:
    return [
        modfiles.Separator(id=s.id, title=s.title, after=s.after, mods=list(s.mods))
        for s in separators
    ]


def _pkg_label(pkg: modfiles.PackageEntry) -> str:
    return pkg.comment or pkg.key


def _neighbours(
    packages: Sequence[modfiles.PackageEntry], index: int
) -> tuple[str, str]:
    above = _pkg_label(packages[index - 1]) if index > 0 else "(top)"
    below = _pkg_label(packages[index + 1]) if index + 1 < len(packages) else "(bottom)"
    return above, below


def _drop_key(separators: Sequence[modfiles.Separator], key: str) -> None:
    """Remove a key from every section, however it is spelled there."""
    norm = modfiles.normalize_key(key)
    for sep in separators:
        sep.mods = [k for k in sep.mods if modfiles.normalize_key(k) != norm]


def _remove_key_from_separators(
    separators: list[modfiles.Separator],
    key: str,
    prev_above: str | None,
) -> list[str]:
    """Remove key from all separators and re-point any 'after' referencing key.

    Returns human-readable notes describing any 'after' updates.
    """
    notes: list[str] = []
    _drop_key(separators, key)
    for sep in separators:
        if sep.after == key:
            sep.after = prev_above
            if prev_above is not None:
                notes.append(f"re-point section '{sep.title}' after -> {prev_above}")
            else:
                notes.append(f"drop section '{sep.title}' after (no enabled mod above)")
    return notes


def sync_separator_afters(
    packages: Sequence[modfiles.PackageEntry],
    separators: list[modfiles.Separator],
) -> None:
    """Point each separator's 'after' at the enabled package right above it, if any."""
    key_to_idx = {pkg.key: i for i, pkg in enumerate(packages)}
    sectioned = {key for sep in separators for key in sep.mods}
    above: str | None = None
    for pkg in packages:  # the packages above the first section
        if pkg.key in sectioned:
            break
        above = pkg.key
    for sep in separators:
        enabled_indices = [key_to_idx[k] for k in sep.mods if k in key_to_idx]
        sep.after = above
        if enabled_indices:
            first_idx = min(enabled_indices)
            sep.after = packages[first_idx - 1].key if first_idx > 0 else None
            above = packages[max(enabled_indices)].key


def _section_index_of_key(
    separators: Sequence[modfiles.Separator], key: str
) -> int | None:
    for i, sep in enumerate(separators):
        if key in sep.mods:
            return i
    return None


def _compute_placement(
    packages: Sequence[modfiles.PackageEntry],
    separators: Sequence[modfiles.Separator] | None,
    *,
    after_key: str | None = None,
    before_key: str | None = None,
    section_index: int | None = None,
) -> tuple[int, int | None, int | None, str]:
    """Compute insertion position in packages and separators.

    Returns (pkg_insert_idx, sep_idx_or_None, sep_mod_insert_idx_or_None, note).
    """
    key_to_idx = {pkg.key: i for i, pkg in enumerate(packages)}

    if after_key is not None:
        anchor_idx = key_to_idx[after_key]
        pkg_idx = anchor_idx + 1
        if separators is None:
            return pkg_idx, None, None, f"after {after_key}"
        sec_idx = _section_index_of_key(separators, after_key)
        if sec_idx is None:
            return pkg_idx, None, None, f"after {after_key} (above first separator)"
        sec = separators[sec_idx]
        mod_pos = sec.mods.index(after_key) + 1
        return pkg_idx, sec_idx, mod_pos, f"after {after_key} in section '{sec.title}'"

    if before_key is not None:
        anchor_idx = key_to_idx[before_key]
        pkg_idx = anchor_idx
        if separators is None:
            return pkg_idx, None, None, f"before {before_key}"
        sec_idx = _section_index_of_key(separators, before_key)
        if sec_idx is None:
            return pkg_idx, None, None, f"before {before_key} (above first separator)"
        sec = separators[sec_idx]
        mod_pos = sec.mods.index(before_key)
        return (
            pkg_idx,
            sec_idx,
            mod_pos,
            f"before {before_key} in section '{sec.title}'",
        )

    if section_index is not None:
        assert separators is not None
        sec = separators[section_index]
        enabled_in_sec = [
            (mod_pos, key_to_idx[k])
            for mod_pos, k in enumerate(sec.mods)
            if k in key_to_idx
        ]
        if enabled_in_sec:
            last_mod_pos, last_pkg_idx = max(enabled_in_sec, key=lambda t: t[1])
            return (
                last_pkg_idx + 1,
                section_index,
                last_mod_pos + 1,
                f"end of section '{sec.title}'",
            )
        # Empty section: use its 'after' fallback if enabled, else preceding section's last enabled mod.
        if sec.after is not None and sec.after in key_to_idx:
            return (
                key_to_idx[sec.after] + 1,
                section_index,
                len(sec.mods),
                f"empty section '{sec.title}' (using after={sec.after})",
            )
        prev_pkg_idx: int | None = None
        for earlier in separators[:section_index]:
            for k in earlier.mods:
                if k in key_to_idx:
                    idx = key_to_idx[k]
                    if prev_pkg_idx is None or idx > prev_pkg_idx:
                        prev_pkg_idx = idx
        pkg_idx = (prev_pkg_idx + 1) if prev_pkg_idx is not None else 0
        return pkg_idx, section_index, len(sec.mods), f"empty section '{sec.title}'"

    # Default placement: bottom of the list, joining the last enabled mod's section.
    pkg_idx = len(packages)
    if separators is None or not separators:
        return pkg_idx, None, None, "bottom of list (no placement flag given)"
    if packages:
        last_key = packages[-1].key
        sec_idx = _section_index_of_key(separators, last_key)
        if sec_idx is not None:
            sec = separators[sec_idx]
            return (
                pkg_idx,
                sec_idx,
                len(sec.mods),
                f"bottom of list, joining section '{sec.title}' (no placement flag given)",
            )
    sec_idx = len(separators) - 1
    sec = separators[sec_idx]
    return (
        pkg_idx,
        sec_idx,
        len(sec.mods),
        f"bottom of list, joining section '{sec.title}' (no placement flag given)",
    )


@dataclass
class ChangePlan:
    """Dry-run and execution plan for any config_player.xml / Separators.xml write."""

    action: str
    summary: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    new_packages: list[modfiles.PackageEntry] | None = None
    new_separators: list[modfiles.Separator] | None = None
    raw_config_bytes: bytes | None = None
    raw_separators_bytes: bytes | None = None
    no_op: bool = False

    @property
    def ok(self) -> bool:
        """Return True when no problem blocks execution."""
        return not self.problems


def _existing_problems(analysis: modfiles.StateAnalysis) -> list[str]:
    """Return the list problems that must be repaired before an edit or a profile save."""
    return [
        *(
            f"existing config_player.xml problem (repair first): {prob}"
            for prob in analysis.config_problems
        ),
        *(
            f"existing Separators.xml problem (repair first): {prob}"
            for prob in analysis.separator_problems
        ),
        *analysis.unknown_content,
    ]


def _set_result(
    plan: ChangePlan,
    analysis: modfiles.StateAnalysis,
    packages: list[modfiles.PackageEntry],
    separators: list[modfiles.Separator] | None,
) -> None:
    """Record the new lists on the plan, or a problem when they would not fit together."""
    current = analysis.separators_doc
    layout = separators
    if layout is None and current is not None:
        layout = current.separators
    broken = modfiles.find_duplicate_packages(packages)
    if layout is not None:
        broken += modfiles.check_separators(packages, layout).problems
    plan.problems += [f"the new list would have a problem: {prob}" for prob in broken]
    if current is None:
        plan.warnings.append(
            "Separators.xml not found; only config_player.xml will be changed"
        )
    plan.new_packages = packages
    if current is not None and separators is not None:
        plan.new_separators = separators


def _copy_to_enable(
    analysis: modfiles.StateAnalysis, selector: str, kind_filter: str | None
) -> tuple[modfiles.InstalledMod | None, str | None]:
    """Resolve the copy to enable, stopping when a flag has to choose between two."""
    catalog = analysis.catalog
    mod, err = modfiles.resolve_installed_selector(
        catalog, selector, kind_filter=kind_filter
    )
    if kind_filter is not None:
        return mod, err
    if mod is None:
        mod, _ = modfiles.resolve_installed_selector(
            catalog, selector, kind_filter="local"
        )
        other, _ = modfiles.resolve_installed_selector(
            catalog, selector, kind_filter="workshop"
        )
        if mod is None or other is None:
            return None, err
        copies = [mod, other]
        if all(t.twin.key != other.key for t in catalog.twins.get(mod.key, [])):
            return None, err
    elif modfiles.normalize_key(selector.strip()) == modfiles.normalize_key(mod.key):
        return mod, None  # a full key already names one copy
    else:
        copies = [mod, *(t.twin for t in catalog.twins.get(mod.key, []))]
    if len(copies) == 1:
        return mod, None
    paired_by = {t.twin.key: t.by for t in catalog.twins.get(mod.key, [])}
    by_name = any(paired_by.get(copy.key) == "name" for copy in copies)
    note = " (paired by name)" if by_name else ""
    for copy in copies:
        if modfiles.normalize_key(copy.key) in analysis.enabled_keys:
            return None, (
                f"{selector!r}: the {copy.kind} copy ({copy.key}) is already enabled{note}; "
                "use 'swap' to change which copy loads"
            )
    return None, modfiles.both_copies_error(selector, copies, note)


def plan_enable(
    analysis: modfiles.StateAnalysis,
    selector: str,
    *,
    after: str | None = None,
    before: str | None = None,
    section: str | None = None,
    kind_filter: str | None = None,
) -> ChangePlan:
    """Build a plan to enable an installed mod at the chosen placement."""
    plan = ChangePlan(action=f"enable {selector}")
    plan.problems += _existing_problems(analysis)

    mod, err = _copy_to_enable(analysis, selector, kind_filter)
    if mod is None:
        plan.problems.append(err or f"{selector!r}: no installed mod matches")
        return plan

    if not mod.has_filelist:
        detail = f" ({mod.filelist_error})" if mod.filelist_error else ""
        plan.problems.append(
            f"{mod.folder}: no readable filelist.xml{detail}; cannot enable"
        )
    if mod.is_core:
        plan.problems.append(f"{mod.name or mod.folder_name} is a {CORE_PACKAGE}")

    enabled_keys = analysis.enabled_keys
    if modfiles.normalize_key(mod.key) in enabled_keys:
        plan.problems.append(
            f"{mod.name or mod.folder_name} ({mod.key}) is already enabled"
        )

    for twin_match in analysis.catalog.twins.get(mod.key, []):
        twin = twin_match.twin
        if modfiles.normalize_key(twin.key) in enabled_keys:
            by_note = " (paired by name)" if twin_match.by == "name" else ""
            plan.problems.append(
                f"twin copy [{twin.kind}] {twin.name or twin.folder_name} ({twin.key}) "
                f"is already enabled{by_note}; use 'swap' instead"
            )

    after_key: str | None = None
    before_key: str | None = None
    sec_idx: int | None = None
    if after is not None:
        anchor, aerr = modfiles.resolve_enabled_selector(analysis, after)
        if aerr is not None:
            plan.problems.append(f"--after: {aerr}")
        elif anchor is not None:
            after_key = anchor.entry.key
    elif before is not None:
        anchor, berr = modfiles.resolve_enabled_selector(analysis, before)
        if berr is not None:
            plan.problems.append(f"--before: {berr}")
        elif anchor is not None:
            before_key = anchor.entry.key
    elif section is not None:
        if analysis.separators_doc is None:
            plan.problems.append(
                "Separators.xml does not exist; --section cannot be used"
            )
        else:
            sec_idx, serr = modfiles.resolve_separator_selector(
                analysis.separators_doc.separators, section
            )
            if serr is not None:
                plan.problems.append(f"--section: {serr}")

    if not plan.ok:
        return plan

    new_packages = list(analysis.config_doc.packages)
    new_seps = (
        _clone_separators(analysis.separators_doc.separators)
        if analysis.separators_doc is not None
        else None
    )

    # Remove any stale/disabled occurrence of this key before inserting it.
    if new_seps is not None:
        _drop_key(new_seps, mod.key)

    pkg_idx, target_sep_idx, sep_mod_pos, place_note = _compute_placement(
        new_packages,
        new_seps,
        after_key=after_key,
        before_key=before_key,
        section_index=sec_idx,
    )
    entry = modfiles.PackageEntry(key=mod.key, comment=mod.name or mod.folder_name)
    new_packages.insert(pkg_idx, entry)
    if new_seps is not None and target_sep_idx is not None and sep_mod_pos is not None:
        new_seps[target_sep_idx].mods.insert(sep_mod_pos, mod.key)
    if new_seps is not None:
        sync_separator_afters(new_packages, new_seps)

    above, below = _neighbours(new_packages, pkg_idx)
    section_label = (
        new_seps[target_sep_idx].title
        if new_seps is not None and target_sep_idx is not None
        else "(no section)"
    )
    plan.summary = [
        f"add:       [{mod.kind}] {entry.comment}",
        f"key:       {mod.key}",
        f"placement: pos {pkg_idx + 1}, section {section_label} ({place_note})",
        f"neighbours: above={above} | below={below}",
    ]
    _set_result(plan, analysis, new_packages, new_seps)
    return plan


def plan_disable(analysis: modfiles.StateAnalysis, selector: str) -> ChangePlan:
    """Build a plan to disable an enabled mod, keeping empty separators and re-pointing 'after'."""
    plan = ChangePlan(action=f"disable {selector}")
    plan.problems += _existing_problems(analysis)

    target, err = modfiles.resolve_enabled_selector(analysis, selector)
    if err is not None:
        plan.problems.append(err)
        return plan
    assert target is not None

    if not plan.ok:
        return plan

    old_packages = list(analysis.config_doc.packages)
    above, below = _neighbours(old_packages, target.index)
    prev_above = old_packages[target.index - 1].key if target.index > 0 else None

    new_packages = [p for i, p in enumerate(old_packages) if i != target.index]
    new_seps: list[modfiles.Separator] | None = None
    after_notes: list[str] = []
    if analysis.separators_doc is not None:
        new_seps = _clone_separators(analysis.separators_doc.separators)
        after_notes = _remove_key_from_separators(
            new_seps, target.entry.key, prev_above
        )
        sync_separator_afters(new_packages, new_seps)

    plan.summary = [
        f"remove:    [{target.kind}] {target.name}",
        f"key:       {target.entry.key}",
        f"was at:    pos {target.index + 1}, section {target.section_title or '(no section)'}",
        f"neighbours: above={above} | below={below}",
    ]
    for note in after_notes:
        plan.summary.append(f"separator: {note}")
    _set_result(plan, analysis, new_packages, new_seps)
    return plan


def plan_move(
    analysis: modfiles.StateAnalysis,
    selector: str,
    *,
    after: str | None = None,
    before: str | None = None,
    section: str | None = None,
) -> ChangePlan:
    """Build a plan to move an enabled mod to a new load-order position and section."""
    plan = ChangePlan(action=f"move {selector}")
    plan.problems += _existing_problems(analysis)

    target, err = modfiles.resolve_enabled_selector(analysis, selector)
    if err is not None:
        plan.problems.append(err)
        return plan
    assert target is not None

    after_key: str | None = None
    before_key: str | None = None
    sec_idx: int | None = None
    if after is not None:
        anchor, aerr = modfiles.resolve_enabled_selector(analysis, after)
        if aerr is not None:
            plan.problems.append(f"--after: {aerr}")
        elif anchor is not None:
            if anchor.index == target.index:
                plan.problems.append(f"cannot move {target.name!r} after itself")
            else:
                after_key = anchor.entry.key
    elif before is not None:
        anchor, berr = modfiles.resolve_enabled_selector(analysis, before)
        if berr is not None:
            plan.problems.append(f"--before: {berr}")
        elif anchor is not None:
            if anchor.index == target.index:
                plan.problems.append(f"cannot move {target.name!r} before itself")
            else:
                before_key = anchor.entry.key
    elif section is not None:
        if analysis.separators_doc is None:
            plan.problems.append(
                "Separators.xml does not exist; --section cannot be used"
            )
        else:
            sec_idx, serr = modfiles.resolve_separator_selector(
                analysis.separators_doc.separators, section
            )
            if serr is not None:
                plan.problems.append(f"--section: {serr}")
    else:
        plan.problems.append("move requires one of --after, --before, or --section")

    if not plan.ok:
        return plan

    old_packages = list(analysis.config_doc.packages)
    old_above, old_below = _neighbours(old_packages, target.index)
    prev_above = old_packages[target.index - 1].key if target.index > 0 else None

    reduced_packages = [p for i, p in enumerate(old_packages) if i != target.index]
    new_seps: list[modfiles.Separator] | None = None
    if analysis.separators_doc is not None:
        new_seps = _clone_separators(analysis.separators_doc.separators)
        _remove_key_from_separators(new_seps, target.entry.key, prev_above)

    pkg_idx, target_sep_idx, sep_mod_pos, place_note = _compute_placement(
        reduced_packages,
        new_seps,
        after_key=after_key,
        before_key=before_key,
        section_index=sec_idx,
    )
    new_packages = list(reduced_packages)
    new_packages.insert(pkg_idx, target.entry)
    if new_seps is not None and target_sep_idx is not None and sep_mod_pos is not None:
        new_seps[target_sep_idx].mods.insert(sep_mod_pos, target.entry.key)
    if new_seps is not None:
        sync_separator_afters(new_packages, new_seps)

    new_above, new_below = _neighbours(new_packages, pkg_idx)
    # Moving a mod adds and removes no section, so an index means the same before and after.
    new_section_label = modfiles.section_label(new_seps or [], target_sep_idx)
    old_section_label = modfiles.section_label(new_seps or [], target.section_index)

    same_pkgs = [p.key for p in new_packages] == [p.key for p in old_packages]
    if same_pkgs and target_sep_idx == target.section_index:
        plan.no_op = True
        plan.warnings.append(
            f"{target.name} is already at pos {pkg_idx + 1} in {new_section_label}"
        )

    plan.summary = [
        f"move:      [{target.kind}] {target.name}",
        f"key:       {target.entry.key}",
        (
            f"from:      pos {target.index + 1}, section {old_section_label} "
            f"(above={old_above} | below={old_below})"
        ),
        f"to:        pos {pkg_idx + 1}, section {new_section_label} ({place_note})",
        f"neighbours: above={new_above} | below={new_below}",
    ]
    _set_result(plan, analysis, new_packages, new_seps)
    return plan


def plan_swap(
    analysis: modfiles.StateAnalysis,
    selector: str,
    *,
    to_kind: str | None = None,
) -> ChangePlan:
    """Build a plan to swap an enabled mod with its local/workshop twin in place."""
    plan = ChangePlan(action=f"swap {selector}")
    plan.problems += _existing_problems(analysis)

    target, err = modfiles.resolve_enabled_selector(analysis, selector)
    if err is not None:
        plan.problems.append(err)
        return plan
    assert target is not None

    if target.kind not in ("local", "workshop"):
        plan.problems.append(
            f"{target.name} [{target.kind}] cannot be swapped (only local and workshop mods have twins)"
        )
        return plan

    want_kind = to_kind or ("workshop" if target.kind == "local" else "local")
    if want_kind == target.kind:
        plan.problems.append(
            f"{target.name} is already using the {target.kind} copy ({target.entry.key})"
        )
        return plan

    candidates = [t for t in target.twins if t.twin.kind == want_kind]
    if not candidates:
        plan.problems.append(
            f"{target.name} [{target.kind}] has no installed {want_kind} twin"
        )
        return plan
    if len(candidates) > 1:
        listed = "; ".join(
            f"{c.twin.name or c.twin.folder_name} ({c.twin.key})" for c in candidates
        )
        plan.problems.append(
            f"{target.name} matches several {want_kind} twins: {listed}"
        )
        return plan

    twin_match = candidates[0]
    twin = twin_match.twin
    if not twin.has_filelist:
        plan.problems.append(
            f"{want_kind} twin {twin.folder} has no readable filelist.xml"
        )
    if twin.is_core:
        plan.problems.append(f"{want_kind} twin {twin.folder} is a {CORE_PACKAGE}")

    if modfiles.normalize_key(twin.key) in analysis.enabled_keys:
        plan.problems.append(
            f"both copies of {target.name} are already enabled ({twin.key}); disable one first"
        )

    if not plan.ok:
        return plan

    old_key = target.entry.key
    new_entry = modfiles.PackageEntry(
        key=twin.key, comment=twin.name or twin.folder_name
    )
    new_packages = list(analysis.config_doc.packages)
    new_packages[target.index] = new_entry

    new_seps: list[modfiles.Separator] | None = None
    if analysis.separators_doc is not None:
        new_seps = _clone_separators(analysis.separators_doc.separators)
        # Drop any pre-existing inactive duplicate of twin.key before replacing old_key.
        _drop_key(new_seps, twin.key)
        for sep in new_seps:
            sep.mods = [twin.key if k == old_key else k for k in sep.mods]
        sync_separator_afters(new_packages, new_seps)

    above, below = _neighbours(new_packages, target.index)
    pair_note = (
        f"paired by Workshop id {twin.workshop_id}"
        if twin_match.by == "id"
        else "paired by name only"
    )
    plan.summary = [
        f"swap:      {target.name} ({pair_note})",
        f"from:      [{target.kind}] {old_key}",
        f"to:        [{twin.kind}] {twin.key}",
        f"position:  pos {target.index + 1}, section {target.section_title or '(no section)'}",
        f"neighbours: above={above} | below={below}",
    ]
    _set_result(plan, analysis, new_packages, new_seps)
    return plan


# --- Profiles -----------------------------------------------------------------


def profiles_dir(state_dir: Path) -> Path:
    """Return <state_dir>/profiles."""
    return state_dir / "profiles"


def _profile_file(state_dir: Path, name: str) -> Path:
    valid = modfiles.validate_profile_name(name)
    root = profiles_dir(state_dir)
    target = root / f"{valid}.json"
    if target.resolve().parent != root.resolve():
        raise modfiles.ModListError(f"invalid profile name {name!r}")
    return target


@dataclass(frozen=True)
class Profile:
    """A saved mod-list snapshot."""

    name: str
    saved_at: str
    packages: list[modfiles.PackageEntry]
    separators: list[modfiles.Separator] | None


def load_profile(state_dir: Path, name: str) -> Profile:
    """Load and parse a saved profile JSON file."""
    path = _profile_file(state_dir, name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise modfiles.ModListError(f"no profile named {name!r} at {path}") from err
    except (OSError, ValueError) as err:
        raise modfiles.ModListError(f"cannot read profile {path}: {err}") from err
    if not isinstance(data, dict) or not isinstance(data.get("packages"), list):
        raise modfiles.ModListError(f"profile {path} has an invalid format")
    packages: list[modfiles.PackageEntry] = []
    for item in data["packages"]:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise modfiles.ModListError(f"profile {path}: invalid package entry")
        pkg_name = item.get("name")
        packages.append(
            modfiles.PackageEntry(
                key=item["key"],
                comment=pkg_name if isinstance(pkg_name, str) else None,
            )
        )
    seps_raw = data.get("separators")
    seps: list[modfiles.Separator] | None
    if seps_raw is None:
        seps = None
    elif isinstance(seps_raw, list):
        seps = []
        for item in seps_raw:
            if not isinstance(item, dict):
                raise modfiles.ModListError(f"profile {path}: invalid separator entry")
            mods_raw = item.get("mods") or []
            if not isinstance(mods_raw, list) or not all(
                isinstance(k, str) for k in mods_raw
            ):
                raise modfiles.ModListError(f"profile {path}: invalid separator mods")
            after_raw = item.get("after")
            seps.append(
                modfiles.Separator(
                    id=str(item.get("id", "")),
                    title=str(item.get("title", "")),
                    after=str(after_raw) if isinstance(after_raw, str) else None,
                    mods=list(mods_raw),
                )
            )
    else:
        raise modfiles.ModListError(
            f"profile {path}: separators must be a list or null"
        )
    return Profile(
        name=name,
        saved_at=str(data.get("savedAt") or ""),
        packages=packages,
        separators=seps,
    )


def _profile_names(state_dir: Path) -> list[str]:
    """Return the names of the saved profiles, without the replaced copies."""
    names = [p.stem for p in profiles_dir(state_dir).glob("*.json")]
    return sorted(
        (n for n in names if not n.casefold().endswith(PREVIOUS_SUFFIX)),
        key=str.casefold,
    )


def list_profiles(state_dir: Path) -> list[Profile]:
    """Return all saved profiles sorted by name."""
    return [load_profile(state_dir, name) for name in _profile_names(state_dir)]


def profile_used_local_folders(game_dir: Path, state_dir: Path) -> dict[str, list[str]]:
    """Map normalized LocalMods folder name -> sorted list of saved profile names using it."""
    used: dict[str, list[str]] = {}
    for prof in list_profiles(state_dir):
        for folder in modfiles.local_folders_used(
            game_dir, [pkg.key for pkg in prof.packages]
        ):
            used.setdefault(folder, []).append(prof.name)
    return used


@dataclass
class ProfileSavePlan:
    """Plan for saving the current mod list as a named profile."""

    name: str
    target_path: Path
    overwrites: bool
    packages: list[modfiles.PackageEntry]
    separators: list[modfiles.Separator] | None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Return True when no problem blocks saving."""
        return not self.problems

    @property
    def previous_path(self) -> Path:
        """Return where a profile this save replaces is kept."""
        return self.target_path.with_name(f"{self.name}{PREVIOUS_SUFFIX}.json")


def plan_profile_save(
    analysis: modfiles.StateAnalysis, state_dir: Path, name: str
) -> ProfileSavePlan:
    """Build a plan to snapshot the current mod list and separators into a profile."""
    warnings: list[str] = []
    try:
        target = _profile_file(state_dir, name)
    except modfiles.ModListError as err:
        return ProfileSavePlan(
            name=name,
            target_path=profiles_dir(state_dir) / f"{name}.json",
            overwrites=False,
            packages=[],
            separators=None,
            problems=[str(err)],
        )
    packages = [
        modfiles.PackageEntry(key=m.entry.key, comment=m.entry.comment or m.name)
        for m in analysis.enabled
    ]
    seps = (
        _clone_separators(analysis.separators_doc.separators)
        if analysis.separators_doc is not None
        else None
    )
    if seps is None:
        warnings.append("Separators.xml not found; profile will save packages only")
    return ProfileSavePlan(
        name=name,
        target_path=target,
        overwrites=target.is_file(),
        packages=packages,
        separators=seps,
        # A mod that cannot load would make the profile one that `apply` refuses.
        problems=[*_existing_problems(analysis), *analysis.disk_problems],
        warnings=warnings,
    )


def apply_profile_save(
    plan: ProfileSavePlan,
    analysis: modfiles.StateAnalysis,
    data_dir: Path,
    now: datetime,
) -> Path:
    """Write a saved profile JSON file atomically, keeping the one it replaces.

    analysis is the state the plan was built from. Raises ModListError when a list file
    changed since it was read.
    """
    if not plan.ok:
        raise modfiles.ModListError("; ".join(plan.problems))
    sep_path = modfiles.separators_path(data_dir)
    _stop_if_changed(analysis.config_doc, analysis.config_doc.path)
    _stop_if_changed(analysis.separators_doc, sep_path)
    payload: dict[str, object] = {
        "schemaVersion": PROFILE_SCHEMA_VERSION,
        "name": plan.name,
        "savedAt": now.isoformat(timespec="seconds"),
        "packages": [{"key": p.key, "name": p.comment or ""} for p in plan.packages],
        "separators": (
            [
                {
                    "id": s.id,
                    "title": s.title,
                    "after": s.after,
                    "mods": list(s.mods),
                }
                for s in plan.separators
            ]
            if plan.separators is not None
            else None
        ),
    }
    replaced = _read_optional(plan.target_path)
    if replaced is not None:
        write_bytes_atomic(plan.previous_path, replaced)
    write_bytes_atomic(
        plan.target_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    )
    return plan.target_path


def _list_changes(
    old: Sequence[modfiles.PackageEntry], new: Sequence[modfiles.PackageEntry]
) -> list[str]:
    """Return plan lines for the packages one list has and the other does not."""
    old_keys = {p.key for p in old}
    new_keys = {p.key for p in new}
    added = [_pkg_label(p) for p in new if p.key not in old_keys]
    removed = [_pkg_label(p) for p in old if p.key not in new_keys]
    lines = [
        f"packages:  {len(old)} -> {len(new)} (+{len(added)} / -{len(removed)})",
        *(f"  added:   {name}" for name in added),
        *(f"  removed: {name}" for name in removed),
    ]
    kept_old = [p.key for p in old if p.key in new_keys]
    kept_new = [p.key for p in new if p.key in old_keys]
    moved = sum(a != b for a, b in zip(kept_old, kept_new))
    if moved:
        lines.append(f"order:     differs at {moved} of {len(kept_new)} kept mods")
    return lines


def _match_sections(
    old: Sequence[modfiles.Separator], new: Sequence[modfiles.Separator]
) -> dict[int, int]:
    """Pair the sections of two layouts, by id first and then by title."""
    pairs: dict[int, int] = {}
    for by in ("id", "title"):
        for i, before in enumerate(old):
            value = getattr(before, by)
            if i in pairs or not value:
                continue
            for j, after in enumerate(new):
                if j not in pairs.values() and getattr(after, by) == value:
                    pairs[i] = j
                    break
    return pairs


def _section_changes(
    old: Sequence[modfiles.Separator],
    new: Sequence[modfiles.Separator],
    packages: Sequence[modfiles.PackageEntry],
) -> list[str]:
    """Return plan lines for what replacing the old layout does to sections and to packages."""
    pairs = _match_sections(old, new)
    lines = [
        f"  section added:   {sep.title!r}"
        for j, sep in enumerate(new)
        if j not in pairs.values()
    ]
    lines += [
        f"  section removed: {sep.title!r}"
        for i, sep in enumerate(old)
        if i not in pairs
    ]
    lines += [
        f"  section renamed: {old[i].title!r} -> {new[j].title!r}"
        for i, j in pairs.items()
        if old[i].title != new[j].title
    ]
    if [pairs[i] for i in sorted(pairs)] != sorted(pairs.values()):
        lines.append("  the order of the sections changes")
    for pkg in packages:
        i, j = (_section_index_of_key(seps, pkg.key) for seps in (old, new))
        if i is None or j is None:
            stays = i is j
        else:
            stays = pairs.get(i) == j
        if not stays:
            was, now = modfiles.section_label(old, i), modfiles.section_label(new, j)
            lines.append(f"  {_pkg_label(pkg)}: section {was!r} -> {now!r}")
    if not lines and list(old) != list(new):
        lines.append("  only disabled mods, fallback positions or ids change")
    return lines


def plan_profile_apply(
    analysis: modfiles.StateAnalysis,
    game_dir: Path,
    state_dir: Path,
    name: str,
) -> ChangePlan:
    """Build a plan to apply a saved profile, stopping if a package's filelist is unusable."""
    plan = ChangePlan(action=f"profile apply {name}")
    try:
        profile = load_profile(state_dir, name)
    except modfiles.ModListError as err:
        plan.problems.append(str(err))
        return plan

    plan.problems += analysis.unknown_content  # both files are rewritten
    for pkg in profile.packages:
        problem = modfiles.filelist_problem(game_dir, pkg.key)
        if problem is not None:
            plan.problems.append(f"profile package {problem}")

    if profile.separators is None and analysis.separators_doc is not None:
        plan.warnings.append(
            f"profile {name!r} has no separators; only config_player.xml will be changed"
        )

    plan.summary = [
        f"profile:   {profile.name} (saved {profile.saved_at or 'unknown'})",
        *_list_changes(analysis.config_doc.packages, profile.packages),
    ]
    if profile.separators is not None and analysis.separators_doc is not None:
        current = analysis.separators_doc.separators
        enabled = {pkg.key for pkg in analysis.config_doc.packages}
        kept = [pkg for pkg in profile.packages if pkg.key in enabled]
        plan.summary += [
            f"separators: {len(profile.separators)} sections",
            *_section_changes(current, profile.separators, kept),
        ]
    _set_result(
        plan,
        analysis,
        list(profile.packages),
        _clone_separators(profile.separators)
        if profile.separators is not None
        else None,
    )
    return plan


# --- Atomic Writes, Backups & Restore ----------------------------------------


def backups_dir(state_dir: Path) -> Path:
    """Return <state_dir>/backups."""
    return state_dir / "backups"


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes to a sibling temporary file and atomically replace path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt" and path.exists():
            # mkstemp makes a file only the user can read.
            tmp_path.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _unique_timestamp_dir(parent: Path, now: datetime) -> Path:
    """Return an unused folder path named after the time in UTC, so names sort by age."""
    utc = now.astimezone(timezone.utc)  # noqa: UP017 - datetime.UTC needs Python 3.11
    base = utc.strftime("%Y%m%d-%H%M%S")
    candidate = parent / base
    if not candidate.exists():
        return candidate
    for idx in range(1, 1000):
        candidate = parent / f"{base}-{idx:02d}"
        if not candidate.exists():
            return candidate
    raise modfiles.ModListError(
        f"too many timestamp directories under {parent} for {base}"
    )


def create_backup(
    state_dir: Path,
    config_path: Path,
    sep_path: Path,
    *,
    reason: str,
    now: datetime,
    keep: int = MAX_BACKUPS,
) -> Path:
    """Copy config_player.xml (and Separators.xml if present) into a timestamped backup folder."""
    root = backups_dir(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    dest = _unique_timestamp_dir(root, now)
    dest.mkdir(parents=True, exist_ok=False)

    if config_path.is_file():  # missing only when a restore brings it back
        (dest / "config_player.xml").write_bytes(config_path.read_bytes())
    has_sep = sep_path.is_file()
    if has_sep:
        (dest / "Separators.xml").write_bytes(sep_path.read_bytes())
    meta = {
        "timestamp": dest.name,
        "createdAt": now.isoformat(timespec="seconds"),
        "reason": reason,
        "configPath": os.path.abspath(config_path),
        "separatorsPath": os.path.abspath(sep_path),
        "hasSeparators": has_sep,
    }
    (dest / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    prune_backups(state_dir, config_path, dest, keep=keep)
    return dest


def _backup_folders(state_dir: Path) -> list[Path]:
    """Return the backup folders this tool made, in no particular order."""
    root = backups_dir(state_dir)
    if not root.is_dir():
        return []
    return [
        p for p in root.iterdir() if p.is_dir() and _TIMESTAMP_DIR.fullmatch(p.name)
    ]


def prune_backups(
    state_dir: Path, config_path: Path, just_made: Path, *, keep: int = MAX_BACKUPS
) -> None:
    """Delete this install's oldest backups so that `keep` are left, just_made among them."""
    older = [
        info.path
        for info in list_backups(state_dir)
        if info.is_of(config_path) and info.path != just_made
    ]
    for old in older[keep - 1 :]:
        shutil.rmtree(old)


@dataclass(frozen=True)
class BackupInfo:
    """Metadata for one backup folder."""

    timestamp: str
    path: Path
    created_at: str
    reason: str
    config_path: str  # empty when the backup does not say
    has_config: bool
    has_separators: bool

    def is_of(self, config_path: Path) -> bool:
        """Return True when the backup was made of this config_player.xml."""
        return bool(self.config_path) and _same_place(self.config_path, config_path)

    @property
    def files(self) -> list[str]:
        """Return the names of the list files the backup holds."""
        held = (
            ("config_player.xml", self.has_config),
            ("Separators.xml", self.has_separators),
        )
        return [name for name, there in held if there]


def _age_key(backup: BackupInfo) -> tuple[datetime, str]:
    """Return a sort key by when the backup was made.

    The folder name alone is no guide: early versions named folders in local time, not UTC.
    The name breaks a tie, and stands in for a time that is missing or unreadable.
    """
    try:
        made = datetime.fromisoformat(backup.created_at)
    except ValueError:
        try:
            made = datetime.strptime(backup.timestamp[:15], "%Y%m%d-%H%M%S")
        except ValueError:  # the right shape, but no such date
            made = datetime.min
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)  # noqa: UP017 - as above
    return made, backup.timestamp


def _same_place(first: str | Path, second: str | Path) -> bool:
    a, b = (os.path.normcase(os.path.realpath(p)) for p in (first, second))
    return a == b


def list_backups(state_dir: Path) -> list[BackupInfo]:
    """Return available backups, newest first."""
    items: list[BackupInfo] = []
    for folder in _backup_folders(state_dir):
        created_at = ""
        reason = ""
        config_path = ""
        meta_path = folder / "meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            if isinstance(meta, dict):
                created_at = str(meta.get("createdAt") or "")
                reason = str(meta.get("reason") or "")
                config_path = str(meta.get("configPath") or "")
        items.append(
            BackupInfo(
                timestamp=folder.name,
                path=folder,
                created_at=created_at,
                reason=reason,
                config_path=config_path,
                has_config=(folder / "config_player.xml").is_file(),
                has_separators=(folder / "Separators.xml").is_file(),
            )
        )
    return sorted(items, key=_age_key, reverse=True)


def plan_restore(
    game_dir: Path,
    data_dir: Path,
    state_dir: Path,
    timestamp: str | None = None,
) -> ChangePlan:
    """Build a plan to restore config_player.xml and Separators.xml from a backup.

    Without a timestamp it takes this install's newest backup that has a config. The current
    files may be missing or unreadable: repairing them is what it is for.
    """
    plan = ChangePlan(action=f"restore {timestamp or 'latest'}")
    config_path = game_dir / "config_player.xml"
    root = backups_dir(state_dir)
    every = list_backups(state_dir)
    if not every:
        plan.problems.append(f"no backups found in {root}")
        return plan
    available = [b for b in every if b.is_of(config_path)]

    chosen: BackupInfo | None
    if timestamp is None:
        chosen = next((b for b in available if b.has_config), None)
        if chosen is None:
            plan.problems.append(f"no backup of {config_path} in {root}")
            return plan
        plan.warnings += [
            f"skipped {b.timestamp}: it holds no config_player.xml"
            for b in available[: available.index(chosen)]
        ]
    else:
        chosen = next((b for b in every if b.timestamp == timestamp), None)
        if chosen is None:
            names = ", ".join(b.timestamp for b in available[:5]) or "none"
            plan.problems.append(
                f"no backup {timestamp!r} in {root} (available: {names})"
            )
            return plan
        if not chosen.config_path:
            plan.warnings.append("this backup does not say which install it came from")
        elif not chosen.is_of(config_path):
            plan.problems.append(
                f"backup {timestamp} belongs to another install ({chosen.config_path})"
            )
            return plan

    if not chosen.has_config:
        plan.problems.append(f"backup {chosen.timestamp} is missing config_player.xml")
        return plan

    cfg_bytes = (chosen.path / "config_player.xml").read_bytes()
    try:
        restored_cfg = modfiles.parse_config_player_bytes(cfg_bytes)
    except modfiles.ModListError as err:
        plan.problems.append(
            f"backup {chosen.timestamp} config_player.xml invalid: {err}"
        )
        return plan

    sep_bytes: bytes | None = None
    if chosen.has_separators:
        sep_bytes = (chosen.path / "Separators.xml").read_bytes()
        try:
            modfiles.parse_separators_bytes(sep_bytes)
        except modfiles.ModListError as err:
            plan.problems.append(
                f"backup {chosen.timestamp} Separators.xml invalid: {err}"
            )
            return plan

    try:
        current = modfiles.load_config_player(game_dir)
    except modfiles.ModListError as err:
        changes = [f"packages:  {len(restored_cfg.packages)} (current list: {err})"]
        plan.warnings.append(
            "the whole config_player.xml goes back to this backup, game settings included"
        )
    else:
        changes = _list_changes(current.packages, restored_cfg.packages)
        if current.outside_text != restored_cfg.outside_text:
            plan.warnings.append(
                "game settings changed since this backup; the whole config_player.xml "
                "goes back, so those changes are reverted too"
            )
    reason = f" (made before: {chosen.reason})" if chosen.reason else ""
    files = "config_player.xml, Separators.xml" if sep_bytes else "config_player.xml"
    plan.summary = [
        f"restore:   backup {chosen.timestamp}{reason}",
        *changes,
        f"files:     {files}",
    ]
    if sep_bytes is None and modfiles.separators_path(data_dir).exists():
        plan.warnings.append(
            "this backup has no Separators.xml, so the current one stays as it is"
        )
    plan.raw_config_bytes = cfg_bytes
    plan.raw_separators_bytes = sep_bytes
    return plan


@dataclass(frozen=True)
class ApplyResult:
    """Outcome of writing config_player.xml and Separators.xml."""

    backup_dir: Path
    wrote_separators: bool
    post_analysis: modfiles.StateAnalysis
    notes: list[str] = field(default_factory=list)


def _read_optional(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _stop_if_changed(
    doc: modfiles.ConfigPlayerDoc | modfiles.SeparatorsDoc | None, path: Path
) -> None:
    """Raise ModListError when path no longer holds the bytes doc was parsed from.

    doc is None when the file did not exist. The game can rewrite its files as it exits, so
    this belongs after the check that it is not running.
    """
    if _read_optional(path) != (doc.raw_bytes if doc is not None else None):
        raise modfiles.ModListError(
            f"{path} changed on disk after it was read; nothing was changed, "
            "run the command again"
        )


def _planned_bytes(
    plan: ChangePlan, analysis: modfiles.StateAnalysis | None
) -> tuple[bytes, bytes | None]:
    """Return the new content of config_player.xml and, if it changes, Separators.xml."""
    if plan.raw_config_bytes is not None:
        return plan.raw_config_bytes, plan.raw_separators_bytes
    if analysis is None or plan.new_packages is None:
        raise modfiles.ModListError(f"{plan.action}: the plan holds nothing to write")
    config = modfiles.render_config_player(analysis.config_doc, plan.new_packages)
    doc = analysis.separators_doc
    if doc is None or plan.new_separators is None:
        return config, None
    separators = modfiles.render_separators(
        plan.new_separators,
        bom=doc.bom,
        eol=doc.eol,
        trailing_newline=doc.trailing_newline,
    )
    return config, separators


def _put_back(path: Path, original: bytes | None) -> None:
    """Give a file its earlier content again, if a write changed it."""
    if _read_optional(path) == original:
        return
    if original is None:
        path.unlink()
    else:
        write_bytes_atomic(path, original)


def _analyze_after_write(
    game_dir: Path, data_dir: Path, *, wrote_separators: bool
) -> tuple[modfiles.StateAnalysis, list[str]]:
    """Read everything again; return the state and notes on what was not written here."""
    notes: list[str] = []
    try:
        separators_doc = modfiles.load_separators(data_dir)
    except modfiles.ModListError as err:
        if wrote_separators:
            raise
        separators_doc = None  # it was like this before
        notes.append(f"Separators.xml was not part of this change: {err}")
    state = modfiles.analyze_state(
        game_dir,
        modfiles.load_config_player(game_dir),
        separators_doc,
        modfiles.build_catalog(game_dir, data_dir),
    )
    return state, notes


def apply_change_plan(
    plan: ChangePlan,
    analysis: modfiles.StateAnalysis | None,
    game_dir: Path,
    data_dir: Path,
    state_dir: Path,
    *,
    now: datetime,
    writer: Callable[[Path, bytes], None] | None = None,
) -> ApplyResult:
    """Back up both files, write them, and check that both hold what was planned.

    analysis is the state the plan was built from, None for a restore. Raises ModListError
    when a file changed since it was read, when a write fails (both files are put back, on
    Ctrl-C too), when a write did not land, or when the files landed but could not be checked.
    """
    if not plan.ok:
        raise modfiles.ModListError("; ".join(plan.problems))
    write_fn = writer or write_bytes_atomic
    config_path = game_dir / "config_player.xml"
    sep_path = modfiles.separators_path(data_dir)
    new_config, new_separators = _planned_bytes(plan, analysis)

    old_config = _read_optional(config_path)
    old_separators = _read_optional(sep_path)
    if analysis is not None:
        _stop_if_changed(analysis.config_doc, config_path)
        _stop_if_changed(analysis.separators_doc, sep_path)
    backup_dir = create_backup(
        state_dir, config_path, sep_path, reason=plan.action, now=now
    )

    try:
        write_fn(config_path, new_config)
        if new_separators is not None:
            write_fn(sep_path, new_separators)
    except BaseException as err:  # Ctrl-C between the writes must not leave one of them
        try:
            _put_back(config_path, old_config)
            _put_back(sep_path, old_separators)
        except OSError as rb_err:
            raise modfiles.ModListError(
                f"the write failed ({err!r}) AND rollback failed ({rb_err}); "
                f"backup is at {backup_dir}"
            ) from err
        if not isinstance(err, Exception):
            raise
        raise modfiles.ModListError(
            f"the write failed ({err}); rolled back cleanly (backup at {backup_dir})"
        ) from err

    try:
        lost = [
            path
            for path, want in ((config_path, new_config), (sep_path, new_separators))
            if want is not None and _read_optional(path) != want
        ]
        if not lost:
            post, notes = _analyze_after_write(
                game_dir, data_dir, wrote_separators=new_separators is not None
            )
    except (modfiles.ModListError, OSError) as err:
        raise modfiles.ModListError(
            f"the files were written, but the check after that failed ({err}); the backup "
            f"is at {backup_dir}. Run 'status' before you try again"
        ) from err
    if lost:
        raise modfiles.ModListError(
            f"{lost[0]} does not hold what was written; the backup is at {backup_dir}"
        )
    return ApplyResult(
        backup_dir=backup_dir,
        wrote_separators=new_separators is not None,
        post_analysis=post,
        notes=notes,
    )


# --- LocalMods Cleanup --------------------------------------------------------


@dataclass(frozen=True)
class CleanCandidate:
    """One unused LocalMods folder eligible for cleanup."""

    mod: modfiles.InstalledMod
    size_bytes: int
    last_modified: str
    workshop_twin_status: str | None
    used_in_profiles: list[str]


def _scan_no_follow(
    folder: Path,
) -> tuple[dict[str, tuple[int, int]], list[Path], float]:
    """Return ((size, mtime_ns) by relative path, links, newest change), entering no link.

    os.walk alone goes into Windows junctions, whatever followlinks says.
    """
    files_found: dict[str, tuple[int, int]] = {}
    links: list[Path] = []
    newest = os.lstat(folder).st_mtime
    for root, dirs, files in os.walk(folder):
        here = Path(root)
        links += [
            here / name
            for name in (*dirs, *files)
            if modfiles.is_link_or_junction(here / name)
        ]
        dirs[:] = [name for name in dirs if here / name not in links]
        for name in files:
            info = os.lstat(here / name)
            rel = (here / name).relative_to(folder).as_posix()
            files_found[rel] = (info.st_size, info.st_mtime_ns)
            newest = max(newest, info.st_mtime)
    return files_found, links, newest


def _folder_stats_no_follow(folder: Path, *, is_link: bool) -> tuple[int, str]:
    """Return (size_bytes, mtime_iso) without ever following junctions or symlinks."""
    if is_link:
        size, newest = 0, os.lstat(folder).st_mtime
    else:
        found, _links, newest = _scan_no_follow(folder)
        size = sum(file_size for file_size, _mtime in found.values())
    changed = datetime.fromtimestamp(newest).astimezone()
    return size, changed.isoformat(timespec="seconds")


def list_clean_candidates(
    analysis: modfiles.StateAnalysis, game_dir: Path, state_dir: Path
) -> tuple[list[CleanCandidate], list[CleanCandidate]]:
    """Return (unused_and_not_in_profiles, unused_but_in_profiles) for LocalMods."""
    used_profiles = profile_used_local_folders(game_dir, state_dir)
    enabled_keys = analysis.enabled_keys

    eligible: list[CleanCandidate] = []
    in_profiles: list[CleanCandidate] = []
    for mod in analysis.unused_local:
        prof_names = used_profiles.get(modfiles.fold_name(mod.folder_name), [])
        size_bytes, mtime = _folder_stats_no_follow(mod.folder, is_link=mod.is_link)
        twins = analysis.catalog.twins.get(mod.key, [])
        twin_status: str | None = None
        if twins:
            parts: list[str] = []
            for tm in twins:
                state = (
                    "enabled"
                    if modfiles.normalize_key(tm.twin.key) in enabled_keys
                    else "installed"
                )
                by_note = " by name" if tm.by == "name" else ""
                parts.append(
                    f"workshop {tm.twin.workshop_id or tm.twin.folder_name} {state}{by_note}"
                )
            twin_status = "; ".join(parts)
        item = CleanCandidate(
            mod=mod,
            size_bytes=size_bytes,
            last_modified=mtime,
            workshop_twin_status=twin_status,
            used_in_profiles=list(prof_names),
        )
        if prof_names:
            in_profiles.append(item)
        else:
            eligible.append(item)
    return eligible, in_profiles


@dataclass(frozen=True)
class CleanAction:
    """One validated folder removal action (move dir, or unlink junction/symlink)."""

    folder_name: str
    source: Path
    is_link: bool
    is_junction: bool
    link_target: str | None


@dataclass
class CleanPlan:
    """Dry-run and execution plan for `clean --remove`."""

    actions: list[CleanAction] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Return True when all requested folders pass safety checks."""
        return not self.problems


UNKNOWN_LIST_BLOCKS_CLEAN = (
    "the mod list in config_player.xml holds something this tool does not know, so it "
    "cannot tell which LocalMods folders are enabled; see status"
)


def plan_clean_remove(
    analysis: modfiles.StateAnalysis,
    game_dir: Path,
    state_dir: Path,
    folders: Sequence[str],
    *,
    even_if_in_profile: bool = False,
) -> CleanPlan:
    """Validate requested LocalMods folders for safe removal (move or link unlink)."""
    plan = CleanPlan()
    local_root = game_dir / "LocalMods"
    if not local_root.is_dir():
        plan.problems.append(f"LocalMods folder does not exist at {local_root}")
        return plan
    if analysis.config_doc.unknown is not None:
        # An entry the parser skipped may be an enabled mod, so "not enabled" is unknown.
        plan.problems.append(UNKNOWN_LIST_BLOCKS_CLEAN)
        return plan

    used_profiles = profile_used_local_folders(game_dir, state_dir)
    seen: set[str] = set()
    # Compared with the real names: Windows drops a trailing dot or space and knows short
    # names, so "Mod." would open the folder Mod and slip past the checks below.
    real_names = {modfiles.fold_name(n): n for n in os.listdir(local_root)}

    for raw_name in folders:
        p = Path(raw_name)
        if (
            not raw_name
            or p.is_absolute()
            or len(p.parts) != 1
            or raw_name in (".", "..")
            or "/" in raw_name
            or "\\" in raw_name
        ):
            plan.problems.append(
                f"{raw_name!r}: must be a direct child folder name inside LocalMods"
            )
            continue
        if raw_name.startswith("."):
            plan.problems.append(
                f"{raw_name!r}: dot-folders are ignored and cannot be removed"
            )
            continue
        norm = modfiles.fold_name(raw_name)
        if norm in seen:
            plan.problems.append(f"{raw_name!r}: listed more than once")
            continue
        seen.add(norm)

        if norm not in real_names:
            plan.problems.append(f"{raw_name!r}: not found in {local_root}")
            continue
        candidate = local_root / real_names[norm]

        junction = modfiles.is_junction(candidate)
        sym = candidate.is_symlink()
        is_link = sym or junction
        if not is_link and not candidate.is_dir():
            plan.problems.append(f"{raw_name!r}: not a folder")
            continue
        if sym and not junction and candidate.is_file():
            plan.problems.append(f"{raw_name!r}: points to a file, not a folder")
            continue

        if norm in analysis.enabled_local_folders:
            plan.problems.append(
                f"{raw_name!r}: currently enabled in config_player.xml; disable it first"
            )
            continue

        prof_names = used_profiles.get(norm, [])
        if prof_names and not even_if_in_profile:
            plan.problems.append(
                f"{raw_name!r}: used by saved profile(s) {', '.join(prof_names)} "
                "(pass --even-if-in-profile to allow)"
            )
            continue
        if prof_names and even_if_in_profile:
            plan.warnings.append(
                f"{raw_name!r} is referenced by saved profile(s): {', '.join(prof_names)}"
            )

        plan.actions.append(
            CleanAction(
                folder_name=candidate.name,
                source=candidate,
                is_link=is_link,
                is_junction=junction,
                link_target=modfiles.link_target(candidate),
            )
        )

    if not folders:
        plan.problems.append("no folders given to --remove")
    return plan


def _digests(folder: Path, names: Iterable[str]) -> dict[str, str]:
    """Return the SHA-256 of each named file under folder."""
    return {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in names}


def _move_folder(source: Path, dest: Path) -> None:
    """Move a mod folder, copying first when dest is on another drive.

    Raises ModListError when a copy would have to go through a link inside the folder, did
    not come out whole, or the original changed meanwhile or could not be cleared after it.
    """
    try:
        os.rename(source, dest)
    except OSError as err:
        if err.errno != errno.EXDEV:
            raise
    else:
        return
    found, links, _newest = _scan_no_follow(source)
    if links:
        raise modfiles.ModListError(
            f"{source} holds a link ({links[0]}) and {dest.parent} is on another drive; "
            "move this folder by hand"
        )
    shutil.copytree(source, dest)
    copied = _scan_no_follow(dest)[0]
    if copied.keys() != found.keys() or _digests(dest, copied) != _digests(
        source, found
    ):
        raise modfiles.ModListError(
            f"the copy at {dest} differs from {source}; the original was left in place"
        )
    # Last before the clearing: what was saved here since the copy began is in no copy.
    if _scan_no_follow(source)[:2] != (found, links):
        raise modfiles.ModListError(
            f"{source} changed while it was copied to {dest}; the original was left in place"
        )
    try:
        for name in found:  # Windows will not delete read-only files like git objects
            (source / name).chmod(stat.S_IWRITE | stat.S_IREAD)
        shutil.rmtree(source)
    except OSError as err:
        raise modfiles.ModListError(
            f"copied whole to {dest}, but {source} could not be cleared ({err}); "
            "delete what is left of it by hand"
        ) from err


def _remove_one(action: CleanAction, dest: Path, now: datetime) -> str:
    """Move one folder to dest, or unlink it and record its target there."""
    if not action.is_link:
        _move_folder(action.source, dest)
        return f"moved {action.folder_name} -> {dest}"
    dest.mkdir(parents=True, exist_ok=False)
    kind = "junction" if action.is_junction else "symlink"
    record = dest / "link-target.txt"
    record.write_text(
        f"kind: {kind}\n"
        f"link: {action.source}\n"
        f"target: {action.link_target or '(unknown)'}\n"
        f"removedAt: {now.isoformat(timespec='seconds')}\n",
        encoding="utf-8",
    )
    modfiles.unlink_link_or_junction(action.source)
    return (
        f"unlinked {kind} {action.folder_name} (target kept: {action.link_target}); "
        f"recorded at {record}"
    )


def apply_clean_remove(
    plan: CleanPlan, analysis: modfiles.StateAnalysis, state_dir: Path, *, now: datetime
) -> tuple[Path, list[str]]:
    """Execute a validated CleanPlan: move folders or unlink links into <state_dir>/removed/<ts>/.

    analysis is the state the plan was built from. Raises ModListError when
    config_player.xml changed since it was read or a folder could not be removed.
    """
    if not plan.ok:
        raise modfiles.ModListError("; ".join(plan.problems))
    _stop_if_changed(analysis.config_doc, analysis.config_doc.path)
    removed_root = state_dir / "removed"
    removed_root.mkdir(parents=True, exist_ok=True)
    batch_dir = _unique_timestamp_dir(removed_root, now)
    batch_dir.mkdir(parents=True, exist_ok=False)

    lines: list[str] = []
    for action in plan.actions:
        try:
            lines.append(_remove_one(action, batch_dir / action.folder_name, now))
        except (OSError, modfiles.ModListError) as err:
            done = "; ".join(lines) or "nothing"
            raise modfiles.ModListError(
                f"{action.folder_name}: {err} (done before that: {done})"
            ) from err
    return batch_dir, lines
