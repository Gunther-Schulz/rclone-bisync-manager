"""Logging in again to a cloud whose login has run out.

rclone does the login (`rclone config reconnect`), on a private copy of rclone.conf. From the copy only the new token
is taken over: a login that is given up changes nothing, and no other setting can change along with it."""

import atexit
import configparser
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime

KEYS = ("token", "hostname")        # hostname: pCloud says at the login in which country the account lies
_running = set()


def conf_path(option=None):
    """The rclone.conf that the jobs use."""
    path = option or os.environ.get("RCLONE_CONFIG")
    if not path:
        try:
            said = subprocess.run(["rclone", "config", "file"], capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        path = said.splitlines()[-1] if said else None
    return os.path.realpath(os.path.expanduser(str(path))) if path else None


def _read(path):
    conf = configparser.RawConfigParser(strict=False, delimiters=("=",), comment_prefixes=("#", ";"))
    try:
        with open(path, encoding="utf-8") as f:
            conf.read_file(f)
    except (OSError, ValueError, configparser.Error):      # also an encrypted one
        return None
    return conf


def remotes(path):
    """The names of what is set up in rclone.conf, or None if it cannot be read."""
    conf = _read(path) if path else None
    return None if conf is None else sorted(conf.sections())


def account(path, remote):
    """The remote whose login a job needs, seen through crypt, alias and the like; None: not one with a login in the browser."""
    conf = _read(path) if path else None
    for _ in range(9):
        if conf is None or not conf.has_section(remote):
            return None
        if conf.get(remote, "token", fallback="").strip():
            return remote
        remote = conf.get(remote, "remote", fallback="").partition(":")[0]
    return None


def _with(text, section, new):
    """The text of rclone.conf with these values in this section, all else as it was."""
    lines, out, inside, left = text.splitlines(), [], False, dict(new)
    for line in lines:
        name = line.partition("=")[0].strip().lower()
        if line.strip().startswith("["):
            inside = line.strip() == f"[{section}]"
            out.append(line)
            if inside:
                out += [f"{k} = {v}" for k, v in left.items()]
        elif not (inside and name in new and "=" in line):
            out.append(line)
    return "\n".join(out) + "\n"


def take_over(path, remote, new):
    """Write the new login into rclone.conf. Returns the path of the copy of what was there before."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    kept = f"{path}.before-login-{datetime.now():%Y%m%d-%H%M%S}"
    folder = os.path.dirname(path)
    changed = _with(text, remote, new)
    with open(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    fd, temporary = tempfile.mkstemp(dir=folder, prefix=".rclone.conf.")
    try:
        with open(fd, "w", encoding="utf-8") as f:
            f.write(changed)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temporary, os.stat(path).st_mode & 0o777)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
    return kept


def login(path, remote, limit=600):
    """Let rclone open the browser and wait for the login. Returns (good, message)."""
    before = _read(path)
    if before is None or not before.has_section(remote):
        return False, f"{path} cannot be read. Nothing was changed."
    if _running:
        return False, "A login is already waiting in the browser."
    old = before.get(remote, "token", fallback="")
    folder = tempfile.mkdtemp(prefix="rclone-login-", dir=os.environ.get("XDG_RUNTIME_DIR") or None)
    copy, said = os.path.join(folder, "rclone.conf"), os.path.join(folder, "said")
    new, process = {}, None
    try:
        shutil.copyfile(path, copy)
        os.chmod(copy, 0o600)
        with open(said, "w") as out:
            process = subprocess.Popen(["rclone", "--config", copy, "config", "reconnect", f"{remote}:", "--auto-confirm"],
                                       stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        _running.add(process)
        end = time.monotonic() + limit
        while time.monotonic() < end:
            over = process.poll() is not None
            now = _read(copy)
            token = now.get(remote, "token", fallback="") if now is not None and now.has_section(remote) else ""
            if token and token != old:
                # Some clouds go on asking which drive it is. That stays as it was.
                new = {k: now.get(remote, k) for k in KEYS if now.get(remote, k, fallback="")}
                break
            if over:
                break
            time.sleep(0.3)
        if not new:
            if process.poll() is None:
                return False, f"Nobody logged in within {limit // 60} minutes. Nothing was changed."
            with open(said, errors="replace") as f:
                lines = [x.strip() for x in f if x.strip()]
            return False, f"The login did not work. Nothing was changed. rclone says: {lines[-1][:300] if lines else 'nothing'}"
        kept = take_over(path, remote, new)
        return True, f"The new login is in {path}. The file as it was before: {kept}"
    except OSError as e:
        return False, f"The login could not be stored: {e.strerror or e}"
    finally:
        if process is not None:
            _end(process)
            _running.discard(process)
        shutil.rmtree(folder, ignore_errors=True)


def _end(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@atexit.register
def _end_all():
    for process in list(_running):
        process.terminate()
