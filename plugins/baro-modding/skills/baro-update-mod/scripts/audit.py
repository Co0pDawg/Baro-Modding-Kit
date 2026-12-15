"""Audit a Barotrauma mod's loaded XML against the installed game (vanilla plus DLC packages).

Reads only the files the mod's filelist.xml loads, and the game's Content/ContentPackages/*.xml and
DLC/*/filelist.xml packages, then reports what is broken or stale:

  a. item/affliction/particle references that resolve to nothing in the mod or the game
  b. mod definitions that duplicate a game (or another mod) definition outside <override>
  c. per overridden item, how the mod copy differs from the current game definition
  d. texture=/file= paths that do not resolve
  e. element names no game item (or affliction) file uses, and attributes never seen on that element
  f. item variantof targets that are missing
  g. mod items that game item extensions (DLC <ItemExtensions>) select by tag or identifier

Barotrauma tag and attribute names are case-insensitive, so they are compared lowercased.

Usage: python -I audit.py ["<Barotrauma folder>"] --mod <mod folder> [--mods-dir DIR ...]
                          [--out FILE [--force]]
The game folder defaults to the BAROTRAUMA_DIR environment variable. Only .xml entries of the
mod's filelist are read as XML; other listed files (.sub, .png, ...) are only checked to exist.
Files in a <FileGroup> are read whether or not its <Conditional> holds.
A %ModDir:Other Package% path is looked up in the game's DLC, LocalMods and Mods folders, the
Workshop install folder (WorkshopMods/Installed under the game's user data folder), and each
--mods-dir (a folder of mod folders, or one mod folder). The audit only reads; --out refuses to
replace an existing report unless --force is given, and then keeps a backup.
Exit codes: 0 report written, 2 usage error or a mod filelist.xml that is not well-formed XML.
"""
import argparse
import datetime
import glob
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

WRAPPERS = {"items", "afflictions"}
PARTICLE_ROOTS = {"prefabs", "particles"}
PATH_ATTRS = {"texture", "file"}
PARTICLE_ATTRS = ("particle", "particles")

# Attributes whose comma-separated values name items by identifier or by tag.
ID_OR_TAG_ATTRS = {
    "requireditem": ("items", "identifiers", "identifier", "excludeditems", "excludedidentifiers"),
    "requireditems": ("items", "identifiers", "identifier", "excludeditems", "excludedidentifiers"),
    "containable": ("items", "identifiers", "identifier", "excludeditems", "excludedidentifiers"),
    "particleemitterhititem": ("identifiers",),
    "statuseffect": ("targets", "targetidentifiers", "targetnames", "targettags"),
}
# Attributes that name an affliction by identifier or by affliction type.
AFFLICTION_OR_TYPE_ATTRS = {
    "reduceaffliction": ("identifier", "type"),
    "suitabletreatment": ("identifier", "type"),
    "effect": ("resistancefor",),
}


def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def attrs_lower(el):
    return {k.lower(): v for k, v in el.attrib.items()}


def get(el, name):
    for k, v in el.attrib.items():
        if k.lower() == name:
            return v
    return None


def split_list(value):
    return [v.strip().lower() for v in (value or "").split(",") if v.strip()]


_listdir = {}


def find_ci(base, rel):
    """Resolve rel under base ignoring case. Return (path, exact_case) or (None, False)."""
    cur, exact = base, True
    for part in rel.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            cur = os.path.dirname(cur)
            continue
        if cur not in _listdir:
            try:
                _listdir[cur] = os.listdir(cur)
            except OSError:
                _listdir[cur] = []
        names = _listdir[cur]
        if part in names:
            cur = os.path.join(cur, part)
            continue
        match = [n for n in names if n.lower() == part.lower()]
        if not match:
            return None, False
        cur, exact = os.path.join(cur, match[0]), False
    return (cur, exact) if os.path.exists(cur) else (None, False)


def strip_moddir(value, own_names=()):
    """The path inside the package's own folder, or None when value points elsewhere.

    The game accepts %ModDir%, %ModDir:<package name>% and %ModDir:<Workshop id>% for
    the package's own folder (ContentPath.cs:44-54).
    """
    v = value.strip().replace("\\", "/")
    for name in ("%moddir%", *(f"%moddir:{n}%" for n in own_names)):
        if v.lower().startswith(name):
            return v[len(name):].lstrip("/")
    return None


