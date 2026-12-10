# Fork runtime notes (configuration that is intentionally NOT in version control)

Fork-local operational record for the `eedyg/QuantDinger` deployment.
Companion artifacts that *are* versioned: `docker-compose.local.yml`, `scripts/qd.sh`.

Nothing in this file is a secret. Secrets live only in `.env`, which is ignored at
`.gitignore:22` and is **never** committed, printed, or copied into a versioned file.

---

## 1. Branch governance

| Branch | Role | Allowed operations |
|---|---|---|
| `main` | Mirror of upstream `OpenByteInc/QuantDinger:main` | `git fetch <upstream-url> main` + `git merge --ff-only FETCH_HEAD`, then `git push origin main` (fast-forward only) |
| `feat/*` (now: `feat/eestock-datasource`) | All fork work | normal commits, pushes to `origin` |

Hard rules on `main`:

- No commits of our own. Not feature code, not config, not docs.
- No merge commit, no rebase, no `git reset --hard`, no `git clean -fd`, no `git push --force`.
- If the upstream sync cannot be a fast-forward, **stop and escalate**; do not invent a merge.

`upstream` is never pushed to. `origin` is the fork.

### Push identity (host alias) — environment fact

The default SSH identity on this host (`~/.ssh/id_ed25519`, offered for plain `git@github.com`)
authenticates as GitHub account **EEDY**, which has **no write access** to `eedyg/QuantDinger`.
Reads succeed because the repository is public, so `ls-remote`/`fetch` over `git@github.com:...`
work while every `git push` fails with:

```
ERROR: Permission to eedyg/QuantDinger.git denied to EEDY.
```

Pushes must use the SSH host alias `github.com-eedyg` (`IdentityFile ~/.ssh/id_ed25519_eedyg`,
`IdentitiesOnly yes`, defined in `~/.ssh/config`), which authenticates as **eedyg** — the account
that owns the fork. Therefore:

```
remote.origin.url = ssh://git@github.com-eedyg/eedyg/QuantDinger.git
remote.upstream.url = git@github.com:OpenByteInc/QuantDinger.git   # unchanged, never pushed
```

Do not add a key, do not edit `~/.ssh/config`, do not relax `IdentitiesOnly`, and do not work
around this with a force push. If a push is not a fast-forward, stop and escalate.

## 2. `.env` — why it is not versioned, and what it deviates

`.env` is matched by `.gitignore:22` (`.env`). It also holds broker/exchange and admin
credentials, and it is owned by `10001:10001` with mode `0600` (set by the upstream backend
image, not by us). Because Compose interpolates from `.env`, the values below are the single
biggest source of "the deployment does not behave like upstream `main`" — hence this record.

Verified state at time of writing: `-rw------- 1 10001 10001 .env`.

Deviations from upstream defaults (provenance: `coder-report.md` §3, `trackb-report.md` §12,
deviation IDs D2/D3/D4/D8; all re-applied by hand after any `.env` regeneration):

