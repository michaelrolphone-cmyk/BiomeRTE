ARG PYTHON_IMAGE=python:3.11-alpine@sha256:7fbad8e4652eae0186429a6f26cf5b23e27e8c6fd7ac4d0cfd7a6988cdeea1e1
FROM ${PYTHON_IMAGE}
ARG TARGETPLATFORM
RUN apk add --no-cache openssl libffi ca-certificates && \
    if [ "$TARGETPLATFORM" = "linux/arm/v7" ]; then apk add --no-cache --virtual .crypto-build build-base cargo openssl-dev libffi-dev pkgconf; fi && \
    pip install --no-cache-dir cryptography==50.0.2 && \
    if [ "$TARGETPLATFORM" = "linux/arm/v7" ]; then apk del .crypto-build; fi
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY biomerte /app/biomerte
COPY deploy/configuration/run.py /app/run.py
RUN chmod -R a+rX /app && mkdir -p /state && chown 65532:65532 /state && chmod 700 /state
USER 65532:65532
EXPOSE 8788
ENTRYPOINT ["python", "/app/run.py"]
CMD ["serve"]
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s CMD ["python", "/app/run.py", "health"]
