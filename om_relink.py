#!/usr/bin/env python3
r"""
om_relink.py - reconnects moved or renamed ORFs to their OM Workspace edits.

UNOFFICIAL. Not made or endorsed by OM Digital Solutions or Olympus.
Use at your own risk, without warranty. Read README.txt first.

Windows, Python 3.8 or later, no extra packages.
Run it with no options for a menu:   py om_relink.py

  py om_relink.py --check            show what could be reconnected
  py om_relink.py --apply            reconnect
  py om_relink.py --choose           decide photos that have two sets of edits
  py om_relink.py --undo             reverse the last change

  --archive       look in the archive folder instead of the finished folders
  --folder PATH   look in PATH instead (repeatable)
  --all           open every ORF, whatever its name or folder says

It never writes to photos or XMP files. In OM's database it changes only the
location columns of file_table.
"""
import argparse
import collections
import configparser
import csv
import ctypes
import datetime
import glob
import json
import ntpath
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKUP = os.path.join(HERE, "backups")
REPORTS = os.path.join(HERE, "reports")
SETTINGS = os.path.join(HERE, "om_relink_settings.ini")
CHOICES = os.path.join(HERE, "om_relink_choices.json")
TRIAL = os.path.join(HERE, "om_relink_trial.json")
COLS = ("file_path", "file_name", "disk_vsn", "path_key")
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}

# Filled in by load_settings()
DB = ""
FINISHED, ARCHIVE = [], []
OM_VERSION = 1201
KEEP = 20

SETTINGS_TEXT = r"""; Settings for om_relink.py. Lines starting with ; are notes.
[om_relink]

; OM Workspace's database
database = {database}

; Where moved photos end up. Separate several folders with |
finished = {finished}

; Optional: older photos, searched only when you ask for it
archive = {archive}

; Database version this tool was tested with. See "After an OM update" in README.txt
om_database_version = 1201

; How many backups and reports to keep
keep = 20
"""


def photos(n):
    return "1 photo" if n == 1 else "%d photos" % n


def stop(msg):
    sys.exit("STOPPED, nothing changed: " + msg)


def load_settings():
    global DB, FINISHED, ARCHIVE, OM_VERSION, KEEP
    if not os.path.exists(SETTINGS):
        setup()
    ini = configparser.ConfigParser(interpolation=None)
    try:
        ini.read(SETTINGS, encoding="utf-8-sig")
        s = ini["om_relink"]
        DB = s["database"].strip().strip('"')
        FINISHED = split_folders(s["finished"])
        ARCHIVE = split_folders(s.get("archive", ""))
        OM_VERSION = int(s.get("om_database_version", "1201"))
        KEEP = max(5, int(s.get("keep", "20")))
    except (configparser.Error, KeyError, ValueError) as x:
        stop("cannot read %s (%s). Delete it to run the setup again." % (SETTINGS, x))


def find_database(folder):
    """FileBasic.db inside a folder the user named, or None."""
    for tail in ("", "FileBasic.db", r"database\FileBasic.db", r"DB0100\database\FileBasic.db"):
        p = os.path.join(folder, tail.replace("\\", os.sep)) if tail else folder
        if os.path.isfile(p) and os.path.basename(p).lower() == "filebasic.db":
            return p
    return None


def ask_folder(prompt):
    """An existing folder, or '' for Enter."""
    while True:
        ans = input(prompt).strip().strip('"')
        if not ans:
            return ""
        if os.path.isabs(real(ans)) and os.path.isdir(real(ans)) and "|" not in ans:
            return ans
        print("  That folder was not found. Paste the full path, such as D:\\Photos\\Finished")