def own_package_names(root):
    """Every lowercase name and the Workshop id a package can call itself by."""
    names = [get(root, "name") or "", *(get(root, "altnames") or "").split(","), get(root, "steamworkshopid") or ""]
    return tuple(n.strip().lower() for n in names if n.strip())


class Def:
    def __init__(self, ident, kind, source, file, el, override):
        self.ident, self.kind, self.source, self.file, self.el, self.override = ident, kind, source, file, el, override


def iter_defs(el, in_override=False):
    """Yield (identifier, element, in_override) for definitions under wrappers and <override>."""
    for child in el:
        t = local(child.tag)
        if not t:
            continue
        if t == "override":
            yield from iter_defs(child, True)
        elif t in WRAPPERS:
            yield from iter_defs(child, in_override)
        else:
            ident = get(child, "identifier")
            if ident and ident.strip():
                yield ident.strip().lower(), child, in_override


def defs_of_root(root):
    t = local(root.tag)
    if t == "override":
        return list(iter_defs(root, True))
    if t not in WRAPPERS and get(root, "identifier"):
        return [(get(root, "identifier").strip().lower(), root, False)]
    return list(iter_defs(root))


def package_entries(filelist, moddir, game_dir, display_base):
    """Return [(content type, absolute path or None, display path)] for one content package.

    Files inside a <FileGroup> are included whether or not its conditions hold, like the game's own
    ContentPackage.AllFiles.
    """
    out = []
    root = ET.parse(filelist).getroot()
    own_names = own_package_names(root)
    entries = [e for child in root for e in (child if local(child.tag) == "filegroup" else [child])]
    for e in entries:
        f = get(e, "file")
        if not f:
            continue
        rel = strip_moddir(f, own_names)
        base = moddir if rel is not None else game_dir
        rel = rel if rel is not None else f.strip().replace("\\", "/")
        path, _ = find_ci(base, rel)
        display = os.path.relpath(os.path.join(base, rel), display_base)
        out.append((local(e.tag), path, display.replace("\\", "/")))
    return out


class Index:
    def __init__(self):
        self.items, self.afflictions = {}, {}
        self.tags, self.aliases, self.affliction_types = set(), {}, set()
        # game files only: element tag -> attribute names seen, per definition kind
        self.elem_attrs = {"item": {}, "affliction": {}}
        self.particles = set()
        self.unloaded_particles = {}  # particle name -> mod file that defines it but is not loaded
        self.container_tags, self.jobs = set(), set()
        self.game_ref_values = set()  # values the game's own items reference by identifier or tag
        self.extensions = []  # (display file, <Extension> element)
        self.errors = []

    def add_other(self, kind, path, display):
        """Read a ContainerTag, Jobs or ItemExtensions file of a game package."""
        if path is None:
            self.errors.append(f"{display}: listed in a game filelist but not found")
            return
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as ex:
            self.errors.append(f"{display}: XML parse error: {ex}")
            return
        for ident, el, _ in defs_of_root(root):
            t = local(el.tag)
            if kind == "containertag" and t == "containertag":
                self.container_tags.add(ident)
            elif kind == "jobs" and t == "job":
                self.jobs.add(ident)
            elif kind == "itemextensions" and t == "extension":
                self.extensions.append((display, el))

    def add_file(self, kind, path, display, source):
        if path is None:
            self.errors.append(f"{display}: listed in {source} filelist but not found")
            return None
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as ex:
            self.errors.append(f"{display}: XML parse error: {ex}")
            return None
        target = self.items if kind == "item" else self.afflictions
        for ident, el, override in defs_of_root(root):
            d = Def(ident, kind, source, display, el, override)
            target.setdefault(ident, []).append(d)
            if source != "mod":
                self.game_ref_values.update(v for k, v, _ in collect_refs(d) if k in ("id_or_tag", "container", "idcard"))
            if kind == "item":
                self.tags.update(split_list(get(el, "tags")))
                for alias in split_list(get(el, "aliases")):
                    self.aliases.setdefault(alias, ident)
            else:
                t = get(el, "type")
                if t:
                    self.affliction_types.add(t.strip().lower())
        if source != "mod":
            seen = self.elem_attrs[kind]
            for el in root.iter():
                t = local(el.tag)
                if t:
                    seen.setdefault(t, set()).update(k.lower() for k in el.attrib)
        return root

    def add_particles(self, path, display, target=None):
        """Index the particle prefabs of one file (into self.particles, or into target if given)."""
        if path is None:
            self.errors.append(f"{display}: listed in a filelist but not found")
            return None
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as ex:
            self.errors.append(f"{display}: XML parse error: {ex}")
            return None
        names = particle_defs(root)
        if target is None:
            self.particles.update(names)
        else:
            for name in names:
                target.setdefault(name, display)
        return root

    def game_item(self, ident):
        """The definition the game uses now: the last game override, else the first game definition."""
        defs = [d for d in self.items.get(ident, []) if d.source != "mod"]
        overrides = [d for d in defs if d.override]
        return overrides[-1] if overrides else (defs[0] if defs else None)


