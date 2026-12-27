"""A run that deletes many files says so."""

import os

import pytest

from rclone_bisync_manager.deletions import (
    Watch, had_files, listings_folder, make_listings_folder, read_listing, tidy_listings,
)


def write(path, files):
    path.write_text("# bisync listing v1 from 2026\n" + "".join(
        f'-{size:9} - - 2026-01-01T00:00:{second:02}.000000000+0000 "{name}"\n' for name, size, second in files))


@pytest.fixture
def job(tmp_path, monkeypatch):
    """run(before, after, gone_locally, options) -> result of a watched run."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    folder = tmp_path / "j"
    folder.mkdir(parents=True)
    local = tmp_path / "my job"
    local.mkdir()
    listing = folder / "whatever rclone calls it.path2.lst"

    def run(before, after, gone_locally=(), options=None):
        write(listing, before)
        for name, *_ in before:
            if name not in gone_locally:
                (local / name).write_text("x")
        watch = Watch(str(folder), str(local), options or {})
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
    watch = Watch(str(tmp_path), str(tmp_path), {})
    assert watch.result() is None


def test_names_are_unquoted(tmp_path):
    p = tmp_path / "l"
    p.write_text('-        2 - - 2026-12-27T10:49:03.845763460+0000 "q\\"u o.txt"\n')
    assert list(read_listing(str(p))) == ['q"u o.txt']


def test_of_several_listings_the_one_that_was_written_is_watched(tmp_path):
    folder = tmp_path / "j"
    folder.mkdir()
    for name in ("r_a", "r_b"):
        write(folder / f"{name}..l.path2.lst", FILES)
    watch = Watch(str(folder), "/l", {})
    assert watch.result() is None
    write(tmp_path / "new", FILES[4:])
    os.replace(tmp_path / "new", folder / "r_a..l.path2.lst")
    assert watch.result() == (["f0", "f1", "f2", "f3"], [])


def test_every_pair_of_folders_has_a_listings_folder_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.delenv("RCLONE_WORKDIR", raising=False)
    names = ["a", "a/b", "Fotos 2024", "Fotos_2024", "Fotos {alt}", "Fotos {neu}", "Фото"]
    folders = {listings_folder(f"/l/{n}", f"r:{m}", {}) for n in names for m in names}
    assert len(folders) == len(names) ** 2
    assert {os.path.dirname(f) for f in folders} == {str(tmp_path / "rclone/bisync/rclone-bisync-manager")}
    assert listings_folder("/l/a/", "r:a/", {}) == listings_folder("/l/./a", "r:a", {})
    assert listings_folder("/l/a", "r:/a", {}) != listings_folder("/l/a", "r:a", {}), "two places over SFTP"
    assert listings_folder("/l/a", "r:a", {"workdir": "/w"}).startswith("/w/rclone-bisync-manager/")


def test_listings_of_older_versions_are_taken_over_once(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.delenv("RCLONE_WORKDIR", raising=False)
    shared = tmp_path / "rclone" / "bisync"
    shared.mkdir(parents=True)
    for name in ("r_a..l_a", "r_b..l_b"):
        for ending in ("path1.lst", "path2.lst", "path2.lst-old"):
            write(shared / f"{name}.{ending}", FILES)
        os.utime(shared / f"{name}.path2.lst", (1, 1))
    (shared / "r_a..l_a.lck").write_text("x")
    folder, new = str(tmp_path / "own"), str(tmp_path / "other")
    make_listings_folder(new, {}, take_over=False)
    assert os.listdir(new) == []
    make_listings_folder(folder, {}, take_over=True)
    assert len(os.listdir(folder)) == 6 and had_files(folder)

    write(tmp_path / "written", FILES)
    own = os.path.join(folder, "r_a..l_a.path2.lst")
    os.replace(tmp_path / "written", own)
    assert tidy_listings(folder) is True
    assert sorted(os.listdir(folder)) == ["r_a..l_a.path1.lst", "r_a..l_a.path2.lst", "r_a..l_a.path2.lst-old"]
    make_listings_folder(folder, {}, take_over=True)
    assert len(os.listdir(folder)) == 3 and len(os.listdir(shared)) == 7 and len(read_listing(own)) == 10

    # an older version, or rclone by hand, has run since
    write(shared / "r_a..l_a.path2.lst", FILES[1:])
    os.utime(shared / "r_a..l_a.path2.lst", (4e9, 4e9))
    make_listings_folder(folder, {}, take_over=False)
    assert len(read_listing(own)) == 9 and len(os.listdir(folder)) == 3


def test_had_files_is_unknown_without_a_listing(tmp_path):
    assert had_files(str(tmp_path)) is None and tidy_listings(str(tmp_path)) is None
    write(tmp_path / "r_a..l.path2.lst", [])
    assert had_files(str(tmp_path)) is False
