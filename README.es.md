# gluonify-source-python

[English](README.md) · [Français](README.fr.md) · **Español** · [Italiano](README.it.md) · [Deutsch](README.de.md)

> **Variantes Java.** El mismo servicio en Quarkus está en [`gluonify-source`](https://github.com/gluonify/gluonify-source) (Maven) y [`gluonify-source-gradle`](https://github.com/gluonify/gluonify-source-gradle) (Gradle). Este es su equivalente en **Python**, en la medida en que se traslada.

**El punto de partida de un servicio Python en [Gluonify](https://gluonify.io).** Un servicio pequeño y completo (unas «notas») construido con **FastAPI** y **uvicorn** sobre el SDK Python de Gluonify ([`gluonify-plasma-python`](https://github.com/gluonify/gluonify-plasma-python): distribución `gluonify` con su extra `fastapi`, `pip install "gluonify[fastapi]"`). Muestra, con código que funciona y pruebas, cómo:

1. crear un **servicio REST** (validación, roles, OpenAPI);
2. **verificar los tokens de Charm** y los roles, y dar a un navegador lo necesario para iniciar sesión;
3. guardar los datos en **gDown**, la base de datos de grafos de la plataforma (base dedicada, controlador oficial `neo4j` sobre Bolt con TLS);
4. exponer los puntos de **salud** que vigila la plataforma.

> Las aplicaciones Python se ejecutan en Gluonify con el `python3` de Debian 13 (**CPython 3.13**) de cada nodo: Bup instala las dependencias bloqueadas en un venv, firma el código y el venv en un archivo, y el nodo lo ejecuta en el mismo entorno aislado que las aplicaciones nativas. Sin Dockerfile.

## Índice
1. [Empezar en 5 minutos](#1-empezar-en-5-minutos)
2. [El mapa del proyecto](#2-el-mapa-del-proyecto)
3. [Crear un servicio REST](#3-crear-un-servicio-rest)
4. [Autenticación: los tokens de Charm](#4-autenticación-los-tokens-de-charm)
5. [Almacenamiento: memoria o gDown](#5-almacenamiento-memoria-o-gdown)
6. [Configuración](#6-configuración)
7. [Construir y desplegar](#7-construir-y-desplegar)
8. [Probar](#8-probar)
9. [Lo que se traslada de gluonify-source, y lo que aún no](#9-lo-que-se-traslada-de-gluonify-source-y-lo-que-aún-no)

---

## 1. Empezar en 5 minutos

**Requisitos**: Python 3.13 y [uv](https://docs.astral.sh/uv/). Mientras el SDK no esté publicado en PyPI, clone [`gluonify-plasma-python`](https://github.com/gluonify/gluonify-plasma-python) **junto a** este repositorio (`../gluonify-plasma-python`): `pyproject.toml` lo toma de ahí.

```bash
git clone https://github.com/gluonify/gluonify-source-python.git
cd gluonify-source-python
uv sync
SOURCE_DEV=1 uv run gluonify-source
```

`SOURCE_DEV=1` da a toda petición sin token una identidad «dev» con todos los roles (rechazada en la plataforma). Las notas están en memoria. Después:

| Dirección | Contenido |
|---|---|
| `/api/notes` | la API REST (JSON) |
| `/api/platform` | lo que proporcionó la plataforma (entorno, servicios concedidos, almacenamiento) y la clave Top `GREETING` (`greeting`, leída con `Top.get`) |
| `/api/auth-config` | configuración pública de inicio de sesión para una interfaz web (cliente y direcciones de Charm) |
| `/docs` · `/openapi.json` | Swagger UI y contrato OpenAPI (interactivo en local, de solo lectura en la plataforma: sin Authorize ni Try it out; bloqueados en las rutas públicas en PRD, como `/q/` para Quarkus) |
| `/health/ready` · `/health/live` | disponibilidad (el almacenamiento responde) y vida |

```bash
curl -s localhost:8080/api/notes -H 'Content-Type: application/json' -d '{"title":"Compras","body":"pan"}'
curl -s localhost:8080/api/notes
```

## 2. El mapa del proyecto

```
pyproject.toml              el proyecto: dependencias, comando gluonify-source, ruff, pytest
uv.lock                     el archivo de bloqueo universal (huellas de cada archivo de PyPI)
requirements.lock           `uv export` de uv.lock, con huellas: lo que Bup instala con `pip install --require-hashes`
gluonify.json               leído por Bup: gdownDatabase, variable del puerto, ruta de salud («uses» se deduce de los marcadores del SDK)
deploy/appspec.json         un ejemplo de AppSpec para un despliegue manual
src/gluonify_source/
  main.py                   build(): create_app del SDK + notas + plataforma + disponibilidad; run() arranca uvicorn
  config.py                 cada variable leída, con su valor por defecto
  notes/models.py           NewNote (cuerpo validado), Note
  notes/api.py              ← EL MODELO DE UN RECURSO REST (para copiar)
  notes/store.py            la interfaz NoteStore; MemoryNoteStore, GraphNoteStore (gDown)
  notes/gdown.py            CÓMO LLEGAR A gDOWN: el controlador neo4j en diez líneas (solo TLS, CA de la plataforma)
  notes/bounded.py          un límite de tiempo en cada llamada a gDown, que el controlador no tiene
  notes/stores.py           elige la implementación (SOURCE_STORE): el lugar para conectar la suya
  platform.py               /api/platform y /api/auth-config
tests/                      Charm simulado por una clave P-256 y su JWKS, gDown por un falso controlador neo4j
```

## 3. Crear un servicio REST

Lea [`notes/api.py`](src/gluonify_source/notes/api.py): es el modelo.

1. **El modelo**: un `BaseModel` de pydantic (validado, serializado, descrito por OpenAPI).
2. **El router**: `APIRouter(prefix="/api/orders", tags=["Orders"])`, funciones `@router.get/post/delete`, roles con una dependencia `Annotated[Principal, Depends(require_roles("shop:write"))]`. Inclúyalo en `main.build()`.
3. **Códigos HTTP**: 201 + `Location` al crear, 204 sin cuerpo, 400 para un cuerpo no válido (`{"error": "invalid body", "violations": [...]}`), 401 sin token válido, 403 sin el rol, 404 para un identificador desconocido, 409 cuando el almacenamiento en memoria está lleno (`{"error": "too many notes in memory: …"}`). Los errores son `{"error": "…"}`.
4. **Las pruebas**: copie [`tests/test_notes.py`](tests/test_notes.py): `charm.bearer("shop:read")` crea un token de prueba firmado.

El almacenamiento está detrás de [`NoteStore`](src/gluonify_source/notes/store.py): impleméntela y añada un caso en [`stores.py`](src/gluonify_source/notes/stores.py).

## 4. Autenticación: los tokens de Charm

La API verifica los tokens portadores emitidos por **Charm** (JWT, ES256) con `require_roles` de `gluonify.fastapi`: nada que configurar en la plataforma. El SDK lee las claves de Charm en `GLUONIFY_SERVICE_CHARM_URL`, comprueba el emisor `GLUONIFY_OIDC_ISSUER` y la audiencia `GLUONIFY_OIDC_AUDIENCE` (`gluonify-source` por defecto), y lee los roles del claim `roles` (`source:read`, `source:write`). Una interfaz web inicia sesión en el propio Charm (código de autorización + PKCE, el kit `@gluonify/ui`) gracias a `GET /api/auth-config`; la contraseña nunca se escribe en esta aplicación.

## 5. Almacenamiento: memoria o gDown

`SOURCE_STORE=auto` (por defecto) usa **gDown** cuando la plataforma proporciona una base dedicada (`GLUONIFY_GDOWN_DATABASE`, de `"gdownDatabase": true`), y la memoria en otro caso. `GraphNoteStore` ejecuta cuatro sentencias Cypher parametrizadas en la base dedicada con el controlador oficial **`neo4j`**. No hay cliente gDown en el SDK: basta el controlador, y es su instalación (o la de **`neomodel`**, un OGM encima, si prefiere clases mapeadas) lo que hace que Bup deduzca `?gdown`.

El almacenamiento **en memoria** sirve para probar la aplicación: cada instancia tiene sus propias notas, desaparecen cuando se detiene, y contiene como máximo **200 notas por persona y 2000 en total** (`MAX_NOTES_PER_PERSON` y `MAX_NOTES` en [`notes/store.py`](src/gluonify_source/notes/store.py)). Una nota más se rechaza con un 409; no se elimina nada para hacer sitio. La lista solo muestra las 200 notas más recientes de todas las personas: guarde el identificador de una nota más antigua para leerla o eliminarla. Para conservar las notas, despliegue con `"gdownDatabase": true`.

**Cómo llegar a gDown** ([`notes/gdown.py`](src/gluonify_source/notes/gdown.py), mostrado aquí con `os.environ`): Bolt es **solo TLS**, y la plataforma inyecta `GLUONIFY_GDOWN_BOLT_URL` (`bolt+s://` o `neo4j+s://`), `GLUONIFY_GDOWN_DATABASE`, `GLUONIFY_GDOWN_USER`, `GLUONIFY_GDOWN_PASSWORD` y `GLUONIFY_GDOWN_CA_FILE` (el PEM de la CA).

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

El controlador rechaza una CA propia con un esquema `+s`, de ahí `encrypted=True` con `TrustCustomCAs`: sigue siendo TLS, verificado con la CA de la plataforma. Una dirección `bolt://` sin TLS se rechaza, salvo con `SOURCE_DEV=1` (un gDown local), que la plataforma rechaza.

**Un gDown que deja de responder.** Cada llamada tiene un límite, en constantes junto al código: 5 s para abrir una conexión u obtener una libre (`notes/gdown.py`), 10 s para una petición y 5 s para la sonda de disponibilidad, reintentos incluidos (`notes/store.py`). El controlador `neo4j` síncrono no puede limitar la espera de una respuesta: espera el tiempo que dice el servidor (300 s para gDown), o sin límite si el servidor no dice nada. Por eso [`notes/bounded.py`](src/gluonify_source/notes/bounded.py) ejecuta el controlador asíncrono, cancela la llamada al llegar al límite y cierra su conexión. Quien llama recibe entonces el mismo 500 que cuando gDown es inaccesible, y `/health/ready` responde 503. Una creación o una eliminación que termina así puede haberse realizado en gDown: vuelva a leer las notas antes de repetirla.

## 6. Configuración

Toda la configuración viene del entorno (la plataforma, o el almacén Top); nada secreto va a Git.

| Variable | Por defecto | Función |
|---|---|---|
| `SOURCE_STORE` | `auto` | `auto`, `memory` o `gdown` |
| `SOURCE_DEV` | ausente | `1`: identidad de desarrollo para peticiones sin token (rechazada en la plataforma) |
| `PORT` | `8080` | puerto de escucha (siempre `0.0.0.0`) |
| `GLUONIFY_SOURCE_OIDC_ISSUER`, `GLUONIFY_SOURCE_OIDC_AUDIENCE`, `GLUONIFY_SOURCE_OIDC_CLIENT_ID` | valores `GLUONIFY_OIDC_*` de la plataforma | prevalecen sobre los valores de la plataforma |
| `GLUONIFY_SOURCE_CHARM_PUBLIC_URL` | `GLUONIFY_OIDC_PUBLIC_URL`, si no, deducida del emisor | dirección pública de Charm para el navegador |
| `SOURCE_AUTH_SCOPE` | `openid` | ámbito del inicio de sesión del navegador |
| `GLUONIFY_GDOWN_BOLT_URL`, `GLUONIFY_GDOWN_CA_FILE` | inyectadas por la plataforma | dirección Bolt de gDown (`bolt+s://`, solo TLS) y la CA de confianza |

**Emisor forzado y reino de organización.** Las claves de los tokens siguen siempre `GLUONIFY_OIDC_REALM` (inyectada para una aplicación de una organización), mientras que `GLUONIFY_SOURCE_OIDC_ISSUER` sustituye el emisor que deben llevar los tokens. Cuando el reino está definido y el emisor forzado no es el de ese reino (`<dirección pública o interna de Charm>/realms/<reino>`, comparado sin barra final ni mayúsculas del esquema y del host), la aplicación registra **una advertencia al arrancar** que nombra ambas variables y las partes de reino, y arranca igualmente con el emisor forzado: todos los tokens del reino serán rechazados. Quite el emisor forzado o ponga el emisor del reino. Nada de esto llega a un cliente. La audiencia forzada no se comprueba: la audiencia (`gluonify-<app>`) no depende del reino.

## 7. Construir y desplegar

Bup reconoce un proyecto Python por su `pyproject.toml`, exige el archivo de bloqueo, analiza el código (SonarQube, reglas de llamadas peligrosas, `pip-audit`), instala `requirements.lock` con `pip install --require-hashes` en un venv, y firma el código y el venv en un gzip. **`uses` se deduce** de los marcadores `[gluonify.uses]` de las distribuciones del SDK instaladas en ese venv (`gluonify` declara `charm`; la distribución `neo4j` hace deducir `gdown`); `gluonify.json` solo indica lo que no se puede deducir:

```json
{"gdownDatabase": true, "portEnv": "PORT", "health": "/health/ready"}
```

Tras cambiar una dependencia: `uv lock && uv export --format requirements-txt --no-dev --no-emit-project -o requirements.lock`. (El framework Python de Bup es la fase V3-2 de la especificación: aún no disponible.)

## 8. Probar

```bash
uv run pytest --cov          # 95 pruebas
uv run ruff check . && uv run ruff format --check .
```

Charm se simula con un par de claves P-256 cuyo JWKS lee el verificador; gDown con un falso controlador `neo4j` que interpreta las cuatro sentencias, y con un servidor TCP local que deja de responder para los límites (`tests/test_bounds.py`). Ambos almacenamientos pasan las mismas pruebas de API. `tests/test_conformity.py` comprueba el archivo de bloqueo y sus huellas, Python 3.13, la ausencia de archivos sensibles y de Dockerfile, y que los `uses` deducidos y declarados igualan los de `deploy/appspec.json`.

## 9. Lo que se traslada de gluonify-source, y lo que aún no

| gluonify-source (Java) | Aquí |
|---|---|
| API REST de notas, roles, validación, OpenAPI | ✅ (`tests/test_notes.py`) |
| Tokens de Charm, `/api/auth-config` | ✅ |
| Almacenamiento Gdown (API HTTP en Java) | ✅ (`tests/test_gdown.py`) con el controlador `neo4j` sobre Bolt con TLS |
| Almacenamiento en memoria, salud ready/live, `/api/platform` | ✅ (`tests/test_platform.py`) |
| Interfaz Vue (Quinoa) | ❌ no portada: servir una interfaz construida con `StaticFiles`, o alojarla en Field |
| Almacenamiento en archivos (`/distributed/std`) | ❌ |
| Webhooks de Photon (`/hooks`), documentos con Crystallon | ❌ (aún sin cliente Python en el SDK) |
| Ejecutable nativo | no aplica: CPython del nodo |
| `scripts/rename.py` | ❌: renombrar a mano `gluonify_source`, el nombre del proyecto y `AUDIENCE` de `config.py` |

## Licencia

Copyright (c) 2026 Gluonify.

Este repositorio se publica bajo la [licencia Apache, versión 2.0](LICENSE). Puede usarlo, modificarlo y
redistribuirlo, incluso con fines comerciales, en las condiciones de esa licencia; se entrega «tal cual»,
sin garantía. Los componentes de terceros conservan sus propias licencias (véase `NOTICE` si existe).