def setup():
    """First run: find OM's database and ask where photos are kept."""
    print("First-time setup. This only creates a settings file.\n")
    local = os.environ.get("LOCALAPPDATA", "")
    guesses = [os.path.join(local, *p) for p in
               (("OMDS", "OM Workspace"), ("OLYMPUS", "OM Workspace"),
                ("OLYMPUS", "Olympus Workspace"))] if local else []
    found = [d for d in map(find_database, guesses) if d]
    print("1. OM Workspace's database.")
    print("   OM shows its location under Tools > Options > Basic.")
    if found:
        print("   Found: " + found[0])
    while True:
        ans = input("   %s: " % ("Press Enter to use it, or paste another folder" if found
                                 else "Paste that folder")).strip().strip('"')
        db = found[0] if found and not ans else find_database(ans) if ans else None
        if db:
            break
        print("  No FileBasic.db there. Paste the folder that contains DB0100.")
    print("\n2. Where do you keep photos after moving or renaming them?")
    print("   Subfolders are included.")
    finished = []
    while True:
        ans = ask_folder("   Folder%s: " % (" (Enter when done)" if finished else ""))
        if ans:
            finished.append(ans)
        elif finished:
            break
    print("\n3. Optional: an archive of older photos, searched only when you ask.")
    archive = ask_folder("   Folder (Enter for none): ")
    with open(SETTINGS, "x", encoding="utf-8") as f:
        f.write(SETTINGS_TEXT.format(database=db, finished=" | ".join(finished), archive=archive))
    print("\nSaved in " + SETTINGS)


def split_folders(text):
    out = []
    for f in text.split("|"):
        f = f.strip().strip('"')
        if f:
            f = ntpath.normpath(f)
            out.append(f[0].upper() + f[1:])         # OM stores capital drive letters
    return out


# ---------- files on disk (all read-only) ----------

def real(path):
    """Hook for testing. Normally the path itself."""
    return path


def exists(path):
    return os.path.exists(real(path))


def drive_root(path):
    return ntpath.splitdrive(path)[0] + "\\"