| Key | Fork value | Upstream default | Why |
|---|---|---|---|
| `IMAGE_TAG` | `v6.1.3` | `latest` | Pin backend/frontend/mobile in lockstep. Both `6.1.3` and `v6.1.3` exist on GHCR; `v6.1.3` is the newest tag available for all three images. |
| `BUILD_REGION` | `cn` | `global` | D3/D4. Activates the upstream CN mirrors: apt→Aliyun (`Dockerfile:21-28`) and pip→Aliyun (`Dockerfile:53-62`). Without it, builds fetch PyPI directly and stall on this network. Kept in `.env` so a build reproduces from one file. |
| `BACKEND_IMAGE` | `quantdinger-backend` | `ghcr.io/openbyteinc/quantdinger-backend` | D2. Switches all five backend roles (`backend`, `env-sync`, `migration`, `celery-backtest-worker`, `celery-beat`) to the locally built image. |
| `BACKEND_TAG` | `local` | `${IMAGE_TAG:-latest}` | D2, paired with the line above. Rollback = delete these two lines. |
| `FRONTEND_URL` | `http://192.168.50.100:8888,http://localhost:8888` | loopback-only | D8/B3. Measured LAN address of this host; the contract's `192.168.1.155` is not this machine. |
| `SHOW_CN_STOCK` | `true` | `false` | CN market data is the use case for this deployment. Debt ledger R100: `.env` alone never reached the container — the passthrough now lives in `docker-compose.local.yml` (see §5). |
| `EESTOCK_BASE_URL` | `http://192.168.50.100:8081` | unset (`.env.example` only) | R109. Measured LAN endpoint of the eestock API container (contract §11.1: host facts are measured, never inherited from memory). Consumed by `app/data_sources/eestock.py` and `scripts/sync_cnetf_symbols.py`. |
| `KAFKA_EVENT_PUBLISH_ENABLED` | `false` | `true` | Kafka tier is not started (tier A). Publishing must not be armed against a transport that is not running. |
| `STRATEGY_DISTRIBUTED_BAR_ENABLED` | `false` | `true` | Same tier-A boundary: distributed bar dispatch needs the Kafka worker tier. |
| `BACKEND_MEMORY_LIMIT` | `1g` | unset | Memory gates for coexistence with `eestock-rs` on this host. |
| `CELERY_BACKTEST_WORKER_MEMORY_LIMIT` | `1536m` | unset | Same. |
| `CELERY_BEAT_MEMORY_LIMIT` | `512m` | unset | Same. |
| `MIGRATION_MEMORY_LIMIT` | `512m` | unset | Same. |
| `PG_MAX_CONNECTIONS` | `60` | unset | D-shrink. Host is shared; PostgreSQL 18 must not absorb host memory. |
| `PG_SHARED_BUFFERS` | `256MB` | unset | Paired with the connection cap. |
| `REDIS_JOBS_MAXMEMORY` | `512mb` | unset | Deliberately **not** lowered to 256mb — `redis-jobs` durability red line, see contract §3. |
| `FRONTEND_HOST` / `FRONTEND_PORT` | `0.0.0.0` / `8888` | `127.0.0.1` / unset | LAN reachability for the frontend only. |
| `IMAGE_PREFIX` | `docker.m.daocloud.io/library/` | unset | Registry mirror; effective for postgres/redis only (their `*_IMAGE` keys are empty). |

Explicitly **not** changed, so they stay upstream: `DB_PORT` / `REDIS_BIND` bind addresses
(PostgreSQL stays `127.0.0.1:5432`, Redis `127.0.0.1:6379`), `MOBILE_HOST:PORT`
(`127.0.0.1:8889`), backend port `127.0.0.1:5000`, `CELERY_TASKS_ENABLED=true`,
`PYTHON_BASE_IMAGE` digest pin, `FRONTEND_IMAGE`, and all network/volume definitions.

Known open deviation, not closed: **D1** — the local base image was built from a mutable tag
instead of the digest pin in `docker-compose.yml:33`. Reproduction command and closure plan
are in `trackb-report.md` §D1.

## 3. Operations surface — how compose is run here

All Compose commands go through **`scripts/qd.sh`**. It pins the file set
`-f docker-compose.ghcr.yml -f docker-compose.production.yml -f docker-compose.local.yml`
and runs `sudo docker compose ...`.

Why root: the upstream backend image chowns the bind-mounted `.env` to `10001:10001` mode
`0600`, so the host user cannot read the file that Compose needs for interpolation. Ruling B1(a)
is to run Compose as root and leave `.env` ownership alone.

- Whitelisted subcommands: `config ps up logs restart stop start stats health` (plus `health`,
  a loopback readiness probe that touches no compose file).
- Hard-rejected arguments (exit 9): `-v`, `-v=...`, `--volumes`, flag bundles ending in `-v`,
  `prune`, `rm`, and `down`. Use `stop` / `start` instead of `down`.
- Never `chown` / `chmod` `.env`. `10001:10001 0600` is the required state.
- Never `sed -i .env`: `sed -i` writes a new file and renames it, which makes the ownership
  become `root`. Edit `.env` only root-side with an inode-preserving rewrite, or via the admin panel.
