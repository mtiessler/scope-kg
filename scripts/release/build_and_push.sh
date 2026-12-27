#!/usr/bin/env bash
# Build multi-arch (linux/amd64 + linux/arm64) SCOPE images and push them to
# the PRIVATE GitHub Container Registry:
#   ghcr.io/mtiessler/scope-api:<VERSION>       and :sha-<shortsha>
#   ghcr.io/mtiessler/scope-frontend:<VERSION>  and :sha-<shortsha>
#
# The images contain code only (no data, no .env); see .dockerignore and
# frontend/.dockerignore.
#
# Usage:
#   scripts/release/build_and_push.sh VERSION [--no-push] [--allow-dirty]
#
#   VERSION        semantic version tag, e.g. 1.0.0 (also set SCOPE_VERSION=1.0.0 in .env)
#   --no-push      build all platforms but only keep them in the build cache
#   --allow-dirty  allow uncommitted changes (the :sha tag will NOT match the content)
#
# Prerequisites (one-time):
#   1. GitHub PAT (classic) with write:packages (+ read:packages):
#        echo "$GHCR_TOKEN" | docker login ghcr.io -u mtiessler --password-stdin
#   2. A buildx builder that can build for both platforms:
#        docker buildx create --name scope-builder --driver docker-container --use
#        docker buildx inspect --bootstrap
#   3. After the FIRST push: on github.com -> Packages -> scope-api / scope-frontend
#      -> Package settings, verify visibility is PRIVATE and grant TU Wien
#      accounts read access (or give them a read:packages token).
#
# Env overrides: REGISTRY (default ghcr.io/mtiessler), BUILDER (default: current).
set -euo pipefail

REGISTRY="${REGISTRY:-ghcr.io/mtiessler}"
PLATFORMS="linux/amd64,linux/arm64"
PUSH=1
ALLOW_DIRTY=0
VERSION=""

die() { echo "ERROR: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --no-push) PUSH=0; shift ;;
    --allow-dirty) ALLOW_DIRTY=1; shift ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option: $1" ;;
    *) [ -z "$VERSION" ] || die "only one VERSION allowed"; VERSION="$1"; shift ;;
  esac
done
[ -n "$VERSION" ] || die "VERSION missing, e.g. $0 1.0.0"
echo "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.]+)?$' || die "VERSION must look like 1.2.3 or 1.2.3-rc.1"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

command -v docker >/dev/null || die "docker not found"
docker buildx version >/dev/null 2>&1 || die "docker buildx not available"

GIT_SHA="$(git rev-parse --short=12 HEAD)"
if [ -n "$(git status --porcelain -- api reasoning frontend .dockerignore)" ]; then
  [ "$ALLOW_DIRTY" = 1 ] || die "uncommitted changes in api/ reasoning/ frontend/ - commit first (or --allow-dirty)"
  GIT_SHA="${GIT_SHA}-dirty"
fi

# Guard: refuse to build if anything that looks like data or secrets would be
# part of a build context (belt and braces on top of the .dockerignore files).
for f in api/.env frontend/.env reasoning/.env; do
  [ ! -e "$f" ] || die "$f exists inside a build context - remove it"
done

if [ "$PUSH" = 1 ]; then
  grep -q '"ghcr.io"' "${DOCKER_CONFIG:-$HOME/.docker}/config.json" 2>/dev/null \
    || echo "WARNING: no ghcr.io login found in docker config - run 'docker login ghcr.io' first" >&2
  OUTPUT=(--push)
else
  OUTPUT=()
fi

BUILDER_ARGS=()
[ -n "${BUILDER:-}" ] && BUILDER_ARGS=(--builder "$BUILDER")

CREATED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
COMMON=(
  "${BUILDER_ARGS[@]+"${BUILDER_ARGS[@]}"}"
  --platform "$PLATFORMS"
  --build-arg "VERSION=${VERSION}"
  --build-arg "GIT_SHA=${GIT_SHA}"
  --label "org.opencontainers.image.created=${CREATED}"
  --provenance=mode=min
  --sbom=true
  "${OUTPUT[@]+"${OUTPUT[@]}"}"
)

echo "==> scope-api ${VERSION} (sha-${GIT_SHA}) for ${PLATFORMS}"
docker buildx build "${COMMON[@]}" \
  -f api/Dockerfile \
  -t "${REGISTRY}/scope-api:${VERSION}" \
  -t "${REGISTRY}/scope-api:sha-${GIT_SHA}" \
  .

echo "==> scope-frontend ${VERSION} (sha-${GIT_SHA}) for ${PLATFORMS}"
docker buildx build "${COMMON[@]}" \
  -f frontend/Dockerfile \
  -t "${REGISTRY}/scope-frontend:${VERSION}" \
  -t "${REGISTRY}/scope-frontend:sha-${GIT_SHA}" \
  frontend

echo
if [ "$PUSH" = 1 ]; then
  echo "Pushed:"
  for img in scope-api scope-frontend; do
    echo "  ${REGISTRY}/${img}:${VERSION}"
    echo "  ${REGISTRY}/${img}:sha-${GIT_SHA}"
  done
  echo "Verify: docker buildx imagetools inspect ${REGISTRY}/scope-api:${VERSION}"
  echo "Then set SCOPE_VERSION=${VERSION} in the deployment .env"
else
  echo "Built (not pushed). Re-run without --no-push to publish."
fi
