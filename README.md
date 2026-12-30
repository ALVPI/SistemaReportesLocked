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
- **Panel web en español**: listado con filtros (estado, prioridad, categoría) y contadores, detalle con historial y foto, y acciones para cambiar estado/prioridad, asignar responsable y añadir notas. Login multiusuario contra la tabla `panel_users` (contraseñas con hash PBKDF2) y cookie de sesión firmada. Los administradores gestionan usuarios; cualquier usuario puede cambiar su contraseña.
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
    ├── models.py                # Ticket, TicketNote, Attachment, UserRole, PanelUser + constantes
    ├── security.py              # Hash/verificación de contraseñas (PBKDF2, stdlib)
    ├── services.py              # Lógica de negocio, permisos y usuarios del panel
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
        ├── templates/           # base.html, login.html, tickets.html, ticket_detail.html, users.html, user_form.html, password_reset.html, password_change.html
        └── static/style.css
```

## Instalación

### Requisitos
- **Docker** y **Docker Compose v2** (recomendado para producción).
- O bien **Python 3.12+** para ejecución local.
- Un bot de Telegram creado con [@BotFather](https://t.me/BotFather) (token).
- (Opcional) Un canal/grupo de incidencias donde el bot sea administrador.
- Para despliegue en servidor: **Ubuntu 20.04/22.04/24.04** con Nginx (ver sección de despliegue automático).

### 1. Obtener el código

```bash
git clone <URL_DEL_REPOSITORIO> SistemaReportesLocked
cd SistemaReportesLocked
```

> Si ya tienes el código en el servidor, simplemente sitúate en el directorio del proyecto.

### 2. Configurar variables de entorno

```bash
cp .env.example .env
```

Edita `.env` y define como mínimo:

- `BOT_TOKEN`: token de @BotFather.
- `WEB_ADMIN_USER` / `WEB_ADMIN_PASSWORD`: credenciales del admin inicial del panel (cámbialas).
- `WEB_SECRET_KEY`: clave larga y aleatoria para firmar sesiones:
  ```bash
  python3 -c "import secrets; print(secrets.token_urlsafe(48))"
  ```
- `INCIDENTS_CHANNEL_ID`: ID del canal de incidencias (el bot debe ser admin del canal).
- `ADMIN_IDS`: tu ID de Telegram (puedes obtenerlo con `/miid` en el bot).

Más detalles en la tabla de [configuración](#configuración-env).

### 3. Elegir método de ejecución

| Método | Cuándo usarlo | Comando |
| --- | --- | --- |
| **Docker Compose** | Desarrollo local o servidor simple | `docker compose up -d --build` |
| **Script automático (Ubuntu + Nginx)** | Servidor Ubuntu con dominio/HTTPS | `sudo bash deploy/deploy.sh --domain tickets.tudominio.com --email tu@correo.com` |
| **Local (sin Docker)** | Desarrollo | ver [Ejecutar en local](#ejecutar-en-local-sin-docker) |

### 4. Primer acceso

- **Panel web:** abre `http://localhost:8000` (o tu dominio) e inicia sesión con el usuario bootstrap de `.env`.
- Desde **Usuarios** (solo admin) crea las cuentas del resto del equipo y reparte credenciales temporales.
- **Bot:** abre el chat del bot en Telegram, envía `/start` y prueba `/reportar` (o `/incidencia`) desde cualquier chat.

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
| `WEB_ADMIN_USER` | No | Usuario admin inicial del panel (bootstrap). Por defecto `admin`. Si no existe en `panel_users`, se crea al arrancar. |
| `WEB_ADMIN_PASSWORD` | No | Contraseña del admin inicial (bootstrap). **Cámbiala**. Solo se usa al crear el usuario; si ya existe no se sobreescribe. |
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

El panel queda en `http://<servidor>:8000`. En el primer arranque se crea el usuario admin con `WEB_ADMIN_USER` / `WEB_ADMIN_PASSWORD` (bootstrap); después el acceso y la gestión de usuarios se hace contra la tabla `panel_users` desde el propio panel. La base de datos (`data/app.db`) y las fotos (`data/uploads/`) se crean automáticamente.

Para actualizar tras cambios en el código:

```bash
docker compose up -d --build
```

Para parar:

```bash
docker compose down
```

> En producción, coloca el panel detrás de un proxy inverso con HTTPS (Caddy, Nginx, Traefik) y restringe el acceso. Si usas HTTPS, puedes configurar la cookie como `https_only` en `app/web/main.py`.

## Despliegue automático en Ubuntu + Nginx

Para un servidor Ubuntu (20.04/22.04/24.04) con Nginx, el repo incluye un script que instala Docker/Nginx si faltan, levanta los contenedores y configura el reverse proxy.

```bash
# En el servidor (como root), dentro del directorio del proyecto:
sudo bash deploy/deploy.sh --domain tickets.tudominio.com --email tu@correo.com
```

Opciones útiles:

```bash
# Sin dominio (solo IP, sin HTTPS/certbot)
sudo bash deploy/deploy.sh --ip 203.0.113.10 --no-certbot

# Si ya tienes Docker/Nginx instalados
sudo bash deploy/deploy.sh --domain tickets.tudominio.com --email tu@correo.com --skip-docker-install --skip-nginx-install

# Ver ayuda
bash deploy/deploy.sh --help
```

