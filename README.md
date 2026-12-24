# gluonify-source-python

**English** · [Français](README.fr.md) · [Español](README.es.md) · [Italiano](README.it.md) · [Deutsch](README.de.md)

> **Java variants.** The same service in Quarkus lives in [`gluonify-source`](https://github.com/gluonify/gluonify-source) (Maven) and [`gluonify-source-gradle`](https://github.com/gluonify/gluonify-source-gradle) (Gradle). This one is its **Python** counterpart, as far as it maps.

**The starting point for a Python service on [Gluonify](https://gluonify.io).** A small, complete service (some "notes") built with **FastAPI** and **uvicorn** on top of the Gluonify Python SDK ([`gluonify-plasma-python`](https://github.com/gluonify/gluonify-plasma-python): distribution `gluonify` with its extra `fastapi`, `pip install "gluonify[fastapi]"`). It shows, with running code and tests, how to:

1. build a **REST service** (validation, roles, OpenAPI);
2. **verify Charm tokens** and check roles, and give a browser what it needs to sign in;
3. keep data in **gDown**, the platform's graph database (dedicated database, official `neo4j` driver over Bolt with TLS);
4. expose the **health** endpoints the platform watches.

> Python applications run on Gluonify with the `python3` of Debian 13 (**CPython 3.13**) on each node: Bup installs your locked dependencies into a venv, signs code and venv in one archive, and the node runs it in the same sandbox as native applications. No Dockerfile.

## Contents
1. [Getting started in 5 minutes](#1-getting-started-in-5-minutes)
2. [The project map](#2-the-project-map)
3. [Building a REST service](#3-building-a-rest-service)
4. [Authentication: Charm tokens](#4-authentication-charm-tokens)
5. [Storage: memory or gDown](#5-storage-memory-or-gdown)
6. [Configuration](#6-configuration)
7. [Building and deploying](#7-building-and-deploying)
8. [Testing](#8-testing)
9. [What maps from gluonify-source, and what does not yet](#9-what-maps-from-gluonify-source-and-what-does-not-yet)

---

## 1. Getting started in 5 minutes

**Prerequisites**: Python 3.13 and [uv](https://docs.astral.sh/uv/). Until the SDK is published on PyPI, clone [`gluonify-plasma-python`](https://github.com/gluonify/gluonify-plasma-python) **next to** this repository (`../gluonify-plasma-python`): `pyproject.toml` takes it from there.

```bash
git clone https://github.com/gluonify/gluonify-source-python.git
cd gluonify-source-python
uv sync
SOURCE_DEV=1 uv run gluonify-source
```

`SOURCE_DEV=1` gives every request without a token a "dev" identity with all roles (refused on the platform). Notes are in memory. Then:

| Address | Content |
|---|---|
| `/api/notes` | the REST API (JSON) |
| `/api/platform` | what the platform provided (environment, granted services, storage) and the Top key `GREETING` (`greeting`, read with `Top.get`) |
| `/api/auth-config` | public sign-in configuration for a browser UI (Charm client id and endpoints) |
| `/docs` · `/openapi.json` | Swagger UI and the OpenAPI contract (interactive locally, read-only on the platform: no Authorize, no Try it out; blocked on public routes in PRD, like `/q/` for Quarkus) |
| `/health/ready` · `/health/live` | readiness (the storage answers) and liveness |

```bash
curl -s localhost:8080/api/notes -H 'Content-Type: application/json' -d '{"title":"Groceries","body":"bread"}'
curl -s localhost:8080/api/notes
```

## 2. The project map

```
pyproject.toml              the project: dependencies, script gluonify-source, ruff, pytest
uv.lock                     the universal lock file (hashes of every PyPI file)
requirements.lock           `uv export` of uv.lock, with hashes: what Bup installs with `pip install --require-hashes`
gluonify.json               read by Bup: gdownDatabase, port variable, health path ("uses" is inferred from the SDK markers)
deploy/appspec.json         an example AppSpec for a deployment by hand
src/gluonify_source/
  main.py                   build(): create_app of the SDK + notes + platform + readiness; run() starts uvicorn
  config.py                 every variable read, with its default
  notes/models.py           NewNote (validated body), Note
  notes/api.py              ← THE MODEL OF A REST RESOURCE (to copy)
  notes/store.py            the NoteStore interface; MemoryNoteStore, GraphNoteStore (gDown)
  notes/gdown.py            HOW TO REACH gDOWN: the neo4j driver in ten lines (TLS only, platform CA)
  notes/bounded.py          a deadline on every call to gDown, which the driver does not have
  notes/stores.py           picks the implementation (SOURCE_STORE): the place to plug in yours
  platform.py               /api/platform and /api/auth-config
tests/                      Charm faked by a P-256 key and its JWKS, gDown by a fake neo4j driver
```

## 3. Building a REST service

Read [`notes/api.py`](src/gluonify_source/notes/api.py): it is the model.

1. **The model**: a pydantic `BaseModel` (validated, serialised, described by OpenAPI).
2. **The router**: `APIRouter(prefix="/api/orders", tags=["Orders"])`, functions with `@router.get/post/delete`, roles with a dependency `Annotated[Principal, Depends(require_roles("shop:write"))]`. Include it in `main.build()`.
3. **HTTP codes**: 201 + `Location` on creation, 204 with no body, 400 for an invalid body (`{"error": "invalid body", "violations": [...]}`), 401 without a valid token, 403 without the role, 404 for an unknown id, 409 when the in-memory store is full (`{"error": "too many notes in memory: …"}`). Errors are `{"error": "…"}`.
4. **The tests**: copy [`tests/test_notes.py`](tests/test_notes.py): `charm.bearer("shop:read")` makes a signed test token.

Storage sits behind [`NoteStore`](src/gluonify_source/notes/store.py): implement it and add a case in [`stores.py`](src/gluonify_source/notes/stores.py).

## 4. Authentication: Charm tokens

The API verifies bearer tokens issued by **Charm** (JWT, ES256) with `require_roles` of `gluonify.fastapi`: nothing to configure on the platform. The SDK fetches Charm's keys from `GLUONIFY_SERVICE_CHARM_URL`, checks the issuer `GLUONIFY_OIDC_ISSUER` and the audience `GLUONIFY_OIDC_AUDIENCE` (`gluonify-source` by default), and reads the roles from the `roles` claim (`source:read`, `source:write`). A browser UI signs in with Charm itself (authorization code + PKCE, the `@gluonify/ui` kit) using `GET /api/auth-config`; the password is never typed into this application. Deployed for an **organization**, the issuer is that organization's realm (`<charm>/realms/org-<org>`): the SDK reads the keys of `GLUONIFY_OIDC_REALM`, and `/api/auth-config` gives the realm's own endpoints (`/realms/org-<org>/protocol/openid-connect/auth|token|logout`); the platform realm keeps Charm's root endpoints (`/authorize`, `/token`, `/logout`).

## 5. Storage: memory or gDown

`SOURCE_STORE=auto` (default) uses **gDown** when the platform provides a dedicated database (`GLUONIFY_GDOWN_DATABASE`, from `"gdownDatabase": true`), memory otherwise. `GraphNoteStore` runs four parameterised Cypher statements on the dedicated database with the official **`neo4j`** driver. There is no SDK client for gDown: the driver is enough, and installing it (or **`neomodel`**, an OGM on top of it, if you prefer mapped classes) is what makes Bup infer `?gdown`.

The **in-memory** store is for trying the application: each instance has its own notes, they disappear when it stops, and it holds at most **200 notes per person and 2000 in total** (`MAX_NOTES_PER_PERSON` and `MAX_NOTES` in [`notes/store.py`](src/gluonify_source/notes/store.py)). One more note is refused with a 409; nothing is removed to make room. The list shows only the 200 most recent notes of everyone: keep the id of an older one to read or delete it. To keep notes, deploy with `"gdownDatabase": true`.

**How to reach gDown** ([`notes/gdown.py`](src/gluonify_source/notes/gdown.py), shown here with `os.environ`): Bolt is **TLS only**, and the platform injects `GLUONIFY_GDOWN_BOLT_URL` (`bolt+s://` or `neo4j+s://`), `GLUONIFY_GDOWN_DATABASE`, `GLUONIFY_GDOWN_USER`, `GLUONIFY_GDOWN_PASSWORD` and `GLUONIFY_GDOWN_CA_FILE` (the CA PEM).

```python
import asyncio
import os

import neo4j  # pip install neo4j  (Bup then infers "?gdown")

# seconds: a connection (or the wait for a free one), then the retries after a failure
BOUNDS = {"connection_timeout": 5.0, "connection_acquisition_timeout": 5.0, "max_transaction_retry_time": 2.0}


def gdown_driver(dev: bool = False) -> neo4j.AsyncDriver:
    url = os.environ["GLUONIFY_GDOWN_BOLT_URL"]  # bolt+s://… or neo4j+s://…
    scheme, rest = url.split("://", 1)
    if not scheme.endswith("+s") and not dev:
        raise RuntimeError("gDown: TLS required (bolt+s:// or neo4j+s://)")
    auth = (os.environ["GLUONIFY_GDOWN_USER"], os.environ["GLUONIFY_GDOWN_PASSWORD"])
    ca = os.environ.get("GLUONIFY_GDOWN_CA_FILE")
    if ca and scheme.endswith("+s"):  # the driver refuses a custom CA with "+s": same TLS, explicit trust
        return neo4j.AsyncGraphDatabase.driver(f"{scheme[:-2]}://{rest}", auth=auth, encrypted=True,
                                               trusted_certificates=neo4j.TrustCustomCAs(ca), **BOUNDS)
    return neo4j.AsyncGraphDatabase.driver(url, auth=auth, **BOUNDS)


driver = gdown_driver()


async def titles() -> list[str]:
    async with asyncio.timeout(10):  # not an option of the driver: without it a stalled gDown holds the caller
        records, _, _ = await driver.execute_query("MATCH (n:Note) RETURN n.title AS title",
                                                   database_=os.environ["GLUONIFY_GDOWN_DATABASE"])
    return [r["title"] for r in records]
```

The driver refuses a custom CA with a `+s` scheme, hence `encrypted=True` with `TrustCustomCAs`: still TLS, verified against the platform CA. A plain `bolt://` URL is refused, except with `SOURCE_DEV=1` (a local gDown), which the platform refuses.

**A gDown that stalls.** Every call has a limit, in constants next to the code: 5 s to open a connection or to get a free one (`notes/gdown.py`), 10 s for a request and 5 s for the readiness probe, retries included (`notes/store.py`). The synchronous `neo4j` driver cannot bound the wait for an answer: it waits as long as the server says (300 s for gDown), or without limit if the server says nothing. So [`notes/bounded.py`](src/gluonify_source/notes/bounded.py) runs the asynchronous driver, cancels the call at the limit and closes its connection. The caller then gets the same 500 as when gDown is unreachable, and `/health/ready` answers 503. A creation or a deletion that ends this way may still have been done by gDown: read the notes again before repeating it.

## 6. Configuration

All configuration comes from the environment (the platform, or the Top vault); nothing secret goes into Git.

| Variable | Default | Role |
|---|---|---|
| `SOURCE_STORE` | `auto` | `auto`, `memory` or `gdown` |
| `SOURCE_DEV` | unset | `1`: development identity for requests without a token (refused on the platform) |
| `PORT` | `8080` | listening port (always `0.0.0.0`) |
| `GLUONIFY_SOURCE_OIDC_ISSUER`, `GLUONIFY_SOURCE_OIDC_AUDIENCE`, `GLUONIFY_SOURCE_OIDC_CLIENT_ID` | platform values `GLUONIFY_OIDC_*` | override the platform values |
| `GLUONIFY_SOURCE_CHARM_PUBLIC_URL` | `GLUONIFY_OIDC_PUBLIC_URL`, else derived from the issuer | Charm's public address for the browser |
| `SOURCE_AUTH_SCOPE` | `openid` | scope of the browser sign-in |
| `GLUONIFY_GDOWN_BOLT_URL`, `GLUONIFY_GDOWN_CA_FILE` | injected by the platform | gDown's Bolt address (`bolt+s://`, TLS only) and the CA to trust |

**Issuer override and organization realm.** The token keys always follow `GLUONIFY_OIDC_REALM` (injected for an application of an organization), while `GLUONIFY_SOURCE_OIDC_ISSUER` replaces the issuer the tokens must carry. When the realm is set and the override is not that realm's issuer (`<Charm's public or internal address>/realms/<realm>`, compared without trailing slash nor case of scheme and host), the application logs **one warning at startup** naming both variables and the realm parts, and still starts with the override: every token of the realm will be refused. Remove the override, or set it to the realm's issuer. Nothing of this reaches a client. The audience override is not checked: the audience (`gluonify-<app>`) does not depend on the realm.

## 7. Building and deploying

Bup detects a Python project by its `pyproject.toml`, requires the lock file, analyses the code (SonarQube, dangerous-call rules, `pip-audit`), installs `requirements.lock` with `pip install --require-hashes` into a venv, and signs code and venv in one gzip. **`uses` is inferred** from the `[gluonify.uses]` markers of the SDK distributions installed in that venv (`gluonify` declares `charm`; the `neo4j` distribution infers `gdown`), so `gluonify.json` only says what cannot be inferred:

```json
{"gdownDatabase": true, "portEnv": "PORT", "health": "/health/ready"}
```

After changing a dependency: `uv lock && uv export --format requirements-txt --no-dev --no-emit-project -o requirements.lock`. (Bup's Python framework is phase V3-2 of the specification: not available yet.)

## 8. Testing

```bash
uv run pytest --cov          # 95 tests
uv run ruff check . && uv run ruff format --check .
```

Charm is faked by a P-256 key pair whose JWKS the verifier reads; gDown by a fake `neo4j` driver that interprets the four statements, and by a local TCP server that stalls for the limits (`tests/test_bounds.py`). Both stores run the same API tests. `tests/test_conformity.py` checks the lock file and its hashes, Python 3.13, no sensitive file, no Dockerfile, and that inferred plus declared `uses` equal those of `deploy/appspec.json`.

## 9. What maps from gluonify-source, and what does not yet

| gluonify-source (Java) | Here |
|---|---|
| Notes REST API, roles, validation, OpenAPI | ✅ (`tests/test_notes.py`) |
| Charm tokens, `/api/auth-config` (platform realm and an organization's) | ✅ unit tests and e2e (`e2e-source-python.sh` section H, organization realm: 51/51 on 2026-11-25, x86_64) |
| Gdown store (HTTP API in Java) | ✅ (`tests/test_gdown.py`) with the `neo4j` driver over Bolt with TLS |
| Memory store, health ready/live, `/api/platform` | ✅ (`tests/test_platform.py`) |
| Vue UI (Quinoa) | ❌ not ported: serve a built UI with `StaticFiles`, or host it on Field |
| Files store (`/distributed/std`) | ❌ |
| Photon webhooks (`/hooks`), documents with Crystallon | ❌ (no Python client in the SDK yet) |
| Native executable | not applicable: CPython of the node |
| e2e on a real cluster (`e2e-source.sh`) | ✅ `gluonify-chamber/scripts/e2e-source-python.sh` (29/29 on 2026-10-14, arm64): health, Charm tokens, Top, gDown over Bolt+TLS, `uses` inferred by Bup, sleep and wake; SDK installed from the local checkout until it is on PyPI |
| `scripts/rename.py` | ❌: rename `gluonify_source`, the project name and `AUDIENCE` in `config.py` by hand |

## License

Copyright (c) 2026 Gluonify.

This repository is released under the [Apache License, Version 2.0](LICENSE). You may use, modify and
redistribute it, including commercially, under the terms of that license; it is provided "as is",
without warranty. Third-party components remain under their own licenses (see `NOTICE` where present).
