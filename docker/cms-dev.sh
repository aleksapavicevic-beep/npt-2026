#!/usr/bin/env bash
# set -x


GIT_BRANCH_NAME=$(git rev-parse --abbrev-ref HEAD | tr A-Z a-z)
# Compose project names must be alphanumeric, hyphens or underscores.
# Sanitize branch names like feature/xyz.
PROJECT_NAME=$(echo "${GIT_BRANCH_NAME}" | tr '/' '-' | tr -cd 'a-z0-9_-')
export CMS_UID=$(id -u)
export CMS_GID=$(id -g)


docker compose -p cms-$GIT_BRANCH_NAME -f docker/docker-compose.dev.yml run --build --rm --service-ports devcms
