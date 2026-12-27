# Image for the trials with the real rclone. Build from the repo root:
#   docker build -f tests/trials/Dockerfile --build-arg BASE=<image with rclone and python> -t rbm-trials .
ARG BASE=fedora:45
FROM ${BASE}
RUN command -v rclone && command -v python3 || dnf -y install python3 python3-pip rclone procps-ng
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN python3 -m venv /venv && /venv/bin/pip install -q /src
# A stand-in for the desktop: writes down what the user would have been shown.
RUN printf '#!/bin/sh\nshift 2\nprintf "%%s: %%s\\n" "$1" "$2" >> /t/notify.log\n' > /usr/local/bin/notify-send && chmod +x /usr/local/bin/notify-send
ENV PATH=/venv/bin:/usr/local/bin:/usr/bin:/bin