def read_orf(path):
    """Capture time 'YYYY:MM:DD HH:MM:SS' (or '') and camera model."""
    found = {}
    with open(real(path), "rb") as f:
        head = f.read(8)
        if len(head) < 8 or head[:2] not in (b"II", b"MM"):
            return "", ""
        e = "<" if head[:2] == b"II" else ">"
        todo, seen = [struct.unpack(e + "I", head[4:8])[0]], set()
        while todo:
            off = todo.pop()
            if off in seen:
                continue
            seen.add(off)
            f.seek(off)
            raw = f.read(2)
            if len(raw) < 2:
                continue
            table = f.read(12 * struct.unpack(e + "H", raw)[0])
            for i in range(len(table) // 12):
                ent = table[12 * i:12 * i + 12]
                tag, typ, cnt = struct.unpack(e + "HHI", ent[:8])
                if tag == 0x8769:
                    todo.append(struct.unpack(e + "I", ent[8:])[0])
                elif tag in (0x0110, 0x9003):
                    size = SIZES.get(typ, 1) * cnt
                    if size <= 4:
                        val = ent[8:8 + size]
                    else:
                        f.seek(struct.unpack(e + "I", ent[8:])[0])
                        val = f.read(min(size, 256))
                    found[tag] = val.split(b"\0")[0].decode("latin1").strip()
    t = found.get(0x9003, "")
    if not re.fullmatch(r"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", t) or t.startswith("0000"):
        t = ""
    return t, found.get(0x0110, "")


def list_orfs(folders):
    """All ORF paths below the folders. Does not open any file."""
    out, problems = {}, []
    for root in folders:
        base = real(root)
        for folder, _, files in os.walk(base, onerror=lambda x: problems.append(str(x))):
            rel = os.path.relpath(folder, base)
            shown = root if rel == "." else ntpath.join(root, rel.replace(os.sep, "\\"))
            for name in files:
                if name.lower().endswith(".orf"):
                    p = ntpath.join(shown, name)
                    out[p.upper()] = p
    return list(out.values()), problems


def name_date(path):
    """What a filename says about the date:
    ('full', {dates}), ('monthday', (m, d)) or None if it says nothing.
    A six-digit date can be YYMMDD, DDMMYY or MMDDYY, so all are considered."""
    name = ntpath.basename(path)
    m = re.match(r"(20\d\d)([-_. ]?)(\d\d)\2(\d\d)(?!\d)", name)
    if m:
        options = [m.group(1, 3, 4)]
    else:
        m = re.match(r"(\d\d)(\d\d)(\d\d)(?=[-_ ])", name)
        a, b, c = m.groups() if m else ("", "", "")
        options = [(a, b, c), (c, b, a), (c, a, b)] if m else []
    dates = set()
    for y, mo, d in options:
        try:
            dates.add(datetime.date(int(y) if len(y) == 4 else 2000 + int(y), int(mo), int(d)))
        except ValueError:
            pass
    if dates:
        return "full", dates
    m = re.match(r"[A-Z_]([1-9A-C])(\d\d)\d{4}(?!\d)", name, re.I)   # camera name
    if m and 1 <= int(m.group(2)) <= 31:
        return "monthday", (int(m.group(1), 16), int(m.group(2)))
    return None


def folder_years(path):
    """Years named in the folders, such as 2023 or 2026_Europe."""
    return {int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d\d)(?!\d)", ntpath.dirname(path))}


# ---------- OM's database ----------

def om_time(v):
    if not v:
        return ""
    return "%04d:%02d:%02d %02d:%02d:%02d" % (
        v >> 40, v >> 32 & 255, v >> 24 & 255, v >> 16 & 255, v >> 8 & 255, v & 255)


def path_key(path, vsn):
    return "%s_%X" % (path.upper(), vsn & 0xFFFFFFFF)


def load_records():
    """Read OM's ORF records from a temporary copy of the database."""
    if not os.path.isfile(DB):
        stop("database not found: %s\nCheck the 'database' line in %s" % (DB, SETTINGS))
    if os.path.exists(DB + "-journal"):
        stop("OM Workspace is writing to its database. Close it and try again.")
    tmp = tempfile.mkdtemp(prefix="om_relink_")
    try:
        copy = os.path.join(tmp, "copy.db")
        shutil.copyfile(DB, copy)
        con = sqlite3.connect(copy)
        try:
            if con.execute("pragma integrity_check").fetchone()[0] != "ok":
                stop("the database copy is inconsistent. Close OM Workspace and try again.")
            version = con.execute("select version from version_info_table").fetchone()[0]
            if version != OM_VERSION:
                stop("OM's database is now version %s, but this tool was tested with %s.\n"
                     "See 'After an OM update' in README.txt." % (version, OM_VERSION))
            rows = con.execute(
                "select f.file_id, f.file_path, f.file_name, f.disk_vsn, f.path_key,"
                " f.shooting_date, coalesce(m.model_name,''),"
                " case when f.did_edit=1 then coalesce(length(m.filter_data),0) else 0 end"
                " from file_table f left join meta_table m on m.file_id=f.file_id").fetchall()
        except sqlite3.Error as x:
            stop("OM's database has a layout this tool does not know (%s).\n"
                 "See 'After an OM update' in README.txt." % x)
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = [dict(id=r[0], file_path=r[1], file_name=r[2], disk_vsn=r[3], path_key=r[4],
                time=om_time(r[5]), model=r[6], size=r[7])
           for r in rows if r[1].lower().endswith(".orf")]
    if any(path_key(r["file_path"], r["disk_vsn"]) != r["path_key"]
           for r in out if r["file_path"].isascii()):
        stop("OM now stores photo locations in a way this tool does not know.\n"
             "See 'After an OM update' in README.txt.")
    return out


def volume_serial(root):
    serial = ctypes.c_uint32(0)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root), None, 0, ctypes.byref(serial), None, None, None, 0)
    if not ok:
        stop("cannot read the serial number of drive " + root)
    return ctypes.c_int32(serial.value).value


def serial_for(path, records, cache):
    root = drive_root(path).upper()
    if root not in cache:
        vsn = volume_serial(root)
        known = {r["disk_vsn"] for r in records
                 if drive_root(r["file_path"]).upper() == root and r["disk_vsn"]}
        if known and vsn not in known:
            stop("drive %s has serial %X, which is not the one OM recorded for it."
                 % (root, vsn & 0xFFFFFFFF))
        cache[root] = vsn
    return cache[root]


