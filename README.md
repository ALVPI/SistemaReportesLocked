# Sistema de tickets de incidencias para Telegram

MVP de un sistema de tickets de incidencias con bot de Telegram (aiogram 3) y panel web (FastAPI + Jinja2), con persistencia en SQLite y despliegue mediante Docker Compose.

## Funcionalidades

- **Reporte desde cualquier chat**: `/reportar` (o `/incidencia`) funciona en grupos, canales o chat privado. Si se invoca fuera del privado, el bot responde en ese chat con un botón *deep-link* para abrir el privado y continúa la conversación por DM conservando el chat de origen.
- **Asistente por DM (FSM)**: categoría → prioridad → descripción → foto opcional → resumen y confirmación.
- **Canal de incidencias**: al crear el ticket se publica un resumen en el canal configurado (`INCIDENTS_CHANNEL_ID`). Cuando el estado, la prioridad o el responsable cambian (desde el bot o el panel), el mensaje del canal se actualiza automáticamente.
- **Gestión por DM**: listar tickets abiertos, ver detalle, cambiar estado/prioridad, asignarse el ticket y añadir notas mediante comandos y botones inline.
- **Estados**: `abierto`, `en_curso`, `resuelto`, `cerrado`.
- **Prioridades**: `baja`, `media`, `alta`, `critica`.
- **Categorías configurables** (por defecto `tecnica`, `contenido`, `usuario`, `otra`).
- **Permisos por rol**: `admin`, `team_leader`, `zone_leader`, `user`. Solo `admin`, `team_leader` y `zone_leader` (y los IDs de `ADMIN_IDS`) pueden gestionar tickets y resolver/cerrar. Los roles se guardan en la base de datos (tabla `user_roles`).
- **Fotos**: se guarda el `file_id` de Telegram y se descarga una copia a `data/uploads/` para verla en el panel.
- **Panel web en español**: listado con filtros (estado, prioridad, categoría) y contadores, detalle con historial y foto, y acciones para cambiar estado/prioridad, asignar responsable y añadir notas. Protegido con login (usuario/contraseña de entorno) y cookie de sesión firmada.
- **Docker**: `Dockerfile` + `docker-compose.yml` con servicios `bot` y `web` compartiendo el volumen `./data`.

## Estructura

```
.
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .dockerignore
├── .gitignore
├── requirements.txt
├── README.md
├── data/                        # Datos persistentes (DB + uploads); ignorado por git
│   ├── .gitkeep
│   └── uploads/
└── app/
    ├── __init__.py
    ├── config.py                # Settings desde entorno (.env)
    ├── db.py                    # Engine/sesión async e init_db()
    ├── models.py                # Ticket, TicketNote, Attachment, UserRole + constantes
    ├── services.py              # Lógica de negocio y permisos
    ├── notify.py                # Formato HTML y publicación/edición en el canal
    ├── bot/
    │   ├── __init__.py
    │   ├── main.py              # Arranque del bot (polling)
    │   ├── handlers.py          # Comandos, FSM de reporte y gestión
    │   └── keyboards.py         # Botones inline
    └── web/
        ├── __init__.py
        ├── main.py              # App FastAPI, middleware de sesión y login
        ├── routes.py            # Login, listado, detalle, acciones, uploads
        ├── templates/           # base.html, login.html, tickets.html, ticket_detail.html
        └── static/style.css
```

## Configuración (.env)

Copia `.env.example` a `.env` y ajusta los valores:

```bash
cp .env.example .env
```

