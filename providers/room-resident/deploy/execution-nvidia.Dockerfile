# Runtime layer for an authorized Debian 12 x86_64 primary image. The existing
# template supplies SSH, the primary model and its private pinned solver store.
ARG BASE=debian:bookworm-slim
FROM ${BASE}
ARG RENDER_GID
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics
RUN set -eu; \
    . /etc/os-release; test "$ID:$VERSION_ID" = debian:12; \
    test "$(dpkg --print-architecture)" = amd64; \
    if ! getent group render >/dev/null; then groupadd --system ${RENDER_GID:+--gid "$RENDER_GID"} render; fi; \
    if [ -n "${RENDER_GID:-}" ]; then test "$(getent group render | cut -d: -f3)" = "$RENDER_GID"; fi; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates chromium chromium-sandbox fonts-liberation \
      libvulkan1 libegl1 libgl1 libglx0 libgbm1 libx11-6 libnss3 libatk1.0-0 \
      libstdc++6 python3 python3-numpy python3-pil util-linux; \
    python3 -I -c 'import numpy, PIL.Image, sqlite3, os, signal; assert hasattr(os,"pidfd_open") and hasattr(signal,"pidfd_send_signal")'; \
    chromium --version; \
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin -G render biome-room; \
    dpkg-query -W -f='${Package}=${Version}\n' | sort > /usr/share/biome-room-packages.txt; \
    rm -rf /var/lib/apt/lists/*
