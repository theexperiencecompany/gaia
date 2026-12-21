#!/usr/bin/env bash
# service-images.sh — the ONE place the docker image pins CI's scripts run live:
# the test services and the semgrep and trivy engines.
#
# Digest-pinned (the tag is a readability label; the digest is what is pulled)
# so every run boots identical bits and a flake can never be image drift.
#
# Nothing else may hold a service image reference. Postgres is not here: it is
# GAIA's own image, built from infra/docker/postgres (its base is digest-pinned in
# that Dockerfile) by test-services.sh.
#
# Sourced by scripts/ci/test-services.sh and scripts/ci/audit.sh, and read textually by
# gaia-infra:self-hosted-runner/create-runner-user.sh (which greps
# ^[A-Z_]*_IMAGE= to pre-seed the runner user's docker daemon), so keep the
# assignments one per line, double-quoted, with no interpolation.
# shellcheck disable=SC2034  # consumed by sourcing scripts
REDIS_IMAGE="redis:7.4.9-alpine3.21@sha256:6ab0b6e7381779332f97b8ca76193e45b0756f38d4c0dcda72dbb3c32061ab99"
RABBITMQ_IMAGE="rabbitmq:3.13.7-alpine@sha256:d7af1c87c5f1eda13fcfca06db452bf3aeab6619fc3358b68535c0c02c4e52bc"
# Served from our GHCR mirror: Docker Hub failed the pull twice and red-ejected merge-queue
# batches (2026-11-30, 2026-12-15). `release.sh mirror-semgrep` copies SEMGREP_MIRROR_SOURCE
# there; the index differs from upstream's (it carries a repo-source annotation GHCR needs)
# but holds the same platform images. Bump both pins together and let the mirror workflow
# report the new SEMGREP_IMAGE digest.
SEMGREP_IMAGE="ghcr.io/theexperiencecompany/semgrep:1.145.0@sha256:42582a5627de333e94b8276026575925597faba24f38550bf0f3b4437c6c0ef0"
SEMGREP_MIRROR_SOURCE="semgrep/semgrep:1.145.0@sha256:b68f9b68483955b85042dac7b4533757779625a02dcf91e470da4c2df1b430be"
# Aqua's own GHCR copy (the Docker Hub image's digest), so the scan never waits on Docker Hub.
TRIVY_IMAGE="ghcr.io/aquasecurity/trivy:0.70.0@sha256:be1190afcb28352bfddc4ddeb71470835d16462af68d310f9f4bca710961a41e"