def particle_defs(root):
    """Particle prefab names in a <prefabs>/<Particles> file: identifier= if given, else the tag."""
    names = []
    for child in root:
        t = local(child.tag)
        if t == "override":
            names += particle_defs(child)
        elif t:
            names.append((get(child, "identifier") or t).strip().lower())
    return names


def game_packages(game_dir):
    """Return [(source, filelist path, moddir)] for the vanilla packages and every DLC package."""
    pkgs = [("vanilla", p, None) for p in sorted(glob.glob(os.path.join(game_dir, "Content", "ContentPackages", "*.xml")))]
    for p in sorted(glob.glob(os.path.join(game_dir, "DLC", "*", "filelist.xml"))):
        pkgs.append(("dlc", p, os.path.dirname(p)))
    return pkgs


def collect_refs(d):
    """Yield (kind, value, context) for every item/affliction reference inside one mod definition."""
    root = d.el

    def walk(el, ancestors):
        t = local(el.tag)
        a = attrs_lower(el)
        in_fab = "fabricate" in ancestors
        if el is root:
            for name in ("variantof", "inheritfrom"):
                for v in split_list(a.get(name)):
                    yield "variant", v, f"Item@{name}"
            for v in split_list(a.get("cargocontaineridentifier")):
                yield "item", v, "Item@cargocontaineridentifier"
        else:
            if t == "fabricate":
                for v in split_list(a.get("suitablefabricators")):
                    yield "id_or_tag", v, "Fabricate@suitablefabricators"
            if t in ("requireditem", "item") and in_fab:
                for name in ("identifier", "identifiers"):
                    for v in split_list(a.get(name)):
                        yield "item", v, f"Fabricate/{el.tag}@{name}"
                if t == "item":
                    for name in ("tag", "tags"):
                        for v in split_list(a.get(name)):
                            yield "tag", v, f"Fabricate/{el.tag}@{name}"
            elif t == "preferredcontainer":
                for name in ("primary", "secondary"):
                    for v in split_list(a.get(name)):
                        yield "container", v, f"{el.tag}@{name}"
            elif t in ID_OR_TAG_ATTRS:
                for name in ID_OR_TAG_ATTRS[t]:
                    values = split_list(a.get(name))
                    # A list holding jobid:<job> is an ID-card access list; its other entries are
                    # card tags that submarine spawn points assign at runtime.
                    access = any(v.startswith("jobid:") for v in values)
                    for v in values:
                        kind = "idcard" if access or v.startswith("id_") else "id_or_tag"
                        yield kind, v, f"{el.tag}@{name}"
            if t in ("requireditem", "requireditems"):
                for name in ("tag", "tags"):
                    for v in split_list(a.get(name)):
                        yield "tag", v, f"{el.tag}@{name}"
            if t == "item" and "deconstruct" in ancestors:
                for v in split_list(a.get("identifier")):
                    yield "item", v, "Deconstruct/Item@identifier"
            if t == "spawnitem":
                for name in ("identifier", "identifiers"):
                    for v in split_list(a.get(name)):
                        yield "item", v, f"SpawnItem@{name}"
            if t == "affliction":
                for v in split_list(a.get("identifier")):
                    yield "affliction", v, "Affliction@identifier"
            if t == "damagemodifier":
                for v in split_list(a.get("afflictionidentifiers")):
                    yield "affliction", v, f"{el.tag}@afflictionidentifiers"
                for v in split_list(a.get("afflictiontypes")):
                    yield "affliction_type", v, f"{el.tag}@afflictiontypes"
            if t in AFFLICTION_OR_TYPE_ATTRS:
                for name in AFFLICTION_OR_TYPE_ATTRS[t]:
                    for v in split_list(a.get(name)):
                        yield "affliction_or_type", v, f"{el.tag}@{name}"
        for name in PARTICLE_ATTRS:
            for v in split_list(a.get(name)):
                yield "particle", v, f"{el.tag}@{name}"
        for child in el:
            if local(child.tag):
                yield from walk(child, ancestors + (t,))

    yield from walk(root, ())


