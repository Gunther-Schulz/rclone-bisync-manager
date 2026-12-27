"""A run that deletes many files says so."""

import os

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
    listing = folder / ("r_x.." + str(local).strip("/").replace("/", "_").replace(" ", "_").replace("-", "_") + ".path2.lst")

    def run(before, after, gone_locally=(), options=None):
        write(listing, before)
        for name, *_ in before:
            if name not in gone_locally:
                (local / name).write_text("x")
        watch = Watch("r:x", str(local), options or {})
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
    watch = Watch("r:x", str(tmp_path), {"workdir": str(tmp_path)})
    assert watch.path is None and watch.result() is None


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
    assert find("r:docs") is None
    assert find("r:old/docs") == "r_old_docs"
    assert find("r:/a b/") == "r{aB1x}_a_b"
    assert find("alias:photos") == "mnt_x_photos"