# ---------- matching ----------

def load_choices():
    """Record numbers you decided to ignore."""
    if not os.path.exists(CHOICES):
        return set()
    try:
        with open(CHOICES, encoding="utf-8") as f:
            return set(json.load(f)["ignored_records"])
    except (ValueError, KeyError, TypeError):
        stop("cannot read %s. Rename or delete it to start your choices again." % CHOICES)


def save_choices(ids):
    with open(CHOICES + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"ignored_records": sorted(ids)}, f, indent=1)
    os.replace(CHOICES + ".tmp", CHOICES)


def split_records(records, ignored):
    """(missing, present): edited records whose file is gone although its
    drive is connected, and records whose file is where OM expects it."""
    roots, missing, present = {}, [], []
    for r in records:
        if not r["time"]:
            continue
        root = drive_root(r["file_path"]).upper()
        if root not in roots:
            roots[root] = exists(root)
        if not roots[root]:
            continue
        if exists(r["file_path"]):
            present.append(r)
        elif r["size"] and r["id"] not in ignored:
            missing.append(r)
    return missing, present


def pick_files(paths, known, missing, everything):
    """ORFs unknown to OM and dated within a day of a missing photo."""
    unknown = [p for p in paths if p.upper() not in known]
    if everything:
        return unknown
    days = set()
    for r in missing:
        d = datetime.date(*map(int, r["time"][:10].split(":")))
        days.update(d + datetime.timedelta(n) for n in (-1, 0, 1))
    by_monthday = collections.defaultdict(set)
    for d in days:
        by_monthday[d.month, d.day].add(d.year)
    all_years = {d.year for d in days}
    out = []
    for p in unknown:
        when = name_date(p)
        if when and when[0] == "full":
            wanted = bool(when[1] & days)
        else:
            years = by_monthday.get(when[1], set()) if when else all_years
            near = {y + n for y in folder_years(p) for n in (-1, 0, 1)}
            wanted = bool(years & near) if near else bool(years)
        if wanted:
            out.append(p)
    return out


def same_camera(a, b):
    return not a or not b or a == b


def match(files, missing, present):
    """files: [(path, time, model)] unknown to OM.
    Returns (matches, two_sets, unclear). A match is (old, new_path, empty),
    where empty is an unedited record already at new_path, or None."""
    matches, two_sets, unclear = [], [], []
    gone = collections.defaultdict(list)
    new = collections.defaultdict(list)
    here = collections.defaultdict(list)
    for r in missing:
        gone[r["time"]].append(r)
    for f in files:
        new[f[1]].append(f)
    for r in present:
        here[r["time"]].append(r)
    for time in sorted(gone):
        for model in sorted({r["model"] for r in gone[time]}):
            olds = [r for r in gone[time] if r["model"] == model]
            news = [f[0] for f in new[time] if same_camera(f[2], model)]
            now = [r for r in here[time] if same_camera(r["model"], model)]
            if len(news) + len(now) == 0:
                continue
            if len(news) + len(now) > 1:
                unclear.append(dict(time=time, olds=olds,
                                    places=news + [r["file_path"] for r in now]))
            elif len(olds) == 1 and news:
                matches.append((olds[0], news[0], None))
            elif len(olds) == 1 and not now[0]["size"]:
                matches.append((olds[0], now[0]["file_path"], now[0]))
            else:
                two_sets.append(dict(time=time, olds=olds, now=now[0] if now else None,
                                     path=news[0] if news else now[0]["file_path"]))
    return matches, two_sets, unclear


def read_files(paths):
    out, problems = [], []
    for i, p in enumerate(paths, 1):
        try:
            out.append((p,) + read_orf(p))
        except (OSError, struct.error) as x:
            problems.append("%s: %s" % (p, x))
        if i % 500 == 0:
            print("  opened %d of %d" % (i, len(paths)))
    return out, problems


