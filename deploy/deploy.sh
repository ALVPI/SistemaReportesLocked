#!/usr/bin/env bash
# Despliegue automático de SistemaReportesLocked en Ubuntu + Nginx + Docker.
#
# Uso:
#   sudo bash deploy/deploy.sh --domain tickets.ejemplo.com --email admin@ejemplo.com
#   sudo bash deploy/deploy.sh --domain tickets.ejemplo.com --no-certbot
#   sudo bash deploy/deploy.sh --ip 203.0.113.10 --no-certbot
#
# Requisitos: Ubuntu 20.04/22.04/24.04 con acceso sudo/root e Internet.
# El script es idempotente: se puede volver a ejecutar para redeplegar.

set -euo pipefail

# ----------------------------- configuración ---------------------------------
DOMAIN=""
PUBLIC_IP=""
EMAIL=""
APP_PORT="${APP_PORT:-8000}"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${APP_DIR}/.env"
COMPOSE_FILE="${APP_DIR}/docker-compose.yml"
NGINX_SITE_NAME="sistema-reportes"
NGINX_TEMPLATE="${APP_DIR}/deploy/nginx-sistema-reportes.conf"
ENABLE_CERTBOT="yes"
SKIP_DOCKER_INSTALL="no"
SKIP_NGINX_INSTALL="no"

# --------------------------------- util --------------------------------------
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
log()  { echo -e "${BLUE}[deploy]${NC} $*"; }
ok()   { echo -e "${GREEN}[ok]${NC} $*"; }
warn() { echo -e "${YELLOW}[aviso]${NC} $*"; }
err()  { echo -e "${RED}[error]${NC} $*" >&2; }
die()  { err "$*"; exit 1; }

usage() {
  cat <<'USAGE'
Uso:
  sudo bash deploy/deploy.sh [opciones]

Opciones:
  --domain <dominio>      Dominio del panel (ej: tickets.ejemplo.com). Recomendado.
  --ip <ip>               IP pública si no hay dominio (configura Nginx con server_name _).
  --email <correo>        Correo para Let's Encrypt (requerido si se usa certbot).
  --port <puerto>         Puerto local de la app (por defecto: 8000).
  --app-dir <ruta>        Directorio del proyecto (por defecto: raíz del repo).
  --no-certbot            No instalar/ejecutar certbot (solo HTTP).
  --skip-docker-install   No instalar Docker si falta (falla si no está).
  --skip-nginx-install    No instalar Nginx si falta (falla si no está).
  -h, --help              Mostrar esta ayuda.

Ejemplos:
  sudo bash deploy/deploy.sh --domain tickets.midominio.com --email yo@midominio.com
  sudo bash deploy/deploy.sh --ip 203.0.113.10 --no-certbot
USAGE
}

need_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    die "Ejecuta este script como root: sudo bash deploy/deploy.sh ..."
  fi
}

have_cmd() { command -v "$1" >/dev/null 2>&1; }

# ------------------------------- argumentos ----------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --ip) PUBLIC_IP="${2:-}"; shift 2 ;;
    --email) EMAIL="${2:-}"; shift 2 ;;
    --port) APP_PORT="${2:-}"; shift 2 ;;
    --app-dir) APP_DIR="${2:-}"; shift 2 ;;
    --no-certbot) ENABLE_CERTBOT="no"; shift ;;
    --skip-docker-install) SKIP_DOCKER_INSTALL="yes"; shift ;;
    --skip-nginx-install) SKIP_NGINX_INSTALL="yes"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Opción desconocida: $1 (usa --help)" ;;
  esac
done

# ------------------------------- validación ----------------------------------
need_root

[[ -f "$COMPOSE_FILE" ]] || die "No se encontró docker-compose.yml en ${APP_DIR}. Ejecuta el script desde el repo."
[[ -f "$NGINX_TEMPLATE" ]] || die "No se encontró la plantilla Nginx en ${NGINX_TEMPLATE}."

if [[ -z "$DOMAIN" && -z "$PUBLIC_IP" ]]; then
  warn "No se indicó --domain ni --ip. Se usará server_name _ (catch-all)."
  warn "Para HTTPS con Let's Encrypt necesitas un dominio y --email."
  ENABLE_CERTBOT="no"
fi

SERVER_NAME="_"
if [[ -n "$DOMAIN" ]]; then
  SERVER_NAME="$DOMAIN"
elif [[ -n "$PUBLIC_IP" ]]; then
  SERVER_NAME="$PUBLIC_IP"
fi

if [[ "$ENABLE_CERTBOT" == "yes" && -z "$DOMAIN" ]]; then
  warn "Certbot requiere un dominio. Se desactiva certbot (usa --domain)."
  ENABLE_CERTBOT="no"
fi
if [[ "$ENABLE_CERTBOT" == "yes" && -z "$EMAIL" ]]; then
  die "Para certbot indica --email tu@correo.com (o usa --no-certbot)."
fi