| Variable | Obligatoria | Descripción |
| --- | --- | --- |
| `BOT_TOKEN` | Sí | Token del bot de Telegram (BotFather). |
| `INCIDENTS_CHANNEL_ID` | No | ID del canal de incidencias (p. ej. `-1001234567890`). Si está vacío, los tickets no se publican en canal (se registra un aviso). |
| `ADMIN_IDS` | No | IDs de Telegram de administradores separados por comas. Se siembran como rol `admin` al arrancar. |
| `WEB_ADMIN_USER` | No | Usuario del panel web (por defecto `admin`). |
| `WEB_ADMIN_PASSWORD` | No | Contraseña del panel web. **Cámbiala**. |
| `WEB_SECRET_KEY` | No | Clave para firmar la cookie de sesión. **Cámbiala** por una larga y aleatoria (`python -c "import secrets; print(secrets.token_urlsafe(48))"`). |
| `BASE_URL` | No | URL pública del panel (p. ej. `https://incidencias.example.com`). Si se define, los mensajes incluyen enlace al ticket. |
| `CATEGORIES` | No | Categorías separadas por comas. Por defecto `tecnica,contenido,usuario,otra`. |
| `DATABASE_URL` | No | URL SQLAlchemy async. Local: `sqlite+aiosqlite:///./data/app.db`. Docker: `sqlite+aiosqlite:////app/data/app.db` (lo fija `docker-compose.yml`). |
| `UPLOAD_DIR` | No | Directorio de fotos descargadas. Local: `./data/uploads`. Docker: `/app/data/uploads`. |
| `WEB_PORT` | No | Puerto del panel en el host para docker compose (por defecto `8000`). |

### Preparar el canal y los admins

1. Crea un canal (o grupo) de incidencias, añade el bot como administrador con permiso para publicar mensajes.
2. Obtén su ID (p. ej. `-100...`): puedes reenviar un mensaje del canal al bot y revisar los logs, o usar un bot auxiliar. También puedes usar `/miid` para ver el ID del chat actual.
3. Copia tu ID de usuario de Telegram: escríbele al bot `/miid` en privado y añádelo a `ADMIN_IDS`.

## Ejecutar con Docker Compose (recomendado)

Requisitos: Docker y Docker Compose v2.

```bash
cp .env.example .env
# edita .env con BOT_TOKEN, ADMIN_IDS, etc.
docker compose up -d --build
docker compose logs -f
```

Esto levanta dos servicios que comparten `./data`:

- `bot`: `python -m app.bot.main` (long polling).
- `web`: `uvicorn app.web.main:app` en el puerto `${WEB_PORT:-8000}`.

El panel queda en `http://<servidor>:8000` (login con `WEB_ADMIN_USER` / `WEB_ADMIN_PASSWORD`). La base de datos (`data/app.db`) y las fotos (`data/uploads/`) se crean automáticamente.

Para actualizar tras cambios en el código:

```bash
docker compose up -d --build
```

Para parar:

```bash
docker compose down
```

> En producción, coloca el panel detrás de un proxy inverso con HTTPS (Caddy, Nginx, Traefik) y restringe el acceso. Si usas HTTPS, puedes configurar la cookie como `https_only` en `app/web/main.py`.

## Ejecutar en local (sin Docker)

Requisitos: Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# edita .env (BOT_TOKEN, ADMIN_IDS, ...). Para local deja:
#   DATABASE_URL=sqlite+aiosqlite:///./data/app.db
#   UPLOAD_DIR=./data/uploads
```

Arranca el bot y el panel en dos terminales (desde la raíz del proyecto, con el venv activado):

```bash
# Terminal 1 — bot
python -m app.bot.main

