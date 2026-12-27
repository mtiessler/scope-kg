#!/usr/bin/env bash
# Export the SCOPE data (Neo4j graph + OpenSearch index) into a hand-over
# package with SHA-256 checksums. The package is ENCRYPTED by default (age);
# an unencrypted package needs an explicit --encrypt none.
#
# The package contains PERSONAL DATA (~64k researchers). Hand it over through
# an approved TU Wien channel only, and delete local copies afterwards.
#
# Neo4j Community can only be dumped OFFLINE: the container that uses the data
# volume must be stopped. Either stop it yourself, or pass --stop-neo4j and the
# script stops it for the dump and starts it again afterwards (also on error).
#
# Usage:
#   scripts/data/export_data.sh [options]
#
# Options (defaults match the local dev stack, docker-compose.infra.yml):
#   --out DIR                 parent output directory           (default: ./handover)
#   --neo4j-volume NAME       Neo4j /data volume                (default: rectorkg_rectorkg_neo4j_data)
#   --neo4j-image IMAGE       MUST match the Neo4j version that wrote the store
#                                                               (default: neo4j:5.26.21-community)
#   --neo4j-database NAME     database to dump                  (default: neo4j)
#   --stop-neo4j              stop running containers using the volume, restart afterwards
#   --os-url URL              OpenSearch URL                    (default: http://localhost:9200)
#   --os-network NET          run the OpenSearch exporter in a container attached to this
#                             docker network (use with an in-network --os-url); default:
#                             run it with the host's python3
#   --os-indices "A B"        indices to export                 (default: tuwien_index)
#   --encrypt age|gpg|none    encrypt the package               (default: age)
#                             'none' writes an UNENCRYPTED package with personal data
#                             and must be requested explicitly (loud warning)
#   --recipient R             age recipient (age1..., or a recipients file) or gpg key id/e-mail;
#                             repeatable. Required for the default (age) unless --passphrase
#   --passphrase              age only: symmetric passphrase instead of recipients
#   --keep-plaintext          keep the unencrypted directory/tar after encrypting
#   -h, --help
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

OUT_PARENT="./handover"
NEO4J_VOLUME="rectorkg_rectorkg_neo4j_data"
NEO4J_IMAGE="neo4j:5.26.21-community"
NEO4J_DB="neo4j"
STOP_NEO4J=0
OS_URL="http://localhost:9200"
OS_NETWORK=""
OS_INDICES="tuwien_index"
ENCRYPT="age"
RECIPIENTS=()
PASSPHRASE=0
KEEP_PLAIN=0
PY_IMAGE="python:3.12.15-slim-bookworm"

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "[export] $*"; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0; }

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT_PARENT="$2"; shift 2 ;;
    --neo4j-volume) NEO4J_VOLUME="$2"; shift 2 ;;
    --neo4j-image) NEO4J_IMAGE="$2"; shift 2 ;;
    --neo4j-database) NEO4J_DB="$2"; shift 2 ;;
    --stop-neo4j) STOP_NEO4J=1; shift ;;
    --os-url) OS_URL="$2"; shift 2 ;;
    --os-network) OS_NETWORK="$2"; shift 2 ;;
    --os-indices) OS_INDICES="$2"; shift 2 ;;
    --encrypt) ENCRYPT="$2"; shift 2 ;;
    --recipient) RECIPIENTS+=("$2"); shift 2 ;;
    --passphrase) PASSPHRASE=1; shift ;;
    --keep-plaintext) KEEP_PLAIN=1; shift ;;
    -h|--help) usage ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

sha256_tool() {
  if command -v sha256sum >/dev/null 2>&1; then echo "sha256sum"; else echo "shasum -a 256"; fi
}
SHA256="$(sha256_tool)"