def resolve_ref(kind, value, idx):
    """Return 'ok', 'alias' (only through an item alias), 'runtime' (no item carries it, but the
    game's own items reference the same value, or it is an ID-card access tag), 'unloaded' (a
    particle defined only in a mod file the filelist does not load) or 'missing'."""
    if kind in ("item", "variant"):
        if value in idx.items:
            return "ok"
        return "alias" if value in idx.aliases else "missing"
    if kind == "tag":
        return "ok" if value in idx.tags else "missing"
    if kind in ("id_or_tag", "container", "idcard"):
        if value in idx.items or value in idx.tags:
            return "ok"
        if kind == "container" and value in idx.container_tags:
            return "ok"
        if value.startswith("jobid:"):
            return "ok" if value[len("jobid:"):] in idx.jobs else "missing"
        if value in idx.aliases:
            return "alias"
        return "runtime" if kind == "idcard" or value in idx.game_ref_values else "missing"
    if kind == "affliction":
        return "ok" if value in idx.afflictions else "missing"
    if kind == "affliction_or_type":
        return "ok" if value in idx.afflictions or value in idx.affliction_types else "missing"
    if kind == "affliction_type":
        return "ok" if value in idx.affliction_types else "missing"
    if kind == "particle":
        if value in idx.particles:
            return "ok"
        return "unloaded" if value in idx.unloaded_particles else "missing"
    raise ValueError(kind)


# --- structural diff (check c) ---

def norm(name, value):
    v = (value or "").strip()
    if name == "tags":
        return frozenset(split_list(v))
    try:
        return float(v)
    except ValueError:
        pass
    return v.lower() if v.lower() in ("true", "false") else v


def key_of(el):
    for name in ("identifier", "type", "name"):
        v = get(el, name)
        if v:
            return local(el.tag), v.strip().lower()
    return local(el.tag), ""


def label(el, n):
    tag, k = key_of(el)
    return f"{el.tag}[{k}]" if k else (f"{el.tag}#{n + 1}" if n else el.tag)


def show(el):
    text = " ".join(f'{k}="{v}"' for k, v in el.attrib.items())
    s = f"<{el.tag} {text}".rstrip() + ">"
    s = s if len(s) <= 140 else s[:137] + "...>"
    kids = len([c for c in el if local(c.tag)])
    return s + (f" ({kids} children)" if kids else "")


def diff_elements(mod, game, path, out):
    ma, ga = attrs_lower(mod), attrs_lower(game)
    for name in sorted(set(ma) | set(ga)):
        if name not in ga:
            out.append(f"{path} @{name}: added in mod = {ma[name]!r}")
        elif name not in ma:
            out.append(f"{path} @{name}: missing in mod (game = {ga[name]!r})")
        elif norm(name, ma[name]) != norm(name, ga[name]):
            out.append(f"{path} @{name}: game = {ga[name]!r}, mod = {ma[name]!r}")
    groups = {}
    for side, parent in (("mod", mod), ("game", game)):
        for child in parent:
            if local(child.tag):
                groups.setdefault(key_of(child), {"mod": [], "game": []})[side].append(child)
    for key in groups:
        g = groups[key]
        for n in range(max(len(g["mod"]), len(g["game"]))):
            m = g["mod"][n] if n < len(g["mod"]) else None
            v = g["game"][n] if n < len(g["game"]) else None
            if m is not None and v is not None:
                diff_elements(m, v, f"{path}/{label(m, n)}", out)
            elif m is not None:
                out.append(f"{path}: + only in mod: {show(m)}")
            else:
                out.append(f"{path}: - only in game: {show(v)}")
    return out


# --- the audit ---

