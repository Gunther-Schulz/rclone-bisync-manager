# The README's installation on one distro. Build from the repo root, see run.sh.
ARG BASE
FROM ${BASE}
ARG PACKAGES
ARG EXTRA
RUN if command -v apt-get; then apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq --no-install-recommends $PACKAGES $EXTRA; \
    elif command -v dnf; then dnf -yq install $PACKAGES $EXTRA; \
    elif command -v zypper; then zypper -nq --gpg-auto-import-keys ref; zypper -nq install --no-recommends $PACKAGES $EXTRA; \
    else pacman -Syu --noconfirm --needed $PACKAGES $EXTRA; fi
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
# openSUSE names the version in its packages; elsewhere it is the plain python3
# Arch has Qt for Python in its packages, as the AUR package uses it
RUN p=python3; command -v zypper && p=python3.13; if command -v pacman; then $p -m venv --system-site-packages /venv && /venv/bin/pip install -q /src; else $p -m venv /venv && /venv/bin/pip install -q "/src[tray]"; fi
RUN getent passwd 1000 || echo "u:x:1000:1000::/tmp:/bin/sh" >> /etc/passwd
COPY tests/distros/inside.sh /inside.sh
