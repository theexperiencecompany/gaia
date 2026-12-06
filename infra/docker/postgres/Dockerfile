# GAIA's Postgres: the official postgres:18.7-bookworm (Debian, glibc) plus the pgvector extension.
# Published by .github/workflows/build.yml as ghcr.io/theexperiencecompany/gaia-postgres.
#
# A data directory created on the old alpine (musl) image holds text indexes in musl's order;
# gaia-entrypoint.sh rebuilds them once, before this image first serves it.
#
#   docker build -t gaia-postgres infra/docker/postgres

FROM postgres:18.7-bookworm@sha256:e742a2668255221388004f3a42b6150a2103f5054ab3a4a93ae9e4f01e551c35

ARG PGVECTOR_VERSION=0.8.7-2.pgdg12+1

RUN apt-get update \
    && apt-get install -y --no-install-recommends "postgresql-${PG_MAJOR}-pgvector=${PGVECTOR_VERSION}" \
    && rm -rf /var/lib/apt/lists/*

COPY gaia-entrypoint.sh /usr/local/bin/

ENTRYPOINT ["gaia-entrypoint.sh"]
# Setting ENTRYPOINT clears the base image's CMD.
CMD ["postgres"]
