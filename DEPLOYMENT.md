# SCOPE: deployment guide

SCOPE is a knowledge-graph expert-finding system from a TU Wien master's thesis.
It runs as four containers:

| Service      | Image                                        | Role                                   | Exposed            |
|--------------|----------------------------------------------|----------------------------------------|--------------------|
| `frontend`   | `ghcr.io/mtiessler/scope-frontend:<version>` | nginx: static web UI + `/api` proxy    | `127.0.0.1:8080`   |
| `api`        | `ghcr.io/mtiessler/scope-api:<version>`      | FastAPI query/reasoning service        | internal only      |
| `neo4j`      | `neo4j:5.26.21-community`                    | knowledge graph                        | internal only      |
| `opensearch` | `opensearchproject/opensearch:2.11.0`        | entity search index (BM25 + kNN)       | internal only      |

The software arrives through a private container registry. The **data arrives
separately**, as an encrypted package sent through a TU Wien channel. The two
never travel together.

---

## 1. Prerequisites

- Linux host (amd64 or arm64), at least 4 vCPU, **8 GB RAM**, and 20 GB free disk.
- Docker Engine 24+ with the Compose v2 plugin (`docker compose version`).
- `age` (recommended) or `gpg` to decrypt the data package, plus `sha256sum`.
- OpenSearch needs this kernel setting on the **host**:
  ```bash
  sudo sysctl -w vm.max_map_count=262144
  echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-opensearch.conf
  ```
- A TLS-terminating reverse proxy, such as the existing university nginx/Apache/Traefik,
  that forwards to `http://127.0.0.1:8080`. The stack itself serves plain HTTP on
  loopback only.
- These files from the repository: `docker-compose.yml`, `deploy.env.example`,
  `docker-compose.admin.yml` (optional), and the `scripts/data/` folder.

## 2. Registry access (private GHCR)

The images are private under `ghcr.io/mtiessler`. To get access:

1. The maintainer grants your GitHub account read access to the
   packages `scope-api` and `scope-frontend`, or hands you a dedicated
   fine-grained/classic token with **only** `read:packages`.
2. Log in on the server:
   ```bash
   echo "<token>" | docker login ghcr.io -u <github-user> --password-stdin
   ```
3. Check that it works: `docker pull ghcr.io/mtiessler/scope-api:<version>`

If the registry cannot be used, the maintainer can provide `docker save` tarballs
instead. Load them with `docker load -i scope-images-<version>.tar`, then set
`SCOPE_REGISTRY` and `SCOPE_VERSION` to match the loaded tags.

The images contain **no personal data and no secrets** (see §8).

## 3. Configure

```bash
cp deploy.env.example .env
chmod 600 .env
# edit .env:
#   NEO4J_PASSWORD=$(openssl rand -base64 24)   # REQUIRED, min. 8 chars
#   SCOPE_VERSION=<version you were given>       # REQUIRED
docker compose config -q   # fails loudly if a required value is missing
```

There are no default passwords. Compose refuses to start while
`NEO4J_PASSWORD` or `SCOPE_VERSION` is empty.

## 4. Receive and verify the data package

You receive two things, ideally through **two different channels**:

- the package, `scope-data-<UTC-timestamp>.tar.age` (or `.tar.gpg`), via a TU Wien
  channel only (for example the TU Wien file-transfer service or a TU-hosted share);
- its SHA-256 checksum, `scope-data-<stamp>.tar.age.sha256` or the bare hash value,
  for example by e-mail.

```bash
sha256sum -c scope-data-<stamp>.tar.age.sha256      # must print: OK
```

**Encryption.** With `age`, generate a key pair on the server **before** the
hand-over and send only the public key (`age1...`) to the maintainer:

```bash
age-keygen -o ~/.config/scope/age.key && chmod 600 ~/.config/scope/age.key
grep 'public key' ~/.config/scope/age.key
```

With `gpg`, send your public key fingerprint instead. The private key never leaves
the server.

The package contains `MANIFEST.txt` (versions, document counts), an inner
`SHA256SUMS` file, `neo4j/neo4j.dump`, and `opensearch/<index>.{index.json,ndjson.gz,count}`.

## 5. Restore the data (once, and after every new data package)

```bash
scripts/data/restore_data.sh scope-data-<stamp>.tar.age --identity ~/.config/scope/age.key
# gpg package: scripts/data/restore_data.sh scope-data-<stamp>.tar.gpg
```

The script:

1. verifies the outer checksum (if a `.sha256` file sits next to the package);
2. decrypts and extracts into a private `0700` temporary directory;
3. verifies every file against `SHA256SUMS`;
4. stops `frontend`, `api` and `neo4j`, then runs `neo4j-admin database load --overwrite-destination`;
5. starts OpenSearch and re-creates the index or indices, checking document counts;
6. starts the whole stack;
7. deletes all temporary plaintext copies, even if it fails.

