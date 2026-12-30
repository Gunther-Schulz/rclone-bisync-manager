"""The names that came back (came_back.py), by folder. A folder's line says how many files in it came back, the files in
folders below it among them: never that the folder came back whole, which nobody has written down."""

SHOWN = 5       # lines in a notification and at the job


def folder_of(name, folders):
    """The line a name belongs to: the outermost folder in `folders` above it, "" for a file in the job's own folder,
    None where its folder's line was not kept."""
    parts = name.split("/")
    if len(parts) == 1:
        return ""
    for i in range(1, len(parts)):
        if "/".join(parts[:i]) in folders:
            return "/".join(parts[:i])


def by_folder(entries):
    """[[folder, how many, how many of them changed]] of [(name, changed)]. A folder that holds such files itself takes
    those of the folders below it too."""
    holding = {name.rpartition("/")[0] for name, _ in entries} - {""}
    found = {}
    for name, changed in entries:
        row = found.setdefault(folder_of(name, holding), [0, 0])
        row[0] += 1
        row[1] += changed is True
    return [[folder, *row] for folder, row in sorted(found.items())]


def rows(group):
    """The folder lines of a group of came_back.Look.result; counted from its names where they are not written down."""
    return group.get("folders") or by_folder([(e[0], e[1]) for e in group["names"]])


def maybe_group(back):
    """The names of a resync that was cut off, in the form of a group."""
    names = [[n, False, None] for n in back.get("maybe") or ()]
    return {"names": names, "count": back.get("maybe_count") or 0, "folders": back.get("maybe_folders") or by_folder([(e[0], False) for e in names])}


def shown(group, some=SHOWN):
    """([("folder", folder, count, changed) or ("file", entry)], how many files they stand for): the fullest folders
    first, then the files of the job's own folder. A folder with one file is told as that file."""
    folders = {r[0] for r in rows(group)}
    found, covered = [], 0
    for folder, count, changed in sorted((r for r in rows(group) if r[0]), key=lambda r: (-r[1], r[0]))[:some]:
        one = next((e for e in group["names"] if folder_of(e[0], folders) == folder), None) if count == 1 else None
        found.append(("file", one) if one else ("folder", folder, count, changed))
        covered += count
    own = [("file", e) for e in group["names"] if "/" not in e[0]][:some - len(found)]
    return found + own, covered + len(own)


def trimmed(group):
    """No more of a group than `shown` needs, for the status that the window reads every second."""
    found, _ = shown(group)
    folders = {r[0] for r in rows(group)}
    names = [item[1] for item in found if item[0] == "file"]
    used = {item[1] for item in found if item[0] == "folder"} | {folder_of(e[0], folders) for e in names}
    return {**group, "names": names, "folders": [r for r in rows(group) if r[0] in used]}
