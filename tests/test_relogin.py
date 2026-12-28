"""Log in again: only the token changes, and nothing at all when the login is given up."""

import os
import stat

import pytest

from rclone_bisync_manager import relogin, tray_text as t
from rclone_bisync_manager import status_protocol as sp

CONF = """# mine
[cloud]
type = drive
team_drive = T1
token = {"access_token":"old"}

[cloud2]
type = drive
token = {"access_token":"other"}

[secret]
type = crypt
remote = cloud:folder
password = x=y

[nas]
type = sftp
host = h
"""


@pytest.fixture
def conf(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path}/bin:{os.environ['PATH']}")
    path = tmp_path / "conf" / "rclone.conf"
    path.parent.mkdir()
    path.write_text(CONF)
    path.chmod(0o600)
    return path


def rclone(conf, does):
    """A stand-in: $2 is the copy of the config that it is to work on."""
    f = conf.parent.parent / "bin" / "rclone"
    f.write_text(f"#!/bin/sh\n{does}\n")
    f.chmod(0o755)


def test_whose_login(conf, tmp_path):
    assert [relogin.account(str(conf), r) for r in ("cloud", "secret", "nas", "away")] == ["cloud", "cloud", None, None]
    conf.write_text("# Encrypted rclone configuration File\n\nRCLONE_ENCRYPT_V0:\nabc=\n")
    assert relogin.account(str(conf), "cloud") is None and relogin.account(str(tmp_path / "no"), "cloud") is None


def test_only_the_token_changes(conf):
    # It also changes another setting and goes on asking, as some clouds do.
    rclone(conf, """sed -i 's/"old"/"new"/; s/T1/T2/' "$2"; sleep 60""")
    good, said = relogin.login(str(conf), "cloud")
    assert good, said
    assert relogin._read(conf).get("cloud", "token") == '{"access_token":"new"}'
    assert sorted(conf.read_text().splitlines()) == sorted(CONF.replace('"old"', '"new"').splitlines())
    kept = [p for p in conf.parent.iterdir() if "before-login" in p.name]
    assert len(kept) == 1 and kept[0].read_text() == CONF and str(kept[0]) in said
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in conf.parent.iterdir())
    assert not list(conf.parent.parent.glob("rclone-login-*")) and not relogin._running


@pytest.mark.parametrize("does, limit, word", [("echo 'access denied'; exit 1", 60, "access denied"), ("sleep 60", 1, "Nobody logged in")])
def test_a_login_given_up_changes_nothing(conf, does, limit, word):
    rclone(conf, does)
    good, said = relogin.login(str(conf), "cloud", limit)
    assert not good and word in said and "Nothing was changed" in said
    assert conf.read_text() == CONF and len(list(conf.parent.iterdir())) == 1
    assert not list(conf.parent.parent.glob("rclone-login-*"))


def test_the_button_and_what_it_says():
    job = {sp.SYNC_STATUS: "FAILED", sp.JOB_ERROR: {"kind": "login", "message": "x", "account": {"conf": "/c/rclone.conf", "remote": "cloud"}}}
    assert t.job_view("j", job, {}).actions[0][0] == "login"
    q = t.login_question("j", {sp.SYNC_JOBS: {"j": job}})
    assert "/c/rclone.conf" in q.text and "copy" in q.text and "same account" in q.text
    job[sp.JOB_ERROR]["account"] = None
    assert "login" not in [a[0] for a in t.job_view("j", job, {}).actions] and t.login_question("j", {sp.SYNC_JOBS: {"j": job}}) is None


def test_addresses_are_short():
    from rclone_bisync_manager.reasons import first_error
    assert first_error('ERROR : x: Get "https://a.b/c?d=e&f=%28g": dial tcp').endswith('Get "https://a.b/c": dial tcp')


def test_a_token_that_the_cloud_refuses():
    from rclone_bisync_manager.reasons import cause
    assert "refuses the login" in cause("ERROR : googleapi: Error 401: Request had invalid authentication credentials. Expected OAuth 2 access token")