def audit(game_dir, mod_dir, mods_dirs=()):
    idx = Index()
    mod_filelist = os.path.join(mod_dir, "filelist.xml")
    mod_entries = package_entries(mod_filelist, mod_dir, game_dir, mod_dir)
    mod_roots = []  # (display, root)
    for kind, path, display in mod_entries:
        if kind in ("item", "afflictions"):
            root = idx.add_file("item" if kind == "item" else "affliction", path, display, "mod")
        elif kind == "particles":
            root = idx.add_particles(path, display)
        elif path is None:  # the game refuses to load a package with any listed file missing
            idx.errors.append(f"{display}: listed in mod filelist but not found")
            root = None
        elif kind == "text":
            continue  # it only has to exist
        elif not path.lower().endswith(".xml"):
            continue  # a .sub, image or other non-XML file: it only has to exist
        else:
            try:
                root = ET.parse(path).getroot()
            except ET.ParseError as ex:
                idx.errors.append(f"{display}: XML parse error: {ex}")
                root = None
        if root is not None:
            mod_roots.append((display, path, root))

    loaded = {os.path.normcase(os.path.abspath(p)) for _, p, _ in mod_entries if p}
    loaded.add(os.path.normcase(os.path.abspath(mod_filelist)))
    for dirpath, _, files in os.walk(mod_dir):
        for name in sorted(files):
            path = os.path.join(dirpath, name)
            if not name.lower().endswith(".xml") or os.path.normcase(os.path.abspath(path)) in loaded:
                continue
            try:
                root = ET.parse(path).getroot()
            except ET.ParseError:
                continue  # unloaded files are not audited; only their particle names are wanted
            if local(root.tag) in PARTICLE_ROOTS:
                display = os.path.relpath(path, mod_dir).replace("\\", "/")
                idx.add_particles(path, display, idx.unloaded_particles)

    dlc_dirs, versions = [], []
    for source, filelist, moddir in game_packages(game_dir):
        try:
            pkg = ET.parse(filelist).getroot()
        except ET.ParseError as ex:
            idx.errors.append(f"{os.path.relpath(filelist, game_dir).replace(os.sep, '/')}: XML parse error: {ex}")
            continue
        versions.append(f"{get(pkg, 'name')} {get(pkg, 'gameversion') or get(pkg, 'modversion') or ''}".strip())
        if moddir:
            dlc_dirs.append(moddir)
        for kind, path, display in package_entries(filelist, moddir, game_dir, game_dir):
            if kind in ("item", "afflictions"):
                idx.add_file("item" if kind == "item" else "affliction", path, display, source)
            elif kind in ("containertag", "jobs", "itemextensions"):
                idx.add_other(kind, path, display)
            elif kind == "particles":
                idx.add_particles(path, display)

    mod_defs = [d for defs in list(idx.items.values()) + list(idx.afflictions.values()) for d in defs if d.source == "mod"]
    mod_items = [d for d in mod_defs if d.kind == "item"]
    mod_package = ET.parse(mod_filelist).getroot()
    r = {"versions": versions, "mod_name": get(mod_package, "name") or os.path.basename(os.path.abspath(mod_dir)),
         "mod_gameversion": get(mod_package, "gameversion"),
         "errors": idx.errors, "mod_items": len(mod_items),
         "mod_afflictions": len(mod_defs) - len(mod_items)}

    # a + f: references
    missing, alias, variants, runtime, unloaded = [], [], [], [], []
    for d in mod_defs:
        for kind, value, ctx in collect_refs(d):
            state = resolve_ref(kind, value, idx)
            line = (d.file, d.ident, ctx, kind, value)
            if state == "missing":
                (variants if kind == "variant" else missing).append(line)
            elif state == "alias":
                alias.append(line + (idx.aliases[value],))
            elif state == "runtime":
                runtime.append(line)
            elif state == "unloaded":
                unloaded.append((d.file, d.ident, ctx, value, idx.unloaded_particles[value]))
    r["a_missing"], r["a_alias"], r["f_variants"] = missing, alias, variants
    r["a_runtime"], r["a_particles_unloaded"] = runtime, unloaded

    # g: game item extensions that select mod items
    ext_hits = []
    for display, ext in idx.extensions:
        tags = set(split_list(get(ext, "tags")))
        ident = (get(ext, "identifier") or "").strip().lower()
        adds = ", ".join(c.tag for c in ext if local(c.tag)) or "(nothing)"
        for d in mod_items:
            item_tags = set(split_list(get(d.el, "tags")))
            hit = sorted(tags & item_tags) if tags else ([ident] if ident == d.ident else [])
            if hit:
                how = f"tag {', '.join(hit)}" if tags else "identifier"
                ext_hits.append((d.file, d.ident, f"{display}:{ident}", how, adds))
    r["g_extensions"] = ext_hits

    # b: duplicates
    dups = []
    for d in mod_defs:
        if d.override:
            continue
        pool = idx.items if d.kind == "item" else idx.afflictions
        others = [o for o in pool[d.ident] if o is not d]
        game = [o for o in others if o.source != "mod"]
        if game:
            dups.append((d.file, d.ident, d.kind, "also defined in game: " + ", ".join(sorted({o.file for o in game}))))
        mod_twins = [o for o in others if o.source == "mod"]
        if mod_twins:
            dups.append((d.file, d.ident, d.kind, "defined more than once in mod: " + ", ".join(sorted({o.file for o in mod_twins}))))
    r["b_duplicates"] = dups

    # c: overrides vs current game definition
    overrides = []
    for d in mod_items:
        if not d.override:
            continue
        game = idx.game_item(d.ident)
        if game is None:
            overrides.append((d.file, d.ident, None, ["overrides an item the game does not define"]))
            continue
        overrides.append((d.file, d.ident, game.file, diff_elements(d.el, game.el, d.el.tag, [])))
    r["c_overrides"] = overrides

    # d: paths
    packages = installed_packages(game_dir, mods_dirs)
    own_names = own_package_names(mod_package)
    broken, case = [], []
    for display, path, root in mod_roots:
        owners = {id(el): ident for ident, el, _ in defs_of_root(root)}

        def walk(el, owner):
            owner = owners.get(id(el), owner)
            for k, v in el.attrib.items():
                if k.lower() in PATH_ATTRS and v.strip():
                    yield owner, el.tag, k, v
            for child in el:
                if local(child.tag):
                    yield from walk(child, owner)

        for owner, tag, attr, value in walk(root, "-"):
            status, detail = resolve_asset(value, path, mod_dir, game_dir, dlc_dirs, packages, own_names)
            if status == "missing":
                broken.append((display, owner, f"{tag}@{attr}", value, detail))
            elif status == "case":
                case.append((display, owner, f"{tag}@{attr}", value, detail))
    r["d_broken"], r["d_case"] = broken, case

    # e: elements / attributes unseen in game item (or affliction) files
    unknown_elems, unseen_attrs = [], {}
    for d in mod_defs:
        seen = idx.elem_attrs[d.kind]
        for el in d.el.iter():
            t = local(el.tag)
            if not t:
                continue
            if t not in seen:
                unknown_elems.append((d.file, d.ident, el.tag))
                continue
            for k in el.attrib:
                if k.lower() not in seen[t]:
                    unseen_attrs.setdefault((d.kind, t, k.lower()), []).append((d.file, d.ident))
    r["e_elements"], r["e_attributes"] = unknown_elems, unseen_attrs
    return r