It asks for confirmation before replacing data (`--yes` skips the prompt).

## 6. Run

```bash
docker compose up -d --wait
docker compose ps                        # all services should be "healthy"
curl -s http://127.0.0.1:8080/api/health
# {"status":"ok","neo4j":true,"opensearch":true}
```

Open the UI through your reverse proxy. Updating to a new image version:

```bash
# set SCOPE_VERSION=<new> in .env
docker compose pull && docker compose up -d --wait
```

Stopping: `docker compose down`. **Never** use `down -v` unless you intend to
delete all data.

## 7. Security model

| Control | How |
|---|---|
| Single entry point | Only `frontend` publishes a port, bound to `127.0.0.1` (`FRONTEND_BIND`). |
| Network isolation | `neo4j`, `opensearch` and `api` sit on the `backend` network; `api` and `frontend` share `apinet`. Both networks are `internal: true`: no published ports and **no internet egress**. nginx cannot reach the databases. Only `frontend` sits on the `edge` network, which publishes the port. |
| No default credentials | `NEO4J_PASSWORD` is required, injected at runtime, and never in an image. |
| Least privilege | `api` runs as uid 10001 and `frontend` as uid 101 (nginx-unprivileged). Both have read-only root filesystems, `cap_drop: ALL` and `no-new-privileges`. |
| Offline runtime | The query-embedding model (public `all-MiniLM-L6-v2`) is baked into the API image, and `HF_HUB_OFFLINE=1` is set. Neo4j loads no plugins at runtime. |
| HTTP hardening | CSP (`default-src 'self'`), `X-Frame-Options: DENY`, `nosniff`, a strict referrer policy and a Permissions-Policy. `server_tokens off`, dotfiles and source maps are blocked, and API responses are sent with `no-store`. Add HSTS on the TLS proxy. |
| Pinned versions | All images are pinned to exact versions. Python dependencies are pinned plus locked (`api/requirements.lock`). |

**Tradeoff: OpenSearch has no authentication.** In OpenSearch 2.11 the security
plugin can only be enabled with demo TLS certificates and the demo `admin/admin`
user. Setting your own admin password requires hashing it into
`internal_users.yml` and running `securityadmin.sh` with your own certificates.
That env-var support only arrived in 2.12. The API client also speaks plain HTTP
without credentials. So the plugin is disabled, and the risk is compensated by
**network isolation**: the node is reachable only from the internal `backend`
network, which only `api` (and the restore tool) can join, and it never has a
host port. Never publish port 9200 on anything other than loopback. Upgrading to
OpenSearch ≥ 2.12 with security enabled plus API client credentials is the
recommended follow-up.

### Admin access to the databases (optional)

```bash
docker compose -f docker-compose.yml -f docker-compose.admin.yml up -d
# binds Neo4j 7474/7687 and OpenSearch 9200 to 127.0.0.1 on the server only
ssh -L 7474:127.0.0.1:7474 -L 7687:127.0.0.1:7687 <server>   # from your workstation
# when done:
docker compose -f docker-compose.yml up -d
```

## 8. Data protection (GDPR)

**What is personal data.** The Neo4j graph and the OpenSearch index hold data on
roughly **64,000 researchers**: names, organisational affiliations and functions,
publication/project/patent authorship, co-authorship and derived topic expertise.
This is personal data under the GDPR. It must be processed only for the purpose
agreed with TU Wien.

**Where it lives.**

- **Only** in the data package and, after restore, in the Docker volumes
  `scope_neo4j_data` and `scope_opensearch_data`.
- The container images contain **none** of it. Their build contexts are allowlists
  (`api/`, `reasoning/`, or `frontend/` sources only); `data/`, `artefacts/`,
  `api_cache.json`, `.env*` and `.venv` are excluded. The API image holds code plus a
  public embedding model; the frontend image holds static JS/CSS/fonts. This was
  verified with `docker history` and a file listing of both images.
- Logs (`docker compose logs`, rotated at 3×10 MB) can contain query text, but no
  bulk data.

**Who may have access.** Only the TU Wien staff named as responsible for running
SCOPE: server root/docker group members, and holders of the decryption key and
`.env`. Keep the docker group restricted, because docker access equals root access
to the volumes.

**Handover rules.**

1. Transfer the package only through an approved TU Wien channel. No private cloud
   drives, no e-mail attachments, no USB sticks sent by post.
2. The package is encrypted to the recipient's public key. Send the checksum through
   a different channel than the package.
