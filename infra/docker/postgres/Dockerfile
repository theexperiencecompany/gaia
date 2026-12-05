# GAIA's Postgres: the official postgres:18-alpine plus the pgvector extension.
# Published by .github/workflows/build.yml as ghcr.io/theexperiencecompany/gaia-postgres.
#
# Stays on alpine (musl) on purpose: production's databases were created on it with
# the libc provider, and glibc orders text differently, so the same data directory
# under pgvector/pgvector (Debian) would silently corrupt every text btree index.
# Only an extension is added to the base; do not change the base's OS.
#
#   docker build -t gaia-postgres infra/docker/postgres

FROM postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71

ARG PGVECTOR_VERSION=0.8.7
ARG PGVECTOR_SHA256=cac0b10c360f05b2d521200105ba3697e773d4cd3731f5a915a7e37ebe0bea85

# The LLVM major is read from the base's own pg_config: pgvector builds JIT bitcode
# with the toolchain Postgres was built with. The build dependencies are removed in the same layer, so the image holds the base
# plus the extension's files and nothing else. OPTFLAGS="" drops -march=native: the
# image is built on one machine and runs on others.
RUN llvm_major="$(pg_config --configure | sed -n "s|.*LLVM_CONFIG=/usr/lib/llvm\([0-9]*\)/.*|\1|p")" \
    && test -n "${llvm_major}" \
    && apk add --no-cache --virtual .pgvector-build build-base "clang${llvm_major}" "llvm${llvm_major}" \
    && wget -q -O /tmp/pgvector.tar.gz \
        "https://github.com/pgvector/pgvector/archive/refs/tags/v${PGVECTOR_VERSION}.tar.gz" \
    && echo "${PGVECTOR_SHA256}  /tmp/pgvector.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/pgvector.tar.gz -C /tmp \
    && make -C "/tmp/pgvector-${PGVECTOR_VERSION}" OPTFLAGS="" \
    && make -C "/tmp/pgvector-${PGVECTOR_VERSION}" OPTFLAGS="" install \
    && rm -rf /tmp/pgvector* \
    && apk del --no-network .pgvector-build