log "Directorio de la app: ${APP_DIR}"
log "Puerto local de la app: ${APP_PORT}"
log "server_name Nginx: ${SERVER_NAME}"
log "Certbot: ${ENABLE_CERTBOT}"

# --------------------------- paquetes del sistema ----------------------------
export DEBIAN_FRONTEND=noninteractive
apt_update_once() {
  if [[ "${_APT_UPDATED:-no}" != "yes" ]]; then
    log "Actualizando índices de apt..."
    apt-get update -y
    _APT_UPDATED="yes"
  fi
}

install_pkg() {
  local pkg="$1"
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    apt_update_once
    log "Instalando paquete: ${pkg}"
    apt-get install -y "$pkg"
  else
    ok "Paquete ya instalado: ${pkg}"
  fi
}

install_pkg ca-certificates
install_pkg curl
install_pkg gnupg
install_pkg openssl

# --------------------------------- Docker ------------------------------------
install_docker() {
  if have_cmd docker; then
    ok "Docker ya está instalado: $(docker --version)"
    return
  fi
  [[ "$SKIP_DOCKER_INSTALL" == "yes" ]] && die "Docker no está instalado y se indicó --skip-docker-install."

  log "Instalando Docker (repositorio oficial)..."
  apt_update_once
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  if [[ ! -f /etc/apt/keyrings/docker.gpg ]]; then
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    chmod a+r /etc/apt/keyrings/docker.gpg
  fi
  local arch codename
  arch="$(dpkg --print-architecture)"
  codename="$(. /etc/os-release && echo "${VERSION_CODENAME}")"
  echo "deb [arch=${arch} signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu ${codename} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
  ok "Docker instalado."
}

install_docker

if ! docker compose version >/dev/null 2>&1; then
  if have_cmd docker-compose; then
    warn "Se encontró docker-compose (v1) pero no el plugin 'docker compose'. Se recomienda el plugin."
  else
    die "No se encontró 'docker compose'. Instala docker-compose-plugin."
  fi
fi

# ---------------------------------- .env -------------------------------------
if [[ ! -f "$ENV_FILE" ]]; then
  log "No existe .env: creando desde .env.example"
  cp "${APP_DIR}/.env.example" "$ENV_FILE"

  # Generar WEB_SECRET_KEY segura
  SECRET_KEY="$(openssl rand -hex 32)"
  if grep -q '^WEB_SECRET_KEY=' "$ENV_FILE"; then
    sed -i "s|^WEB_SECRET_KEY=.*|WEB_SECRET_KEY=${SECRET_KEY}|" "$ENV_FILE"
  else
    echo "WEB_SECRET_KEY=${SECRET_KEY}" >> "$ENV_FILE"
  fi

  # Alinear WEB_PORT con el puerto elegido
  if grep -q '^WEB_PORT=' "$ENV_FILE"; then
    sed -i "s|^WEB_PORT=.*|WEB_PORT=${APP_PORT}|" "$ENV_FILE"
  fi

  warn "Se creó ${ENV_FILE} con una WEB_SECRET_KEY generada."
  warn "IMPORTANTE: edita ${ENV_FILE} y configura BOT_TOKEN, INCIDENTS_CHANNEL_ID, ADMIN_IDS y las credenciales web antes de usarlo en producción."
  warn "El despliegue continuará, pero el bot NO funcionará hasta que pongas un BOT_TOKEN real."
else
  ok "Ya existe ${ENV_FILE} (no se modifica)."
  # Asegurar que WEB_SECRET_KEY no esté vacío
  if grep -q '^WEB_SECRET_KEY=\s*$' "$ENV_FILE" || ! grep -q '^WEB_SECRET_KEY=' "$ENV_FILE"; then
    SECRET_KEY="$(openssl rand -hex 32)"
    if grep -q '^WEB_SECRET_KEY=' "$ENV_FILE"; then
      sed -i "s|^WEB_SECRET_KEY=.*|WEB_SECRET_KEY=${SECRET_KEY}|" "$ENV_FILE"
    else
      echo "WEB_SECRET_KEY=${SECRET_KEY}" >> "$ENV_FILE"
    fi
    ok "WEB_SECRET_KEY estaba vacío: se generó una clave segura."
  fi
fi

# ----------------------------- docker compose --------------------------------
log "Construyendo y levantando contenedores (docker compose)..."
cd "$APP_DIR"

# Compatibilidad docker-compose v1
if docker compose version >/dev/null 2>&1; then
  DC=(docker compose)
else
  DC=(docker-compose)
fi

"${DC[@]}" -f "$COMPOSE_FILE" up -d --build
ok "Contenedores levantados."

"${DC[@]}" -f "$COMPOSE_FILE" ps || true

# ---------------------------------- Nginx ------------------------------------
install_nginx() {
  if have_cmd nginx; then
    ok "Nginx ya está instalado: $(nginx -v 2>&1)"
    return
  fi
  [[ "$SKIP_NGINX_INSTALL" == "yes" ]] && die "Nginx no está instalado y se indicó --skip-nginx-install."
  apt_update_once
  log "Instalando Nginx..."
  apt-get install -y nginx
  systemctl enable --now nginx
  ok "Nginx instalado."
}