def default_workshop_dirs():
    """The game's Workshop install folder on this platform, as a one-item list (or empty).

    The game keeps Workshop mods in WorkshopMods/Installed under SaveUtil.DefaultSaveFolder
    (ContentPackage.cs:309-312), which is LocalApplicationData/Daedalic Entertainment GmbH/
    Barotrauma (SaveUtil.cs:84-90): %LOCALAPPDATA% on Windows, ~/.local/share on Linux,
    ~/Library/Application Support on macOS. On Linux .NET maps LocalApplicationData to
    $XDG_DATA_HOME when that is set (a .NET runtime rule, not in the game's code), so it is
    used first.
    """
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    if not base:
        return []
    return [os.path.join(base, "Daedalic Entertainment GmbH", "Barotrauma", "WorkshopMods", "Installed")]


def _shown(path):
    """A folder for the report, with the home folder written as ~."""
    home = os.path.expanduser("~")
    full = os.path.abspath(path)
    if home and os.path.normcase(full).startswith(os.path.normcase(home) + os.sep):
        full = "~" + full[len(home):]
    return full.replace("\\", "/")


class Packages(dict):
    """Lowercased package name (and altnames) -> folder; `searched` lists the folders looked in."""

    def __init__(self, searched):
        super().__init__()
        self.searched = searched


def installed_packages(game_dir, mods_dirs=()):
    """Find installed packages in game_dir/DLC, LocalMods and Mods, the Workshop folder and mods_dirs."""
    game_folders = [os.path.join(game_dir, d) for d in ("DLC", "LocalMods", "Mods")]
    others = default_workshop_dirs() + list(mods_dirs)
    found = Packages([f"<game>/{d}" for d in ("DLC", "LocalMods", "Mods")] + [_shown(f) for f in others])
    folders = game_folders + others
    for folder in folders:
        filelists = sorted(glob.glob(os.path.join(glob.escape(folder), "*", "filelist.xml")))
        own = os.path.join(folder, "filelist.xml")
        for filelist in ([own] if os.path.isfile(own) else []) + filelists:
            try:
                root = ET.parse(filelist).getroot()
            except ET.ParseError:
                continue
            for name in [get(root, "name") or ""] + (get(root, "altnames") or "").split(","):
                if name.strip():
                    found.setdefault(name.strip().lower(), os.path.dirname(filelist))
    return found


