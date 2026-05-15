#!/usr/bin/env bash
# set -x


GIT_BRANCH_NAME=$(git rev-parse --abbrev-ref HEAD | tr A-Z a-z)
# Compose project names must be alphanumeric, hyphens or underscores.
# Sanitize branch names like feature/xyz.
PROJECT_NAME=$(echo "${GIT_BRANCH_NAME}" | tr '/' '-' | tr -cd 'a-z0-9_-')
export CMS_UID=$(id -u)
export CMS_GID=$(id -g)

if [[ -S /var/run/docker.sock && -z "${DOCKER_GID:-}" ]]; then
    export DOCKER_GID
    DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)
fi

docker compose -p cms-${PROJECT_NAME} -f docker/docker-compose.dev.yml run --build --rm --service-ports devcms