- Never `docker compose ... -v/--volumes/prune`: bind-mounted data would be destroyed.
- Recursive `chown` on a bind mount has already caused a 9h57m FATAL outage on this host
  (recorded in `AGENTS.md`, 2026-09-22). It is not offered by this wrapper.

## 4. Reproducing this deployment from a clean checkout

```
git clone git@github.com:eedyg/QuantDinger.git && cd quantdinger
git checkout feat/eestock-datasource          # this branch, not main
cp .env.example .env                          # then apply every row of §2 by hand
# images: build the backend locally (CN mirrors come from .env BUILD_REGION=cn)
./scripts/qd.sh config                        # interpolation sanity check
./scripts/qd.sh up -d                         # tier A only
./scripts/qd.sh health
```

`.env` is never in the repo, so §2 is the authoritative checklist for a rebuild.

## 5. Wave W2-impl — runtime passthrough, image rebuild, catalogue seed

Contract: `eestock-rs/design/20-external-benchmark/wave-eestock-datasource/06-contract.md`
row 5 (catalogue seed script) and row 6 (compose passthrough + runtime gate).
Debt ledgers: R100 (`SHOW_CN_STOCK` never reached the backend container), R107 (suffixed ETF
writings fell silently into the CNStock lane), R109 (`EESTOCK_BASE_URL` lived only in
`.env.example`), R108 (`lstrip("SHZ")` character-set strip).

### 5.1 Compose passthrough (`docker-compose.local.yml`)

| Service | Added | Closes |
|---|---|---|
| `backend` | `SHOW_CN_STOCK=${SHOW_CN_STOCK:-true}` | R100 — measured container answer was `is_market_visible('CNStock') = False`, `hidden=['CNStock']` |
| `backend` | `EESTOCK_BASE_URL=${EESTOCK_BASE_URL:-http://192.168.50.100:8081}` | R109 |
| `celery-backtest-worker`, `celery-beat` | `TZ=${TZ:-Asia/Shanghai}` | R98 / evidence V2 — same image, workers ran `Etc/UTC`, so one naive date string parsed 28800 s apart |

`docker compose config` before/after differs by exactly these three keys: no port mapping,
volume, network, image, capability, or secret touched. The gate
`scripts/qd-check-runtime.sh` asserts the *container* answer, because "it is written in
`.env`" is an illegal judgement (06 row 6).

### 5.2 Image rebuild (required, not optional)

The production image carries baked code: `'CNETF' in MARKET_MODULES` was `False` inside
`quantdinger-backend`, so the registry gate could not go green from source alone. Rebuild
with the deploy-contract §128 recipe and the §7A CPU discipline (`--cpuset-cpus=12-15
--cpu-shares=256 -m 4g`), then restart the three roles through `scripts/qd.sh`:

```
DOCKER_BUILDKIT=0 sudo docker build --cpuset-cpus=12-15 --cpu-shares=256 -m 4g \
  --build-arg BUILD_REGION=cn --build-arg BASE_IMAGE=python:3.12-slim-trixie \
  -t quantdinger-backend:local ./backend_api_python
./scripts/qd.sh restart backend celery-backtest-worker celery-beat
./scripts/qd-check-runtime.sh          # expected: SUMMARY total=6 pass=6 fail=0
```

Never `docker cp` code into the production `/app` (contract: "禁在生产容器 /app 写代码").

### 5.3 Catalogue seed (`backend_api_python/scripts/sync_cnetf_symbols.py`)

Catalogue writes go through this script only (06 row 5 forbids a route handler writing the
catalogue). It reads the eestock catalogue (`GET /api/symbols`, `type` → `asset_class`) and
upserts `qd_market_symbols`. It never writes OHLC/K-line tables. Connection parameters come
from `DATABASE_URL` / `--database-url`; the printed label redacts credentials.

