#!/usr/bin/env bash
# Single source of truth for the GHCR repos each deployable image group maps
# to. Sourced by `release.sh resolve-image-tags` (build), `deploy.sh retag`
# (deploy/rollback) and `release.sh promote-latest` (gate) so the ends of the
# pipeline can never disagree about which repos share a tag. The groups mirror the
# nx release groups (their projects' release:apps / release:bots tags) and the
# CLI's SELFHOST_BOTS, held equal by scripts/ci/tests/test_release_image_repos.py;
# the prod compose's image: lines (gaia-infra) must name the same repos.
# shellcheck disable=SC2034  # consumed by sourcing scripts
GHCR_NAMESPACE="ghcr.io/theexperiencecompany"
# nx release group "apps" — one commit produces the same tag for both.
APPS_IMAGE_REPOS=(gaia gaia-voice-agent)
# nx release group "bots" — fixed relationship, all five share the tag.
BOTS_IMAGE_REPOS=(gaia-bot-discord gaia-bot-slack gaia-bot-telegram gaia-bot-whatsapp gaia-bot-imessage)
# The bots `gaia bots add` runs on a self-host install, pinned per CLI release
# by `release.sh pin-selfhost-release`. Keep in sync with packages/cli SELFHOST_BOTS.
SELFHOST_BOT_IMAGE_REPOS=(gaia-bot-telegram gaia-bot-discord gaia-bot-slack)
# gaia-fortress shares the apps tag but is built by fortress-image.yml, not nx
# release, so it is not in APPS_IMAGE_REPOS (release.sh resolves that list from
# nx's local images). The deploy side retags it with the apps group.
FORTRESS_IMAGE_REPO="gaia-fortress"
GRAFANA_IMAGE_REPO="gaia-grafana"
# Self-host package image (never Swarm-deployed); :latest promoted by
# `release.sh promote-latest` after the quality gate instead of the deploy retag.
WEB_IMAGE_REPO="gaia-web"
# postgres:18-bookworm + pgvector, from infra/docker/postgres. The self-host stack and
# production run it; :latest is promoted after the gate like gaia-web, and a CLI
# release pins it as v<version> with the rest of the self-host set.
POSTGRES_IMAGE_REPO="gaia-postgres"