def resolve_asset(value, xml_path, mod_dir, game_dir, dlc_dirs, packages=None, own_names=()):
    """Return ('ok'|'case'|'missing', detail) for one texture/file attribute value."""
    v = value.strip().replace("\\", "/")
    rel = strip_moddir(v, own_names)
    if rel is None and v.lower().startswith("%moddir:"):
        end = v.find("%", len("%moddir:"))
        name = v[len("%moddir:"):end]
        pkg_dir = (packages or {}).get(name.strip().lower())
        if pkg_dir is None:
            searched = "; ".join(getattr(packages, "searched", []))
            return "missing", f"refers to another package '{name}', not installed (searched: {searched})"
        found, exact = find_ci(pkg_dir, v[end + 1:].lstrip("/"))
        if found and os.path.isfile(found):
            return ("ok", "") if exact else ("case", f"on disk as {os.path.relpath(found, pkg_dir).replace(os.sep, '/')}")
        return "missing", f"not found in package '{name}'"
    if rel is not None:
        candidates = [(mod_dir, rel)]
    elif "/" not in v:
        candidates = [(os.path.dirname(xml_path), v)]
    else:
        candidates = [(game_dir, v)] + [(d, v) for d in dlc_dirs]
    for base, rel_path in candidates:
        found, exact = find_ci(base, rel_path)
        if found and os.path.isfile(found):
            if exact:
                return "ok", ""
            actual = os.path.relpath(found, base).replace("\\", "/")
            return "case", f"on disk as {actual}"
    return "missing", "not found"


# --- report ---

def render(r):
    lines = [f"# Mod audit report: {r['mod_name']}", "",
             f"Game packages: {'; '.join(r['versions'])}. Mod built for {r['mod_gameversion']}.",
             f"Mod definitions loaded: {r['mod_items']} items, {r['mod_afflictions']} afflictions.", "",
             "| Check | Count |", "|---|---|"]
    attrs_total = sum(len(v) for v in r["e_attributes"].values())
    counts = [
        ("Load errors (missing or unparsable files)", len(r["errors"])),
        ("a. Unresolved references", len(r["a_missing"])),
        ("a. References resolved only through an alias", len(r["a_alias"])),
        ("b. Duplicate definitions", len(r["b_duplicates"])),
        ("c. Overridden items (with differences)",
         f"{len(r['c_overrides'])} ({sum(1 for o in r['c_overrides'] if o[3])})"),
        ("c. Override differences, total lines", sum(len(o[3]) for o in r["c_overrides"])),
        ("d. Broken asset paths", len(r["d_broken"])),
        ("d. Asset paths that match only ignoring case", len(r["d_case"])),
        ("e. Element names not in any game item/affliction file", len(r["e_elements"])),
        ("e. Attributes never seen on that element in game files (unseen, check)",
         f"{len(r['e_attributes'])} names, {attrs_total} uses"),
        ("a. Runtime tags (ID-card access tags, or values the game's items also use)", len(r["a_runtime"])),
        ("a. Particles defined only in an unloaded mod file", len(r["a_particles_unloaded"])),
        ("f. Missing variantof/inheritfrom targets", len(r["f_variants"])),
        ("g. Mod items selected by game item extensions", len(r["g_extensions"])),
    ]
    lines += [f"| {k} | {v} |" for k, v in counts]

    def section(title, rows, empty="None."):
        lines.extend(["", f"## {title}", ""])
        lines.extend(rows if rows else [empty])

    section("Load errors", [f"- {e}" for e in r["errors"]])

    by_value = {}
    for f, ident, ctx, kind, value in r["a_missing"]:
        by_value.setdefault((kind, value), []).append(f"{f}:{ident}")
    rows = [f"- `{value}` ({kind}): {len(locs)} uses" for (kind, value), locs in
            sorted(by_value.items(), key=lambda kv: (-len(kv[1]), kv[0][1]))]
    section("a. Unresolved references, by value", rows)
    section("a. Unresolved references, every use",
            [f"- {f}:{ident}: {ctx} `{value}` ({kind})" for f, ident, ctx, kind, value in sorted(r["a_missing"])])
    section("a. References resolved only through an item alias (check)",
            [f"- {f}:{ident}: {ctx} `{value}` is an alias of `{target}`"
             for f, ident, ctx, kind, value, target in sorted(r["a_alias"])])
    section("a. Runtime tags: ID-card access tags set by spawn points, or values game items also reference (check)",
            [f"- {f}:{ident}: {ctx} `{value}`" for f, ident, ctx, kind, value in sorted(r["a_runtime"])])
    section("a. Particles defined only in a mod file that filelist.xml does not load",
            [f"- {f}:{ident}: {ctx} `{value}` (defined in {where})"
             for f, ident, ctx, value, where in sorted(r["a_particles_unloaded"])])
    section("b. Duplicate definitions (not inside `<override>`)",
            [f"- {f}:{ident} ({kind}): {why}" for f, ident, kind, why in sorted(r["b_duplicates"])])

    rows = []
    for f, ident, game_file, diffs in sorted(r["c_overrides"], key=lambda o: (o[0], o[1])):
        rows.append(f"### {f}:{ident}" + (f" vs {game_file}" if game_file else ""))
        rows.append("")
        rows.extend([f"- {line}" for line in diffs] or ["- identical to the game definition"])
        rows.append("")
    section("c. Overridden items vs the current game definition", rows)

    section("d. Broken asset paths",
            [f"- {f}:{owner}: {where} `{value}`: {detail}" for f, owner, where, value, detail in sorted(r["d_broken"])])
    section("d. Asset paths that match only ignoring case (the game corrects these when it loads them)",
            [f"- {f}:{owner}: {where} `{value}`: {detail}" for f, owner, where, value, detail in sorted(r["d_case"])])
    section("e. Element names used by mod items/afflictions that no game item/affliction file uses",
            [f"- {f}:{ident}: <{tag}>" for f, ident, tag in sorted(r["e_elements"])])
    rows = []
    for (kind, tag, attr), uses in sorted(r["e_attributes"].items()):
        where = ", ".join(sorted({f"{f}:{i}" for f, i in uses}))
        rows.append(f"- {kind} <{tag}> @{attr} ({len(uses)} uses, unseen, check): {where}")
    section("e. Attributes never seen on that element in game item/affliction files", rows)
    section("f. Missing variantof/inheritfrom targets",
            [f"- {f}:{ident}: {ctx} `{value}`" for f, ident, ctx, kind, value in sorted(r["f_variants"])])
    section("g. Mod items selected by game item extensions (they gain these components)",
            [f"- {f}:{ident}: {ext} by {how}, adds {adds}" for f, ident, ext, how, adds in sorted(r["g_extensions"])])
    return "\n".join(lines) + "\n"


