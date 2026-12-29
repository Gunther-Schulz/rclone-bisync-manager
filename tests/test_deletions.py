"""A run that deletes many files says so."""

import os
from datetime import datetime, timezone

import pytest

from rclone_bisync_manager.deletions import Watch, listing_file, read_listing


def write(path, files):
    path.write_text("# bisync listing v1 from 2026\n" + "".join(
        f'-{size:9} - - 2026-01-01T00:00:{second:02}.000000000+0000 "{name}"\n' for name, size, second in files))


@pytest.fixture
def job(tmp_path, monkeypatch):
    """run(before, after, gone_locally, options) -> result of a watched run."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("RCLONE_CACHE_DIR", raising=False)
    folder = tmp_path / "cache" / "rclone" / "bisync"
    folder.mkdir(parents=True)
    local = tmp_path / "my job"
    local.mkdir()
    listing = folder / ("r_x.." + str(local).strip("/").replace("/", "_").replace(" ", "_") + ".path2.lst")

    def run(before, after, gone_locally=(), options=None):
        write(listing, before)
        for name, *_ in before:
            if name not in gone_locally:
                (local / name).write_text("x")
        watch = Watch(str(local), options or {})
        write(listing, after)
        return watch.result()
    return run


FILES = [(f"f{i}", i, i) for i in range(10)]


def test_many_deletions_are_told_with_their_side(job):
    assert job(FILES, FILES[4:], ["f0", "f1"]) == (["f0", "f1"], ["f2", "f3"])


def test_a_few_deletions_are_ordinary(job):
    assert job(FILES, FILES[2:]) is None


def test_a_low_max_delete_makes_the_notice_earlier(job):
    files = [(f"g{i}", i, i % 60) for i in range(100)]
    assert job(files, files[4:]) is None
    assert job(files, files[4:], options={"max_delete": 5}) is not None


def test_a_renamed_folder_is_no_deletion(job):
    assert job(FILES, [("new-" + n, size, t) for n, size, t in FILES]) is None


def test_no_listing_no_notice(tmp_path):
    watch = Watch(str(tmp_path), {"workdir": str(tmp_path)})
    assert watch.result() is None


def test_names_are_unquoted(tmp_path):
    p = tmp_path / "l"
    p.write_text('-        2 - - 2026-12-27T10:49:03.845763460+0000 "q\\"u o.txt"\n')
    assert list(read_listing(str(p))) == ['q"u o.txt']


def test_the_listing_of_another_job_with_the_same_local_folder_is_not_taken(tmp_path):
    def find(remote_path):
        found = listing_file(remote_path, "/l", {"workdir": str(tmp_path)})
        return found and os.path.basename(found).split("..")[0]

    for name in ("r_old_docs", "r{aB1x}_a_b", "mnt_x_photos"):
        write(tmp_path / f"{name}..l.path2.lst", FILES)
    assert find("r:other") is None
    assert find("r:old/docs") == "r_old_docs"
    assert find("r:/a b/") == "r{aB1x}_a_b"
    assert find("alias:photos") == find("mnt:photos") == "mnt_x_photos"


def test_letters_of_other_alphabets_are_told_apart(tmp_path):
    write(tmp_path / "r_Документы..l_Документы.path2.lst", FILES)
    options = {"workdir": str(tmp_path)}
    write(tmp_path / "r_C++..l_C++.path2.lst", FILES)
    write(tmp_path / "r_दादा..l_दादा.path2.lst", FILES)
    write(tmp_path / "r_a..b..l_a..b.path2.lst", FILES)
    for name in ("C#", "दादी", "a-b"):
        assert listing_file(f"r:{name}", f"/l/{name}", options) is None
    for name in ("C++", "दादा", "a..b"):
        assert listing_file(f"r:{name}", f"/l/{name}", options)
    assert listing_file("alias:C++", "/l/C++", options) and not listing_file("alias:C++", "/l/C++", options, exact_only=True)
    assert listing_file("r:Фото", "/l/Фото", options) is None
    assert listing_file("r:Документы", "/l/Документы", options)


def test_of_two_jobs_with_one_local_folder_the_one_that_ran_is_watched(tmp_path):
    for name in ("r_a", "r_b"):
        write(tmp_path / f"{name}..l.path2.lst", FILES)
    watch = Watch("/l", {"workdir": str(tmp_path)})
    assert watch.result() is None
    write(tmp_path / "new", FILES[4:])
    os.replace(tmp_path / "new", tmp_path / "r_a..l.path2.lst")
    assert watch.result() == (["f0", "f1", "f2", "f3"], [])


def test_the_listing_is_found_with_an_option_for_local_folders(tmp_path):
    """rclone then names the local side `local:/path`."""
    write(tmp_path / "r_docs..local__l_docs.path2.lst", FILES)
    assert listing_file("r:docs", "/l/docs", {"workdir": str(tmp_path)}, exact_only=True)
    assert listing_file("r:docs", "/x/docs", {"workdir": str(tmp_path)}) is None


def test_one_file_changed_within_its_second_is_not_hidden(tmp_path):
    from rclone_bisync_manager.deletions import coarse_times
    local, work = tmp_path / "l", tmp_path / "w"
    local.mkdir()
    work.mkdir()
    at = 1_796_292_000
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    for name, ns in (("f", 600_000_000), ("g", 471_100_000)):
        (local / name).write_text("x")
        os.utime(local / name, ns=(0, at * 10**9 + ns))
    listing = work / f"nas_m..{str(local).strip('/').replace('/', '_')}.path2.lst"
    head = f'# bisync listing v1\n-        1 - - {stamp}.000000000+0000 "f"\n'
    listing.write_text(head + f'-        1 - - {stamp}.471100000+0000 "g"\n')
    assert coarse_times("nas:m", str(local), {"workdir": str(work)}) is None
    listing.write_text(head + f'-        1 - - {stamp}.000000000+0000 "g"\n')
    assert coarse_times("nas:m", str(local), {"workdir": str(work)}) == "1s"


@pytest.mark.parametrize("listed, real, options, expected", [
    (".000000000", 456_700_000, {}, "1s"), (".456000000", 456_700_000, {}, "1ms"),
    (".000000000", 0, {}, None), (".456700000", 456_700_000, {}, None),
    (".456700000", 956_700_000, {}, None),                  # changed twice within a second
    (".000000000", 456_700_000, {"modify_window": "2s"}, None), (".000000000", 456_700_000, {"compare": "size,checksum"}, None)])
def test_times_that_the_remote_keeps_less_exactly(tmp_path, listed, real, options, expected):
    from rclone_bisync_manager.deletions import coarse_times
    local, work = tmp_path / "l", tmp_path / "w"
    local.mkdir()
    work.mkdir()
    (local / "f").write_text("x")
    at = 1_796_292_000
    os.utime(local / "f", ns=(0, at * 10**9 + real))
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    name = f"nas_m..{str(local).strip('/').replace('/', '_')}.path2.lst"
    (work / name).write_text(f'# bisync listing v1\n-        1 - - {stamp}{listed}+0000 "f"\n-        1 - - {stamp}.000000000+0000 "gone"\n')
    assert coarse_times("nas:m", str(local), {"workdir": str(work), **options}) == expected
    (local / "f").write_text("xy")          # really changed
    os.utime(local / "f", ns=(0, at * 10**9 + real))
    assert coarse_times("nas:m", str(local), {"workdir": str(work), **options}) is None