Qué hace el script:
- Instala Docker (oficial) y Nginx si no están presentes.
- Crea `.env` desde `.env.example` si no existe y genera una `WEB_SECRET_KEY` segura (debes editar `BOT_TOKEN`, `INCIDENTS_CHANNEL_ID`, `ADMIN_IDS` y credenciales web).
- Ejecuta `docker compose up -d --build`.
- Publica la config de Nginx (`deploy/nginx-sistema-reportes.conf`) como sitio y recarga Nginx.
- (Opcional) Obtiene certificado TLS con Certbot/Let's Encrypt y activa redirección HTTPS.
- Si UFW está activo, permite `Nginx Full`.

Notas:
- El panel se publica por Nginx (80/443). Por defecto `docker-compose.yml` enlaza el puerto web a `127.0.0.1` (`WEB_BIND=127.0.0.1`) para no exponerlo directamente.
- Asegura que el DNS del dominio apunte al servidor antes de usar certbot.
- Para redeplegar tras cambios: `sudo bash deploy/deploy.sh --domain ... --email ...` (es idempotente) o `docker compose up -d --build`.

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

Ambos procesos inicializan la base de datos al arrancar (`create_all` + siembra de `ADMIN_IDS` + bootstrap del admin del panel si no existe).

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

### Usuarios y credenciales (bootstrap)

- Al iniciar (`init_db`), si no existe el usuario `WEB_ADMIN_USER` en la tabla `panel_users`, se crea con rol `admin`, activo y la contraseña `WEB_ADMIN_PASSWORD` (hash PBKDF2-HMAC-SHA256 con salt por usuario). Si el usuario ya existe, **no** se modifica su contraseña, para no pisar cambios hechos desde el panel.
- El resto de usuarios se crean y gestionan desde el panel (solo rol `admin`): crear, activar/desactivar y restablecer contraseña. Roles disponibles en el panel: `admin`, `team_leader`, `zone_leader` (todos pueden gestionar tickets según la lógica existente).
- Cualquier usuario logueado puede cambiar su propia contraseña (pide la actual).
- Las contraseñas se almacenan con formato `pbkdf2_sha256$<iteraciones>$<salt_hex>$<hash_hex>` usando solo la biblioteca estándar.

### Rutas

- `GET /login` · `POST /login` — acceso con usuario y contraseña contra `panel_users` (solo cuentas activas).
- `POST /logout` — cierra sesión.
- `GET /` — listado de tickets con filtros `estado`, `prioridad`, `categoria` y paginación (`page`).
- `GET /tickets/{id}` — detalle con descripción, foto, datos, historial y formularios de acción.
- `POST /tickets/{id}/status` · `/priority` · `/assign` · `/notes` — acciones (redirigen de vuelta al detalle); requieren rol con permisos de gestión/resolución.
- `GET /users` — listado de usuarios (solo `admin`).
- `GET/POST /users/new` — crear usuario (solo `admin`).
- `POST /users/{id}/toggle` — activar/desactivar usuario (solo `admin`; no permite desactivarse a sí mismo).
- `GET/POST /users/{id}/password` — restablecer contraseña de un usuario (solo `admin`, sin pedir la actual).
- `GET/POST /mi-cuenta/password` — cambiar la propia contraseña (logueado, pide actual + nueva + confirmación).
- `GET /uploads/{filename}` — sirve las fotos solo a usuarios autenticados y valida el nombre de fichero.
- `GET /health` — healthcheck público.

La sesión es una cookie firmada con `itsdangerous` (Starlette `SessionMiddleware`), con `SameSite=Lax`, 12 h de duración. Guarda `user_id`, `username`, `role` y `display_name`. Las rutas distintas de `/login`, `/health` y `/static/*` redirigen a `/login` si no hay sesión; en cada petición se comprueba que la cuenta siga activa.

## Decisiones y limitaciones (MVP)

- **SQLite compartido entre dos contenedores**: se activa WAL y `busy_timeout=5000` para reducir bloqueos. Es suficiente para un MVP de un solo servidor con poco tráfico; para más carga, migrar a PostgreSQL cambiando `DATABASE_URL` y el driver (el código usa SQLAlchemy async).
- **FSM en memoria** (`MemoryStorage`): el estado de un reporte en curso se pierde si el bot se reinicia. No hay soporte para varias instancias del bot (polling).
- **Usuarios del panel en BD**: `WEB_ADMIN_USER` / `WEB_ADMIN_PASSWORD` solo actúan como bootstrap inicial. No hay recuperación de contraseña por email; un admin puede restablecerla desde el panel. Los usuarios del panel no están vinculados a cuentas de Telegram (el autor de cambios se registra como `Panel web (<usuario>)`).
- **Sin CSRF token explícito**: se mitiga con `SameSite=Lax`; si se necesita más seguridad, añadir token CSRF en los formularios.
- **Cookie no `Secure` por defecto**: para desarrollo o HTTP. Actívala (`https_only=True`) cuando el panel esté detrás de HTTPS.
- **Autor del cambio en el panel web**: se registra como `Panel web (<usuario>)` sin ID de Telegram (el login web no está vinculado a Telegram).
- **`closed_at`**: se establece al pasar a `resuelto` o `cerrado` y se limpia si el ticket se reabre.
- **Mensajes del canal**: se actualizan al cambiar estado/prioridad/responsable; si el bot no tiene permiso de edición o el mensaje fue borrado, el cambio se guarda igualmente y solo se registra un aviso en los logs.
- **Fotos**: se descarga una copia JPEG a `data/uploads/`; si la descarga falla, se conserva el `file_id` y el panel indica que no hay copia local.
- **Contenedor como root**: el `Dockerfile` no crea usuario no-root para evitar problemas de permisos con el volumen `./data` montado desde el host. En producción se puede endurecer creando un usuario y ajustando permisos del directorio.
- **Sin tests automatizados**: este MVP no incluye suite de pruebas.