def write_report(path, text, force=False):
    """Write the report atomically; an existing file needs force and is first backed up."""
    path = os.path.abspath(path)
    if os.path.exists(path):
        if not force:
            raise FileExistsError(f"{path} exists; pass --force to replace it (a backup is kept)")
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shutil.copy2(path, f"{path}.{stamp}.bak")
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def use_utf8_output():
    """Make stdout and stderr UTF-8, so names and paths in any language print when piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass


def main(argv=None):
    use_utf8_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game_dir", nargs="?", default=os.environ.get("BAROTRAUMA_DIR"),
                        help="Barotrauma folder (default: BAROTRAUMA_DIR)")
    parser.add_argument("--mod", required=True, help="mod folder, the one holding filelist.xml")
    parser.add_argument("--mods-dir", action="append", default=[],
                        help="another folder of installed mods for %%ModDir:Name%% paths (repeatable)")
    parser.add_argument("--out", help="write the markdown report here (default: stdout)")
    parser.add_argument("--force", action="store_true", help="replace an existing --out file (keeps a backup)")
    args = parser.parse_args(argv)
    if not args.game_dir:
        parser.error("no game folder: pass it as the first argument or set BAROTRAUMA_DIR")
    if not os.path.isfile(os.path.join(args.game_dir, "Content", "ContentPackages", "Vanilla.xml")):
        parser.error(f"no Content/ContentPackages/Vanilla.xml under {args.game_dir}")
    if not os.path.isfile(os.path.join(args.mod, "filelist.xml")):
        parser.error(f"no filelist.xml under {args.mod}")
    if args.out and os.path.exists(args.out) and not args.force:
        parser.error(f"{args.out} exists; pass --force to replace it (a backup is kept)")
    try:
        ET.parse(os.path.join(args.mod, "filelist.xml"))
    except ET.ParseError as ex:
        print(f"error: {os.path.join(args.mod, 'filelist.xml')} is not well-formed XML: {ex}", file=sys.stderr)
        return 2
    report = render(audit(args.game_dir, args.mod, args.mods_dir))
    if args.out:
        write_report(args.out, report, args.force)
        print(f"Wrote {args.out}")
    else:
        sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