def survey(folders, everything):
    """Compare OM's records with the folders. Changes nothing."""
    records = load_records()
    if not folders:
        stop("no such folder in your settings. Check " + SETTINGS)
    for f in folders:
        if not os.path.isdir(real(f)):
            stop("folder not found: %s\nIs the drive connected?" % f)
    missing, present = split_records(records, load_choices())
    print("Looking in: " + ", ".join(folders))
    paths, problems = list_orfs(folders)
    chosen = pick_files(paths, {r["file_path"].upper() for r in records}, missing, everything)
    print("ORFs there: %d, to open: %d" % (len(paths), len(chosen)))
    files, more = read_files(chosen)
    matches, two_sets, unclear = match(files, missing, present)
    problems += more
    odd = [r for r in records if not r["file_path"].isascii()]
    if not odd or any(path_key(r["file_path"], r["disk_vsn"]) != r["path_key"] for r in odd):
        for m in matches:                            # no proof of how OM stores these
            if not m[1].isascii():
                problems.append("%s: skipped, accented letters are not tested" % m[1])
        matches = [m for m in matches if m[1].isascii()]
        for g in [g for g in two_sets if not g["path"].isascii()]:
            problems.append("%s: skipped, accented letters are not tested" % g["path"])
        two_sets = [g for g in two_sets if g["path"].isascii()]
    used = {m[0]["id"] for m in matches} | {r["id"] for g in two_sets + unclear for r in g["olds"]}
    lost = [r for r in missing if r["id"] not in used]
    known = {r["file_path"].upper() for r in records}
    skipped = sum(p.upper() not in known for p in paths)
    return dict(records=records, matches=matches, two_sets=two_sets, unclear=unclear,
                lost=lost, problems=problems, skipped=skipped - len(chosen))


def location(r):
    return {c: r[c] for c in COLS}


def steps_for(old, path, occupant, records, serials):
    """Database steps that give the edits of `old` to the photo at `path`.
    If OM already has a record there, the two records trade places."""
    if occupant:
        return [dict(id=old["id"], before=location(old), after=location(occupant)),
                dict(id=occupant["id"], before=location(occupant), after=location(old))]
    vsn = serial_for(path, records, serials)
    return [dict(id=old["id"], before=location(old), after=dict(
        file_path=path, file_name=ntpath.basename(path), disk_vsn=vsn,
        path_key=path_key(path, vsn)))]


# ---------- changing the database ----------

def om_processes():
    text = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True,
                          text=True, errors="replace").stdout
    names = re.findall(r'^"([^"]+)"', text, re.M)
    return sorted({n for n in names if re.search(r"(om|olympus)[ _-]?workspace", n, re.I)})


def require_closed():
    running = om_processes()
    if running:
        stop("close OM Workspace first (running: %s)." % ", ".join(running))
    if os.path.exists(DB + "-journal"):
        stop("the database is in use. Close OM Workspace first.")
    if input("Is OM Workspace fully closed? Type YES: ").strip().upper() != "YES":
        stop("not confirmed.")


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def backup():
    os.makedirs(BACKUP, exist_ok=True)
    out = os.path.join(BACKUP, "FileBasic_%s.db" % stamp())
    with open(DB, "rb") as s, open(out, "xb") as d:
        data = s.read()
        d.write(data)
    with open(out, "rb") as f:
        if f.read() != data:
            stop("the backup does not match the database.")
    con = sqlite3.connect(out)
    ok = con.execute("pragma integrity_check").fetchone()[0]
    con.close()
    if ok != "ok":
        stop("the backup failed its integrity check.")
    return out


