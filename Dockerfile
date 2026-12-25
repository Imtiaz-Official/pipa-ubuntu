ARG UBUNTU_VERSION=26.04
FROM ubuntu:${UBUNTU_VERSION}

ENV UBUNTU_VERSION=${UBUNTU_VERSION}
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    apt-utils \
    bash \
    ca-certificates \
    cpio \
    curl \
    dosfstools \
    dpkg-dev \
    e2fsprogs \
    git \
    gnupg \
    gzip \
    lz4 \
    mkbootimg \
    mmdebstrap \
    mount \
    python3 \
    rsync \
    systemd-container \
    ubuntu-keyring \
    unzip \
    util-linux \
    xz-utils \
    zip \
    zstd \
    && if [ "$(uname -m)" != "aarch64" ]; then apt-get install -y --no-install-recommends qemu-user-static; fi \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build/

COPY . .

CMD []
ENTRYPOINT ["/bin/sh", "./docker-entry.sh"]