3. After a successful restore and smoke test, **delete** the received package and
   any copies:
   ```bash
   shred -u scope-data-<stamp>.tar.age 2>/dev/null || rm -f scope-data-<stamp>.tar.age
   ```
   `shred` is not reliable on SSDs or copy-on-write filesystems; rely on full-disk
   encryption of the server. The sender likewise deletes the local export
   (`handover/`) once receipt is confirmed.
4. When SCOPE is decommissioned, run `docker compose down -v` (deletes the volumes)
   and delete the backups.

## 9. Changing passwords

`NEO4J_AUTH` is applied only on the **first start** of an empty volume. Changing
`.env` later does **not** change the database password. To rotate it:

```bash
docker compose -f docker-compose.yml -f docker-compose.admin.yml up -d neo4j
docker compose exec neo4j cypher-shell -u neo4j -d system \
  "ALTER CURRENT USER SET PASSWORD FROM '<old>' TO '<new>'"
# put <new> into .env (NEO4J_PASSWORD), then:
docker compose -f docker-compose.yml up -d     # recreates api with the new password
```

OpenSearch has no password (see §7). The registry token is rotated on GitHub; after
that, run `docker login ghcr.io` again.

## 10. Backups

The databases are the only state. Two options:

- **Logical (recommended, portable).** Run the export script against this stack. It
  produces the same encrypted package format that the restore script consumes. Neo4j
  Community must be **stopped** while it is dumped; `--stop-neo4j` does that and
  restarts it automatically.
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.admin.yml up -d   # OpenSearch on 127.0.0.1:9200
  scripts/data/export_data.sh --neo4j-volume scope_neo4j_data --stop-neo4j \
    --os-url http://localhost:9200 --encrypt age --recipient <backup-public-key> --out /srv/backup/scope
  docker compose -f docker-compose.yml up -d
  ```
  (Alternatively, skip the admin override and use
  `--os-network scope_backend --os-url http://opensearch:9200`.)
- **Volume-level.** `docker compose stop`, then archive the two volumes with your
  normal backup tooling, then `docker compose start`.

Backups contain personal data: encrypt them, restrict access, and apply the
retention period agreed with TU Wien.

## 11. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `required variable NEO4J_PASSWORD is missing a value` | `.env` missing or empty value; see §3. |
| `opensearch` restarts; log shows `max virtual memory areas vm.max_map_count [65530] is too low` | Set `vm.max_map_count=262144` on the host (§1). |
| `opensearch` exits with `memory locking requested ... but memory is not locked` | Allow memlock (systemd `LimitMEMLOCK=infinity` for docker) or set `bootstrap.memory_lock: "false"` in compose. |
| `api` unhealthy; `/api/health` shows `"neo4j": false` | Wrong password: the volume was initialised with a different `NEO4J_PASSWORD`. Use §9, or restore into fresh volumes. |
| `/api/...` returns 502 from nginx | The API is still starting (model load ~10 s) or crashed: `docker compose logs api`. |
| Queries return no answers | No data restored (`curl .../api/units` is empty). Run §5. |
| `neo4j-admin database load` fails with a store-format/version error | The dump was produced by a different Neo4j version. Use the version in `MANIFEST.txt` (pinned: 5.26.21). |
| `restore_data.sh`: `inner checksum mismatch` | The package is corrupted or was tampered with. Do not use it; request a new one. |
| `pull access denied` / `unauthorized` | Not logged in to ghcr.io, or no package read permission (§2). |
| UI loads but fonts/styles are blocked | A custom build added external resources; extend the CSP in `frontend/nginx.conf`. |
| Port 8080 already used | Set `FRONTEND_PORT` in `.env`. |

---

### Appendix: maintainer workflow (data owner side)

```bash
# 1. Build & push images (multi-arch, private GHCR)
echo "$GHCR_TOKEN" | docker login ghcr.io -u mtiessler --password-stdin
docker buildx create --name scope-builder --driver docker-container --use   # once
scripts/release/build_and_push.sh 1.0.0

# 2. Export data from the dev stack (Neo4j is stopped briefly, then restarted)
scripts/data/export_data.sh --stop-neo4j --encrypt age --recipient age1<TU-IT-public-key>
#    -> handover/scope-data-<stamp>.tar.age (+ .sha256); plaintext copies removed
#    Encryption is the default (age). Without --recipient/--passphrase the script aborts;
#    use --encrypt gpg --recipient <key> as the alternative. An unencrypted package is
#    only produced with an explicit --encrypt none (loud warning, personal data in clear text).

# 3. Send the .tar.age via the TU Wien channel, the hash via a second channel.
# 4. After TU IT confirms the restore: rm -rf handover/
```

Local development is unchanged: `docker compose -f docker-compose.infra.yml up -d`
(project `rectorkg`, ports on the host) and `uvicorn api.main:app` / `npm run dev`.
`docker-compose.yml` uses its own project name (`scope`) and its own volumes.