def change(steps):
    """Change the location of every record in steps, or of none."""
    uri = "file:" + DB.replace("\\", "/").replace("%", "%25").replace(" ", "%20").replace("#", "%23")
    if re.match(r"[A-Za-z]:", DB):
        uri = uri.replace("file:", "file:///", 1)
    con = sqlite3.connect(uri + "?mode=rw", uri=True, isolation_level=None, timeout=2)
    get = "select %s from file_table where file_id=?" % ",".join(COLS)
    put = "update file_table set %s where file_id=?" % ",".join(c + "=?" for c in COLS)
    try:
        con.execute("begin exclusive")
        for s in steps:
            if con.execute(get, (s["id"],)).fetchone() != tuple(s["before"][c] for c in COLS):
                raise RuntimeError("record %d has changed since it was checked" % s["id"])
        for s in steps:                              # lets two records trade places
            con.execute("update file_table set path_key=? where file_id=?",
                        ("om_relink_temporary_%d" % s["id"], s["id"]))
        for s in steps:
            if con.execute(put, [s["after"][c] for c in COLS] + [s["id"]]).rowcount != 1:
                raise RuntimeError("record %d could not be changed" % s["id"])
        for s in steps:
            if con.execute(get, (s["id"],)).fetchone() != tuple(s["after"][c] for c in COLS):
                raise RuntimeError("record %d did not read back correctly" % s["id"])
        if con.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("integrity check failed")
        con.execute("commit")
    except BaseException as x:
        if con.in_transaction:
            con.execute("rollback")
        stop(str(x) or type(x).__name__)
    finally:
        con.close()


def commit(steps, ignore, count):
    """Back up, change the records, and remember how to undo it."""
    print("Backup:", backup())
    note = os.path.join(BACKUP, "batch_%s.json" % stamp())
    with open(note + ".pending", "w", encoding="utf-8") as f:
        json.dump(dict(photos=count, steps=steps, ignored=sorted(ignore)), f, indent=1)
    try:
        change(steps)
    except SystemExit:
        os.remove(note + ".pending")                 # nothing was changed
        raise
    os.replace(note + ".pending", note)
    if ignore:
        save_choices(load_choices() | set(ignore))
    tidy()


def tidy():
    """Keep only the newest backups, batches and reports made by this tool."""
    for folder, pattern in ((BACKUP, "FileBasic_*.db"), (BACKUP, "batch_*.json*"),
                            (REPORTS, "relink_*.csv")):
        found = sorted(glob.glob(os.path.join(glob.escape(folder), pattern)))
        for old in found[:-KEEP]:
            try:
                os.remove(old)
            except OSError:
                pass


# ---------- what you see ----------

def write_report(s):
    os.makedirs(REPORTS, exist_ok=True)
    out = os.path.join(REPORTS, "relink_%s.csv" % stamp())
    rows = [("CAN RECONNECT", str(o["id"]), o["file_path"], p, o["time"],
             "OM has an unedited record there; it will be replaced" if e else "")
            for o, p, e in s["matches"]]
    for kind, name, note in (("two_sets", "TWO SETS OF EDITS", "use Choose"),
                             ("unclear", "UNCLEAR", "several photos from the same second")):
        for g in s[kind]:
            places = [g["path"]] if kind == "two_sets" else g["places"]
            rows.append((name, " | ".join(str(r["id"]) for r in g["olds"]),
                         " | ".join(r["file_path"] for r in g["olds"]),
                         " | ".join(places), g["time"], note))
    rows += [("NOT FOUND", str(r["id"]), r["file_path"], "", r["time"], "") for r in s["lost"]]
    with open(out, "x", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["result", "om_record", "old_location", "photo_now", "capture_time", "note"])
        w.writerows(rows)
    tidy()
    return out


def show(s):
    print()
    print("  Can reconnect:       %d" % len(s["matches"]))
    print("  Two sets of edits:   %d" % len(s["two_sets"]))
    print("  Unclear:             %d" % len(s["unclear"]))
    print("  Not found:           %d" % len(s["lost"]))
    for p in s["problems"][:10]:
        print("  Problem:", p)
    if len(s["problems"]) > 10:
        print("  ...and %d more problems" % (len(s["problems"]) - 10))
    print("  Details:", write_report(s))
    if s["lost"] and s["skipped"]:
        print("  %d ORFs were not opened, because their names or folders show other dates." % s["skipped"])
        print("  If a photo should have been found, try a Thorough check (--check --all).")
    print()


def do_check(folders, everything=False):
    s = survey(folders, everything)
    show(s)
    if s["matches"]:
        print("Nothing changed. Use Reconnect (--apply) to reconnect %s." % photos(len(s["matches"])))
    else:
        print("Nothing to reconnect.")
    if s["two_sets"]:
        print("Use Choose (--choose) to decide the %d with two sets of edits." % len(s["two_sets"]))