```
sudo docker exec --env DATABASE_URL="postgresql://quantdinger:<pw>@postgres:5432/quantdinger" \
  --env EESTOCK_BASE_URL="http://192.168.50.100:8081" \
  quantdinger-backend python scripts/sync_cnetf_symbols.py --codes 159776
```

Idempotent by design (`ON CONFLICT … DO UPDATE`), and it fails loudly instead of inventing
metadata when eestock is unreachable, a code is not registered, or `type` is unmapped.

## 6. Wave W5 — e2e dependency lock and reproduction (debt ledger R115)

`web/package-lock.json` is ignored by the repository `.gitignore` (line 78), so a fresh
machine cannot `npm ci`. The lock strategy is therefore **exact pins in the tracked
`web/package.json`** plus this reproduction recipe. `node_modules/` stays out of the repo
(`.gitignore` line 74), and the ignore policy itself is not touched.

### 6.1 What is pinned

| Package | Pinned | Note |
|---|---|---|
| `@playwright/test` | `1.56.1` (no `^`, no `~`) | `web/package.json` `devDependencies` |

The resolved tree is four packages, all exact, so an unpinned `npm install` has nothing to
float: `@playwright/test@1.56.1` → `playwright@1.56.1` (exact dependency of the former) →
`playwright-core@1.56.1` (exact) plus the optional `fsevents@2.3.2`. Record the npm
`integrity` of the direct dependency when re-baselining (from the generated lock):

```
@playwright/test 1.56.1  sha512-vSMYtL/zOcFpvJCW71Q/OEGQb7KYBPAdKh35WNSkaZA75JlAO8ED8UN6GUNTm3drWomcbcqRPFqQbLae8yBTdg==
```

The pin is enforced by a test, not by a comment:
`backend_api_python/tests/unit/web_e2e/test_e2e_dependency_pins.py` (runs on the host; the
canonical container runner mounts only `backend_api_python`, so it reports an explicit
`未运行: 仓库根不可见` skip there).

### 6.2 Install (fresh machine)

```
cd web
npm install --save-exact --no-audit --no-fund      # exact pins -> deterministic tree
npm ls @playwright/test                            # expect: `-- @playwright/test@1.56.1`, no "invalid"
npx playwright install chromium                    # browser binary into the playwright cache
```

`--save-exact` keeps any future dependency edit exact; `npm ls` is the observed check that
the installed version equals the pinned version (the guard test asserts the same).

### 6.3 Run the e2e specs

`web/playwright.config.ts` requires `E2E_EVIDENCE_DIR` and has **no in-repo default**
(contract 06 row 9: evidence must land in an untracked directory, never in the repo).
Credentials come from the untracked mode-`0600` file created by the W3 provisioning step
and are injected as environment variables only — never into a spec, a report, an evidence
file, or a commit (W3/W4/W5 kept a zero-leak streak).

```
E2E_EVIDENCE_DIR=/home/eestock/workspace/research/qd-deploy-evidence/w5/e2e \
QD_WEB_BASE_URL=http://127.0.0.1:8888 \
QD_API_BASE_URL=http://127.0.0.1:5000 \
EESTOCK_BASE_URL=http://192.168.50.100:8081 \
QD_E2E_USERNAME="$(sed -n 's/^QD_E2E_USERNAME=//p' /home/eestock/workspace/research/qd-deploy-evidence/w3/.e2e-creds)" \
QD_E2E_PASSWORD="$(sed -n 's/^QD_E2E_PASSWORD=//p' /home/eestock/workspace/research/qd-deploy-evidence/w3/.e2e-creds)" \
  npx playwright test --reporter=list
# expected: 3 passed, 0 skipped, real chromium
```

Evidence written by that run (all untracked): `$E2E_EVIDENCE_DIR/e2e-results.json`
(`{"expected":3,"skipped":0,"unexpected":0,"flaky":0}`), `playwright-output/`, and the
screenshots/alignment JSONs the spec writes. The account is the minimal-privilege viewer
created by the official service path (debt ledger R113: HTTP and rendering acceptance must
use a real `POST /api/auth/login` session, never a minted token).