install_nginx

log "Configurando sitio Nginx (${NGINX_SITE_NAME})..."
TMP_CONF="$(mktemp)"
sed -e "s|__DOMAIN__|${SERVER_NAME}|g" \
    -e "s|__APP_PORT__|${APP_PORT}|g" \
    "$NGINX_TEMPLATE" > "$TMP_CONF"

install -m 0644 "$TMP_CONF" "/etc/nginx/sites-available/${NGINX_SITE_NAME}"
rm -f "$TMP_CONF"

# Activar sitio
ln -sfn "/etc/nginx/sites-available/${NGINX_SITE_NAME}" "/etc/nginx/sites-enabled/${NGINX_SITE_NAME}"

# Desactivar default si existe (evita conflicto en puerto 80)
if [[ -L /etc/nginx/sites-enabled/default || -f /etc/nginx/sites-enabled/default ]]; then
  warn "Desactivando sitio por defecto de Nginx (/etc/nginx/sites-enabled/default)."
  rm -f /etc/nginx/sites-enabled/default
fi

log "Validando configuración Nginx..."
nginx -t
systemctl reload nginx
ok "Nginx configurado y recargado."

# --------------------------------- Certbot -----------------------------------
if [[ "$ENABLE_CERTBOT" == "yes" ]]; then
  log "Instalando Certbot (Let's Encrypt)..."
  install_pkg snapd
  systemctl enable --now snapd.socket || true
  if ! have_cmd snap; then
    warn "snap no disponible; intentando certbot por apt."
    install_pkg certbot
    install_pkg python3-certbot-nginx
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect || {
      warn "Certbot falló. Revisa DNS/firewall y vuelve a ejecutar: certbot --nginx -d ${DOMAIN}"
    }
  else
    snap install core >/dev/null 2>&1 || true
    snap refresh core >/dev/null 2>&1 || true
    snap install --classic certbot >/dev/null 2>&1 || true
    ln -sfn /snap/bin/certbot /usr/bin/certbot
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect || {
      warn "Certbot falló. Revisa que el DNS de ${DOMAIN} apunte a este servidor y que el puerto 80 esté abierto."
      warn "Puedes reintentar con: sudo certbot --nginx -d ${DOMAIN}"
    }
  fi
  systemctl reload nginx || true
  ok "Paso de certbot finalizado."
fi

# ----------------------------- firewall (UFW) --------------------------------
if have_cmd ufw; then
  if ufw status | grep -q "Status: active"; then
    log "UFW está activo: asegurando reglas para Nginx..."
    ufw allow 'Nginx Full' >/dev/null || true
    ufw delete allow "${APP_PORT}" >/dev/null 2>&1 || true
    ok "UFW: permitido 'Nginx Full'. (Se recomienda NO exponer el puerto ${APP_PORT} públicamente)."
  else
    warn "UFW no está activo. Si usas firewall, abre 80/443 y mantén ${APP_PORT} cerrado al exterior."
  fi
fi

# --------------------------------- resumen -----------------------------------
echo
echo -e "${GREEN}============================================================${NC}"
echo -e "${GREEN} Despliegue completado${NC}"
echo -e "${GREEN}============================================================${NC}"
echo " App dir:        ${APP_DIR}"
echo " Contenedores:   $("${DC[@]}" -f "$COMPOSE_FILE" ps --services 2>/dev/null | tr '\n' ' ')"
echo " Panel local:    http://127.0.0.1:${APP_PORT}"
if [[ -n "$DOMAIN" ]]; then
  if [[ "$ENABLE_CERTBOT" == "yes" ]]; then
    echo " Panel público:  https://${DOMAIN}"
  else
    echo " Panel público:  http://${DOMAIN}  (sin TLS; ejecuta certbot o usa --email)"
  fi
elif [[ -n "$PUBLIC_IP" ]]; then
  echo " Panel público:  http://${PUBLIC_IP}"
else
  echo " Panel público:  http://<IP_DEL_SERVIDOR>"
fi
echo
echo " Comandos útiles:"
echo "   cd ${APP_DIR} && ${DC[*]} ps"
echo "   cd ${APP_DIR} && ${DC[*]} logs -f bot"
echo "   cd ${APP_DIR} && ${DC[*]} logs -f web"
echo "   cd ${APP_DIR} && ${DC[*]} up -d --build   # redeploy"
echo
echo " IMPORTANTE:"
echo "   - Revisa/edita ${ENV_FILE} (BOT_TOKEN real, INCIDENTS_CHANNEL_ID, ADMIN_IDS, credenciales web)."
echo "   - El bot necesita un BOT_TOKEN real y ser admin del canal de incidencias."
echo "   - Para acceso multi-usuario: entra al panel como admin bootstrap y crea usuarios en 'Usuarios'."
echo "   - No expongas el puerto ${APP_PORT} directamente a Internet; usa Nginx (80/443)."
