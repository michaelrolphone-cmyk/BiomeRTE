# syntax=docker/dockerfile:1
# An offline build input is the provider-approved Chrome stable amd64 .deb.
# Never install into the running primary. Bind the GPU at container creation.
ARG BASE
FROM ${BASE}
ARG BASE
ARG RENDER_GID
ARG CHROME_SHA256
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics
RUN --mount=type=bind,source=google-chrome-stable.deb,target=/tmp/google-chrome-stable.deb,readonly \
    set -eu; \
    . /etc/os-release; test "$ID:$VERSION_ID" = ubuntu:24.04; \
    test "$(dpkg --print-architecture)" = amd64; \
    printf '%s\n' "$BASE" | grep -Eq '@sha256:[0-9a-f]{64}$'; \
    printf '%s\n' "$RENDER_GID" | grep -Eq '^[1-9][0-9]*$'; \
    printf '%s\n' "$CHROME_SHA256" | grep -Eq '^[0-9a-f]{64}$'; \
    printf '%s  /tmp/google-chrome-stable.deb\n' "$CHROME_SHA256" | sha256sum -c -; \
    test "$(dpkg-deb -f /tmp/google-chrome-stable.deb Package)" = google-chrome-stable; \
    test "$(dpkg-deb -f /tmp/google-chrome-stable.deb Architecture)" = amd64; \
    if ! getent group render >/dev/null; then groupadd --gid "$RENDER_GID" render; fi; \
    test "$(getent group render | cut -d: -f3)" = "$RENDER_GID"; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      /tmp/google-chrome-stable.deb ca-certificates fonts-liberation \
      libvulkan1 libegl1 libgl1 libglx0 libgbm1 libx11-6 libnss3 libatk1.0-0t64 \
      libstdc++6 python3 python3-numpy python3-pil util-linux; \
    python3 -I -c 'import numpy, PIL.Image, sqlite3, os, signal; assert hasattr(os,"pidfd_open") and hasattr(signal,"pidfd_send_signal")'; \
    google-chrome --version; \
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin -G render biome-room; \
    dpkg-query -W -f='${Package}=${Version}\n' | sort > /usr/share/biome-room-packages.txt; \
    rm -rf /var/lib/apt/lists/*