def trial_state():
    """'none', 'pending' or 'passed', for the database in use."""
    try:
        with open(TRIAL, encoding="utf-8") as f:
            t = json.load(f)
        return t["state"] if t["database"].lower() == DB.lower() else "none"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "none"


def set_trial(state, photo=""):
    with open(TRIAL, "w", encoding="utf-8") as f:
        json.dump(dict(database=DB, state=state, photo=photo), f, indent=1)


def trial_passed():
    """Ask about a trial photo that is waiting for an answer."""
    if trial_state() == "pending":
        with open(TRIAL, encoding="utf-8") as f:
            print("Your trial photo was:\n  " + json.load(f)["photo"])
        ans = input("Did OM show your edits on it, also in the Edit panel? Type YES or NO: ")
        if ans.strip().upper() == "YES":
            set_trial("passed")
        elif ans.strip().upper() == "NO":
            print("Then don't use this tool with your version of OM.")
            print("Use Undo to reverse the trial.")
        else:
            print("Look at the photo in OM first, then come back.")
    return trial_state() == "passed"


def do_apply(folders, everything=False):
    if trial_state() == "pending" and not trial_passed():
        return
    trial = trial_state() != "passed"
    if trial:
        print("This is your first time, so only ONE photo will be reconnected, as a trial.\n")
    require_closed()
    s = survey(folders, everything)
    show(s)
    todo = s["matches"]
    if trial:                                        # the simplest kind of change
        todo = [m for m in todo if not m[2]][:1]
    if not todo:
        print("Nothing to reconnect.")
        return
    if input("Reconnect %s? Type YES: " % photos(len(todo))).strip().upper() != "YES":
        print("Nothing changed.")
        return
    steps, ignore, serials = [], set(), {}
    for old, path, empty in todo:
        steps += steps_for(old, path, empty, s["records"], serials)
        if empty:
            ignore.add(empty["id"])
    commit(steps, ignore, len(todo))
    print("DONE. %s reconnected. Undo reverses this." % photos(len(todo)))
    if trial:
        set_trial("pending", todo[0][1])
        print("\nNow open OM Workspace and look at this photo:\n  " + todo[0][1])
        print("Check the Edit panel too, because a thumbnail can be an old copy.")
        print("Then close OM and choose Reconnect again.")


def do_choose(folders, everything=False):
    if not trial_passed():
        if trial_state() == "none":
            print("Use Reconnect first. It tries a single photo before anything else.")
        return
    require_closed()
    s = survey(folders, everything)
    groups = s["two_sets"]
    if not groups:
        print("No photo has two sets of edits to choose between.")
        return
    print("\nMore than one set of edits: %s. More bytes usually means more" % photos(len(groups)))
    print("settings were changed. The sets you don't pick stay in OM's database, unused.")
    print("If you replace what OM shows now, do one photo first and look at it in OM.\n")
    steps, ignore, picked, kept, serials = [], set(), 0, 0, {}
    fullest = keep_rest = False
    for i, g in enumerate(groups, 1):
        options = ([g["now"]] if g["now"] else []) + g["olds"]
        print("[%d of %d] %s   taken %s" % (i, len(groups), g["path"], g["time"]))
        for n, r in enumerate(options, 1):
            print("   %d  %3d bytes  %s" % (
                n, r["size"], "what OM shows now" if r is g["now"] else "from " + r["file_path"]))
        best = max(options, key=lambda r: r["size"])
        if g["now"] and keep_rest:
            pick = g["now"]
        elif not g["now"] and fullest:
            pick = best
        else:
            extra = "k = keep what OM shows now, for all the rest like this" if g["now"] \
                else "f = largest set, for all the rest like this"
            while True:
                ans = input("   Number, Enter = skip, %s, q = stop here: " % extra).strip().lower()
                if ans in ("", "q") or (ans == "k" and g["now"]) or (ans == "f" and not g["now"]):
                    break
                if ans.isdigit() and 1 <= int(ans) <= len(options):
                    break
            if ans == "q":
                break
            if ans == "":
                continue
            keep_rest, fullest = keep_rest or ans == "k", fullest or ans == "f"
            pick = g["now"] if ans == "k" else best if ans == "f" else options[int(ans) - 1]
        print("   -> %d" % (options.index(pick) + 1))
        ignore |= {r["id"] for r in options if r is not pick}
        if pick is g["now"]:
            kept += 1
        else:
            steps += steps_for(pick, g["path"], g["now"], s["records"], serials)
            picked += 1
    if not picked and not kept:
        print("Nothing changed.")
        return
    print("\nReconnect older edits: %d.  Keep what OM shows now: %d." % (picked, kept))
    if input("Save these choices? Type YES: ").strip().upper() != "YES":
        print("Nothing changed.")
        return
    commit(steps, ignore, picked + kept)
    print("DONE. Undo reverses all of these choices.")


