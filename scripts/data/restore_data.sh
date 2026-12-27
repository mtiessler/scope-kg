#!/usr/bin/env bash
# Restore a SCOPE data package (from export_data.sh) into the volumes of the
# docker-compose.yml stack: loads the Neo4j dump and re-creates the OpenSearch
# index. Run it from the repository / deployment directory, AFTER creating .env.
#
# Usage:
#   scripts/data/restore_data.sh PACKAGE [options]
#
#   PACKAGE   scope-data-<stamp>.tar.age | .tar.gpg | .tar | extracted directory
#
# Options:
#   --identity FILE   age identity (private key) file; omit for passphrase packages
#   --indices "A B"   OpenSearch indices to restore (default: all in the package)
#   --yes             do not ask for confirmation (existing data WILL be replaced)
#   --no-start        do not start the full stack at the end
#   -h, --help
#
# Environment:
#   COMPOSE_CMD       compose invocation (default: "docker compose"), e.g.
#                     COMPOSE_CMD="docker compose -p scope-test --env-file test.env"
#
# Steps: verify outer checksum (if <PACKAGE>.sha256 exists) -> decrypt into a
# private temp dir -> verify SHA256SUMS -> stop api/frontend/neo4j ->
# neo4j-admin database load (--overwrite-destination) -> start OpenSearch ->
# import index(es) -> start the stack -> delete all temporary plaintext copies.
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_CMD="${COMPOSE_CMD:-docker compose}"
NEO4J_IMAGE_FALLBACK="neo4j:5.26.21-community"

PACKAGE=""
IDENTITY=""
INDICES=""
YES=0
START=1

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "[restore] $*"; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }
compose() { # shellcheck disable=SC2086
  $COMPOSE_CMD "$@"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --identity) IDENTITY="$2"; shift 2 ;;
    --indices) INDICES="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    --no-start) START=0; shift ;;
    -h|--help) usage ;;
    -*) die "unknown option: $1" ;;
    *) [ -z "$PACKAGE" ] || die "only one PACKAGE allowed"; PACKAGE="$1"; shift ;;
  esac
done
[ -n "$PACKAGE" ] || die "PACKAGE missing (see --help)"
[ -e "$PACKAGE" ] || die "not found: $PACKAGE"

if command -v sha256sum >/dev/null 2>&1; then SHA256="sha256sum"; else SHA256="shasum -a 256"; fi

command -v docker >/dev/null || die "docker not found"
compose config -q || die "compose configuration invalid (is .env present with NEO4J_PASSWORD and SCOPE_VERSION?)"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/scope-restore.XXXXXX")"
chmod 700 "$WORK"
SEED_VOL=""
HELPER=""
cleanup() {
  [ -n "$HELPER" ] && docker rm -f "$HELPER" >/dev/null 2>&1 || true
  [ -n "$SEED_VOL" ] && docker volume rm -f "$SEED_VOL" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# ---------------------------------------------------------------- unpack + verify
if [ -d "$PACKAGE" ]; then
  PKG_DIR="$(cd "$PACKAGE" && pwd)"
else
  if [ -f "${PACKAGE}.sha256" ]; then
    log "verifying outer checksum"
    ( cd "$(dirname "$PACKAGE")" && $SHA256 -c "$(basename "$PACKAGE").sha256" ) || die "outer checksum mismatch"
  else
    echo "WARNING: ${PACKAGE}.sha256 not found; compare the package hash manually:" >&2
    $SHA256 "$PACKAGE" >&2
  fi
  TAR="${WORK}/package.tar"
  case "$PACKAGE" in
    *.age)
      command -v age >/dev/null || die "age not found"
      if [ -n "$IDENTITY" ]; then age -d -i "$IDENTITY" -o "$TAR" "$PACKAGE"; else age -d -o "$TAR" "$PACKAGE"; fi ;;
    *.gpg) command -v gpg >/dev/null || die "gpg not found"; gpg --batch --yes --decrypt --output "$TAR" "$PACKAGE" ;;
    *.tar) cp "$PACKAGE" "$TAR" ;;
    *) die "unsupported package type: $PACKAGE" ;;
  esac
  mkdir -p "${WORK}/x"
  tar -C "${WORK}/x" -xf "$TAR"
  rm -f "$TAR"
  PKG_DIR="$(find "${WORK}/x" -mindepth 1 -maxdepth 1 -type d | head -1)"
  [ -n "$PKG_DIR" ] || die "package does not contain a directory"