# ---------------------------------------------------------------- preflight
command -v docker >/dev/null || die "docker not found"
case "$ENCRYPT" in
  none)
    echo "WARNING: --encrypt none requested. The package will contain PERSONAL DATA in clear text." >&2
    echo "         Do not hand it over except through a channel that encrypts end-to-end." >&2 ;;
  age)
    command -v age >/dev/null || die "age not found (brew install age / apt install age). Install it, use '--encrypt gpg --recipient <key>', or pass '--encrypt none' explicitly to accept an unencrypted package."
    [ "$PASSPHRASE" = 1 ] || [ ${#RECIPIENTS[@]} -gt 0 ] || die "encryption (age) is the default but no recipient was given: pass --recipient <age1... | recipients file> (or --passphrase). Alternatives: '--encrypt gpg --recipient <key>', or '--encrypt none' to explicitly accept an unencrypted package." ;;
  gpg)
    command -v gpg >/dev/null || die "gpg not found"
    [ ${#RECIPIENTS[@]} -gt 0 ] || die "--encrypt gpg needs --recipient" ;;
  *) die "--encrypt must be none, age or gpg" ;;
esac
docker volume inspect "$NEO4J_VOLUME" >/dev/null 2>&1 || die "Neo4j volume '$NEO4J_VOLUME' not found"
if [ -z "$OS_NETWORK" ]; then
  command -v python3 >/dev/null || die "python3 not found (or use --os-network)"
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="scope-data-${STAMP}"
mkdir -p "$OUT_PARENT"
OUT_PARENT="$(cd "$OUT_PARENT" && pwd)"
PKG_DIR="${OUT_PARENT}/${NAME}"
mkdir -p "${PKG_DIR}/neo4j" "${PKG_DIR}/opensearch"
chmod 700 "$OUT_PARENT" "$PKG_DIR"

STOPPED_CONTAINERS=""
HELPER=""
DUMP_VOL=""
cleanup() {
  local rc=$?
  [ -n "$HELPER" ] && docker rm -f "$HELPER" >/dev/null 2>&1 || true
  [ -n "$DUMP_VOL" ] && docker volume rm -f "$DUMP_VOL" >/dev/null 2>&1 || true
  if [ -n "$STOPPED_CONTAINERS" ]; then
    log "restarting: ${STOPPED_CONTAINERS}"
    # shellcheck disable=SC2086
    docker start $STOPPED_CONTAINERS >/dev/null || echo "WARNING: could not restart ${STOPPED_CONTAINERS}" >&2
  fi
  if [ $rc -ne 0 ]; then
    echo "Export FAILED. Partial output (may contain personal data): ${PKG_DIR}" >&2
  fi
}
trap cleanup EXIT

# ---------------------------------------------------------------- OpenSearch
# Exported first, while Neo4j is still running (OpenSearch is independent).
log "exporting OpenSearch indices (${OS_INDICES}) from ${OS_URL}"
# shellcheck disable=SC2086
if [ -z "$OS_NETWORK" ]; then
  python3 "${SCRIPT_DIR}/os_index_io.py" export --url "$OS_URL" --out "${PKG_DIR}/opensearch" $OS_INDICES
else
  docker run --rm --network "$OS_NETWORK" --user "$(id -u):$(id -g)" \
    -v "${SCRIPT_DIR}/os_index_io.py:/tools/os_index_io.py:ro" \
    -v "${PKG_DIR}/opensearch:/out" \
    "$PY_IMAGE" python /tools/os_index_io.py export --url "$OS_URL" --out /out $OS_INDICES
fi
OS_VERSION="$(curl -fsS "$OS_URL" 2>/dev/null | sed -n 's/.*"number" *: *"\([^"]*\)".*/\1/p' | head -1 || true)"

# ---------------------------------------------------------------- Neo4j
RUNNING="$(docker ps -q --filter "volume=${NEO4J_VOLUME}")"
if [ -n "$RUNNING" ]; then
  NAMES="$(docker inspect --format '{{.Name}}' $RUNNING | sed 's#^/##' | tr '\n' ' ')"
  if [ "$STOP_NEO4J" = 1 ]; then
    log "stopping containers using ${NEO4J_VOLUME}: ${NAMES}"
    # shellcheck disable=SC2086
    docker stop $NAMES >/dev/null
    STOPPED_CONTAINERS="$NAMES"
  else
    die "containers are using ${NEO4J_VOLUME}: ${NAMES}. Neo4j Community can only be dumped offline. Stop them or re-run with --stop-neo4j."
  fi
fi

# Dump into a private temporary volume, then `docker cp` it out: docker cp
# writes files as the invoking host user, avoiding uid mismatches between the
# neo4j container user (7474) and the host on Linux.
DUMP_VOL="$(echo "scope-export-dump-${STAMP}" | tr 'A-Z' 'a-z')"
docker volume create "$DUMP_VOL" >/dev/null
# A fresh volume is root-owned; neo4j-admin runs as the neo4j user (7474).
docker run --rm --user 0 --entrypoint chown -v "${DUMP_VOL}:/dumps" "$NEO4J_IMAGE" 7474:7474 /dumps
log "dumping Neo4j database '${NEO4J_DB}' from volume ${NEO4J_VOLUME} with ${NEO4J_IMAGE}"
docker run --rm \
  -v "${NEO4J_VOLUME}:/data" \
  -v "${DUMP_VOL}:/dumps" \
  "$NEO4J_IMAGE" \
  neo4j-admin database dump "$NEO4J_DB" --to-path=/dumps --overwrite-destination=true
NEO4J_VERSION="$(docker run --rm "$NEO4J_IMAGE" neo4j-admin --version 2>/dev/null | tail -1)"

# Restart the live DB as early as possible.
if [ -n "$STOPPED_CONTAINERS" ]; then
  log "restarting: ${STOPPED_CONTAINERS}"
  # shellcheck disable=SC2086
  docker start $STOPPED_CONTAINERS >/dev/null
  STOPPED_CONTAINERS=""
fi

HELPER="$(docker create -v "${DUMP_VOL}:/dumps" "$NEO4J_IMAGE")"
docker cp "${HELPER}:/dumps/${NEO4J_DB}.dump" "${PKG_DIR}/neo4j/neo4j.dump"
docker rm -f "$HELPER" >/dev/null; HELPER=""
docker volume rm -f "$DUMP_VOL" >/dev/null; DUMP_VOL=""

# ---------------------------------------------------------------- manifest + checksums
{
  echo "package:          ${NAME}"
  echo "created_utc:      ${STAMP}"
  echo "source_git_sha:   $(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "neo4j_version:    ${NEO4J_VERSION}"
  echo "neo4j_database:   ${NEO4J_DB} (restored as 'neo4j')"
  echo "opensearch_version: ${OS_VERSION:-unknown}"
  for idx in $OS_INDICES; do
    echo "opensearch_index: ${idx} docs=$(cat "${PKG_DIR}/opensearch/${idx}.count")"
  done
  echo "contains_personal_data: YES (researcher names, affiliations, publications)"
} > "${PKG_DIR}/MANIFEST.txt"

( cd "$PKG_DIR" && find . -type f ! -name SHA256SUMS | sed 's#^\./##' | sort | xargs $SHA256 > SHA256SUMS )
log "inner checksums written: ${PKG_DIR}/SHA256SUMS"

# ---------------------------------------------------------------- package
TAR="${OUT_PARENT}/${NAME}.tar"
tar -C "$OUT_PARENT" -cf "$TAR" "$NAME"
FINAL="$TAR"

case "$ENCRYPT" in
  age)
    FINAL="${TAR}.age"
    if [ "$PASSPHRASE" = 1 ]; then
      age --passphrase -o "$FINAL" "$TAR"
    else
      ARGS=()
      for r in "${RECIPIENTS[@]}"; do
        if [ -f "$r" ]; then ARGS+=(-R "$r"); else ARGS+=(-r "$r"); fi
      done
      age "${ARGS[@]}" -o "$FINAL" "$TAR"
    fi ;;
  gpg)
    FINAL="${TAR}.gpg"
    ARGS=()
    for r in "${RECIPIENTS[@]}"; do ARGS+=(--recipient "$r"); done
    gpg --batch --yes --trust-model always --encrypt "${ARGS[@]}" --output "$FINAL" "$TAR" ;;
esac

( cd "$OUT_PARENT" && $SHA256 "$(basename "$FINAL")" > "$(basename "$FINAL").sha256" )

if [ "$ENCRYPT" != "none" ] && [ "$KEEP_PLAIN" = 0 ]; then
  rm -rf "$PKG_DIR" "$TAR"
  log "removed plaintext copies"
fi

echo
log "DONE"
log "package : ${FINAL}"
log "checksum: ${FINAL}.sha256  ($(cut -d' ' -f1 "${FINAL}.sha256"))"
if [ "$ENCRYPT" = "none" ]; then
  echo "################################################################" >&2
  echo "WARNING: the package is NOT ENCRYPTED and contains personal data." >&2
  echo "         Re-run without --encrypt none, e.g. --recipient <TU-IT-age-public-key>," >&2
  echo "         before handing it over, or use a TU Wien channel that encrypts end-to-end." >&2
  echo "################################################################" >&2
fi
echo "Send the checksum value through a DIFFERENT channel than the package (e.g. e-mail vs. file share)."