def do_undo():
    batches = sorted(glob.glob(os.path.join(glob.escape(BACKUP), "batch_*.json")))
    if not batches:
        stop("there is nothing to undo.")
    with open(batches[-1], encoding="utf-8") as f:
        b = json.load(f)
    when = re.search(r"batch_(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)", os.path.basename(batches[-1]))
    print("The last change was made %s-%s-%s at %s:%s and covers %s."
          % (when.groups() + (photos(b["photos"]),)))
    require_closed()
    if input("Undo it? Type YES: ").strip().upper() != "YES":
        print("Nothing changed.")
        return
    print("Backup:", backup())
    change([dict(id=s["id"], before=s["after"], after=s["before"]) for s in b["steps"]])
    if b["ignored"]:
        save_choices(load_choices() - set(b["ignored"]))
    os.replace(batches[-1], batches[-1] + ".undone")
    if trial_state() == "pending":
        os.remove(TRIAL)
    print("UNDONE. OM's records are back to how they were before that change.")


def menu():
    actions = {"1": lambda: do_check(FINISHED), "2": lambda: do_apply(FINISHED),
               "3": lambda: do_choose(FINISHED), "4": do_undo, "5": lambda: do_check(ARCHIVE),
               "6": lambda: do_apply(ARCHIVE),
               "7": lambda: do_check(FINISHED, True)}
    while True:
        print("""
OM Workspace relink
  1  Check           see what can be reconnected (changes nothing)
  2  Reconnect       give moved photos their edits back
  3  Choose          decide photos that have two sets of edits
  4  Undo            reverse the last change
  5  Check archive   same as 1, in the archive folder
  6  Reconnect from archive
  7  Thorough check  open every ORF, slow (changes nothing)
  Q  Quit""")
        ans = input("Choice: ").strip().lower()
        if ans in ("q", ""):
            return
        if ans in actions:
            print()
            try:
                actions[ans]()
            except SystemExit as x:
                print(x)
            except KeyboardInterrupt:
                print("\nInterrupted. Use Check to see where things stand.")


def main():
    ap = argparse.ArgumentParser(description="Reconnect moved ORFs to their OM Workspace edits.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="show what could be reconnected")
    g.add_argument("--apply", action="store_true", help="reconnect")
    g.add_argument("--choose", action="store_true", help="decide photos with two sets of edits")
    g.add_argument("--undo", action="store_true", help="reverse the last change")
    ap.add_argument("--archive", action="store_true", help="look in the archive folder")
    ap.add_argument("--folder", action="append", help="look in this folder (repeatable)")
    ap.add_argument("--all", action="store_true", help="open every ORF")
    a = ap.parse_args()
    if os.name != "nt":
        sys.exit("This tool is for Windows only.")
    load_settings()
    if len(sys.argv) == 1:
        menu()
        return
    folders = split_folders("|".join(a.folder)) if a.folder else ARCHIVE if a.archive else FINISHED
    if a.undo:
        do_undo()
    elif a.choose:
        do_choose(folders, a.all)
    elif a.apply:
        do_apply(folders, a.all)
    else:
        do_check(folders, a.all)


if __name__ == "__main__":
    main()