# Terminal 2 — panel web
uvicorn app.web.main:app --reload --port 8000
```

Ambos procesos inicializan la base de datos al arrancar (`create_all` + siembra de `ADMIN_IDS`).

## Comandos del bot

### Cualquier usuario

| Comando | Descripción |
| --- | --- |
| `/reportar` (alias `/incidencia`) | Crea una incidencia. En grupos pide abrir el privado con un botón; en privado inicia el asistente paso a paso. |
| `/cancelar` (alias `/cancel`) | Cancela la operación en curso (reporte o nota). |
| `/ayuda` (alias `/help`, `/comandos`) | Muestra la ayuda. |
| `/miid` (alias `/id`) | Muestra tu ID de usuario y el ID del chat. |
| `/start` | Saludo; `/start report` inicia el reporte (también se usa desde el deep-link). |

### Gestión (solo `admin`, `team_leader`, `zone_leader` — por privado)

| Comando | Descripción |
| --- | --- |
| `/tickets` (alias `/pendientes`, `/listar`) | Lista tickets abiertos con botones inline. |
| `/ticket <id>` (alias `/ver`) | Detalle del ticket con botones para cambiar estado/prioridad, añadir nota y asignarse. |
| `/estado <id> <abierto\|en_curso\|resuelto\|cerrado>` | Cambia el estado. Resolver/cerrar requiere rol gestor. |
| `/prioridad <id> <baja\|media\|alta\|critica>` | Cambia la prioridad. |
| `/nota <id> <texto>` | Añade una nota de seguimiento. |
| `/asignarme <id>` | Asigna el ticket a ti. |
| `/resolver <id>` | Marca como `resuelto`. |
| `/cerrar <id>` | Marca como `cerrado`. |

En el detalle también hay botones inline: estado, prioridad, «Añadir nota», «Asignarme» y «Volver a la lista».

### Administración (solo rol `admin` o en `ADMIN_IDS`)

| Comando | Descripción |
| --- | --- |
| `/rol <user_id> <admin\|team_leader\|zone_leader\|user>` | Asigna un rol a un usuario (opcionalmente `@usuario` como tercer argumento). |

> Los IDs de `ADMIN_IDS` siempre tienen permisos de administrador, aunque se cambie su rol en la DB. Para revocar a un admin que no esté en `ADMIN_IDS`, usa `/rol <id> user`.

## Panel web

- `GET /login` — formulario de acceso.
- `GET /` — listado de tickets con filtros `estado`, `prioridad`, `categoria` y paginación (`page`).
- `GET /tickets/{id}` — detalle con descripción, foto, datos, historial y formularios de acción.
- `POST /tickets/{id}/status` · `/priority` · `/assign` · `/notes` — acciones (redirigen de vuelta al detalle).
- `GET /uploads/{filename}` — sirve las fotos solo a usuarios autenticados y valida el nombre de fichero.
- `GET /health` — healthcheck público.

La sesión es una cookie firmada con `itsdangerous` (Starlette `SessionMiddleware`), con `SameSite=Lax`, 12 h de duración. Las rutas distintas de `/login`, `/health` y `/static/*` redirigen a `/login` si no hay sesión.

## Decisiones y limitaciones (MVP)

- **SQLite compartido entre dos contenedores**: se activa WAL y `busy_timeout=5000` para reducir bloqueos. Es suficiente para un MVP de un solo servidor con poco tráfico; para más carga, migrar a PostgreSQL cambiando `DATABASE_URL` y el driver (el código usa SQLAlchemy async).
- **FSM en memoria** (`MemoryStorage`): el estado de un reporte en curso se pierde si el bot se reinicia. No hay soporte para varias instancias del bot (polling).
- **Un único usuario de panel web**: credenciales por entorno (`WEB_ADMIN_USER` / `WEB_ADMIN_PASSWORD`). No hay multi-usuario ni roles en el panel.
- **Sin CSRF token explícito**: se mitiga con `SameSite=Lax`; si se necesita más seguridad, añadir token CSRF en los formularios.
- **Cookie no `Secure` por defecto**: para desarrollo o HTTP. Actívala (`https_only=True`) cuando el panel esté detrás de HTTPS.
- **Autor del cambio en el panel web**: se registra como `Panel web (<usuario>)` sin ID de Telegram (el login web no está vinculado a Telegram).
- **`closed_at`**: se establece al pasar a `resuelto` o `cerrado` y se limpia si el ticket se reabre.
- **Mensajes del canal**: se actualizan al cambiar estado/prioridad/responsable; si el bot no tiene permiso de edición o el mensaje fue borrado, el cambio se guarda igualmente y solo se registra un aviso en los logs.
- **Fotos**: se descarga una copia JPEG a `data/uploads/`; si la descarga falla, se conserva el `file_id` y el panel indica que no hay copia local.
- **Contenedor como root**: el `Dockerfile` no crea usuario no-root para evitar problemas de permisos con el volumen `./data` montado desde el host. En producción se puede endurecer creando un usuario y ajustando permisos del directorio.
- **Sin tests automatizados**: este MVP no incluye suite de pruebas.