fi

[ -f "${PKG_DIR}/SHA256SUMS" ] || die "SHA256SUMS missing in package"
log "verifying inner checksums"
( cd "$PKG_DIR" && $SHA256 -c SHA256SUMS ) || die "inner checksum mismatch - package corrupted or tampered with"
[ -f "${PKG_DIR}/neo4j/neo4j.dump" ] || die "neo4j/neo4j.dump missing"
cat "${PKG_DIR}/MANIFEST.txt" 2>/dev/null || true

if [ -z "$INDICES" ]; then
  INDICES="$(cd "${PKG_DIR}/opensearch" && ls ./*.index.json 2>/dev/null | sed 's#^\./##; s#\.index\.json$##' | tr '\n' ' ')"
fi
[ -n "$INDICES" ] || die "no OpenSearch indices in package"

if [ "$YES" = 0 ]; then
  echo
  echo "This REPLACES the Neo4j database 'neo4j' and the OpenSearch indices [${INDICES}]"
  echo "of the compose project managed by: ${COMPOSE_CMD}"
  printf "Continue? [y/N] "
  read -r ans
  case "$ans" in y|Y|yes|YES) ;; *) die "aborted" ;; esac
fi

# ---------------------------------------------------------------- Neo4j
log "stopping frontend, api, neo4j"
compose stop frontend api neo4j >/dev/null 2>&1 || true

NEO4J_IMAGE="$(compose config --images 2>/dev/null | grep -m1 '^neo4j' || echo "$NEO4J_IMAGE_FALLBACK")"
# Stage the dump in a private temporary volume (avoids host uid/permission
# issues with bind mounts on Linux), readable by the neo4j user inside.
SEED_VOL="scope-restore-seed-$$"
docker volume create "$SEED_VOL" >/dev/null
HELPER="$(docker create -v "${SEED_VOL}:/seed" "$NEO4J_IMAGE")"
docker cp "${PKG_DIR}/neo4j/neo4j.dump" "${HELPER}:/seed/neo4j.dump"
docker rm -f "$HELPER" >/dev/null; HELPER=""
docker run --rm --user 0 --entrypoint sh -v "${SEED_VOL}:/seed" "$NEO4J_IMAGE" \
  -c 'chown -R 7474:7474 /seed && chmod 0750 /seed && chmod 0640 /seed/neo4j.dump'

log "loading Neo4j dump (neo4j-admin database load --overwrite-destination)"
compose run --rm --no-deps -T -v "${SEED_VOL}:/seed:ro" neo4j \
  neo4j-admin database load neo4j --from-path=/seed --overwrite-destination=true

docker volume rm -f "$SEED_VOL" >/dev/null; SEED_VOL=""

# ---------------------------------------------------------------- OpenSearch
log "starting OpenSearch"
compose up -d --wait opensearch

log "importing indices: ${INDICES}"
# Runs inside the api image (has python, on the internal backend network) as
# the invoking host uid so it can read the private (0700) temp files.
# shellcheck disable=SC2086
compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
  -v "${PKG_DIR}/opensearch:/seed:ro" \
  -v "${SCRIPT_DIR}/os_index_io.py:/tools/os_index_io.py:ro" \
  --entrypoint python api \
  /tools/os_index_io.py import --url http://opensearch:9200 --in /seed --overwrite $INDICES

# ---------------------------------------------------------------- start
if [ "$START" = 1 ]; then
  log "starting the full stack"
  compose up -d --wait
  compose ps
fi

log "DONE. Temporary plaintext copies are deleted on exit."
if [ ! -d "$PACKAGE" ]; then
  echo "Delete or securely archive the received package once the restore is verified: ${PACKAGE}"
fi
