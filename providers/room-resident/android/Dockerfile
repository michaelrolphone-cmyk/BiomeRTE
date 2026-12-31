# Build the native app with this stage. No keys or APKs enter the build context.
FROM ubuntu:24.04 AS sdk
ENV ANDROID_HOME=/opt/android ANDROID_SDK_ROOT=/opt/android
ENV PATH="/opt/android/cmdline-tools/latest/bin:/opt/android/platform-tools:/opt/android/emulator:${PATH}"
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates curl openjdk-17-jdk-headless zip unzip && rm -rf /var/lib/apt/lists/*
RUN curl -fSL --retry 3 https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip -o /tmp/cli.zip \
    && echo '7ec965280a073311c339e571cd5de778b9975026cfcbe79f2b1cdcb1e15317ee  /tmp/cli.zip' | sha256sum -c - \
    && mkdir -p "$ANDROID_HOME/cmdline-tools" && unzip -q /tmp/cli.zip -d /tmp \
    && mv /tmp/cmdline-tools "$ANDROID_HOME/cmdline-tools/latest" && rm /tmp/cli.zip \
    && yes | sdkmanager --licenses >/dev/null \
    && sdkmanager 'platform-tools' 'platforms;android-35' 'build-tools;35.0.0'

FROM sdk AS emulator
RUN sdkmanager emulator 'system-images;android-34;default;x86_64' \
    && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 ffmpeg libasound2t64 libpulse0 libnss3 libx11-6 libxcomposite1 libxdamage1 libxi6 \
    libxkbcommon-x11-0 libxcb-cursor0 libgl1 libvulkan1 libxrandr2 libxrender1 libxtst6 \
    libxfixes3 libdbus-1-3 libfontconfig1 libopengl0 libglu1-mesa libusb-1.0-0 \
    && rm -rf /var/lib/apt/lists/*
ENV ANDROID_AVD_HOME=/data/avd ANDROID_USER_HOME=/data/.android
COPY bridge.py handset.py catalog.py interaction_proof.py app_identity.py RoomAppIdentity.java /
ENTRYPOINT ["python3", "-u", "/bridge.py"]

# Multiarch sidecar for the optional isolated ReDroid deployment.
FROM ubuntu:24.04 AS sidecar
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    adb python3 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY bridge.py handset.py catalog.py interaction_proof.py app_identity.py RoomAppIdentity.java /
ENTRYPOINT ["python3", "-u", "/bridge.py"]
