ARG PYTHON_IMAGE=python:3.11-alpine
FROM ${PYTHON_IMAGE} AS authority-platform
ARG TARGETPLATFORM
RUN --mount=type=bind,source=deploy/docker-services/images.py,target=/tmp/biomerte-build/images.py \
    python /tmp/biomerte-build/images.py runtime-platform --platform "$TARGETPLATFORM"

FROM authority-platform AS authority-runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    AIOHTTP_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 \
    YARL_NO_EXTENSIONS=1 FROZENLIST_NO_EXTENSIONS=1 PROPCACHE_NO_EXTENSIONS=1
ARG TARGETPLATFORM
# CPython musl wheels are available on arm64/amd64. Build against Alpine
# OpenSSL on 32-bit ARM, and remove its toolchain from the final image.
RUN apk add --no-cache openssl libffi && \
    if [ "$TARGETPLATFORM" = "linux/arm/v7" ]; then \
      apk add --no-cache --virtual .crypto-build build-base cargo openssl-dev libffi-dev pkgconf; \
    fi && \
    pip install --no-cache-dir aiohttp==3.14.5 cryptography==50.0.2 && \
    if [ "$TARGETPLATFORM" = "linux/arm/v7" ]; then apk del .crypto-build; fi && \
    python -c 'from cryptography.hazmat.primitives.asymmetric import rsa'
WORKDIR /app
COPY biomerte /app/biomerte
ARG BIOMERTE_SOURCE_REVISION
RUN case "$BIOMERTE_SOURCE_REVISION" in \
      '') ;; \
      *[!0-9a-f]*) exit 1 ;; \
      *) test "${#BIOMERTE_SOURCE_REVISION}" -eq 40 && \
         printf '{"schema":"biomerte-autodeploy-release/1","commit":"%s"}\n' \
             "$BIOMERTE_SOURCE_REVISION" > .biomerte-release.json ;; \
    esac
ENTRYPOINT ["python", "-m", "biomerte.service_daemon"]
CMD ["--role", "authority", "--config", "/config/service.json"]

# A prepared controller can remain fenced while its checkpoint is confirmed.
# Suppress startup probe failures without relaxing the normal post-ready checks.
FROM authority-runtime AS managed-controller
HEALTHCHECK --start-period=45s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8871/health',timeout=12).read()"]

FROM authority-runtime AS default
