"""Configuración de la aplicación cargada desde variables de entorno (.env)."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CATEGORIES = "tecnica,contenido,usuario,otra"
DEFAULT_WEB_PASSWORD = "cambia-esta-contrasena"
DEFAULT_WEB_SECRET = "cambia-esta-clave-secreta"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Bot de Telegram
    bot_token: str = ""
    incidents_channel_id: str = ""
    admin_ids: str = ""

    # Panel web
    web_admin_user: str = "admin"
    web_admin_password: str = DEFAULT_WEB_PASSWORD
    web_secret_key: str = DEFAULT_WEB_SECRET

    # Persistencia
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    upload_dir: str = "./data/uploads"

    # Enlaces públicos (opcional, p. ej. https://incidencias.example.com)
    base_url: str = ""

    # Categorías configurables separadas por comas
    categories: str = DEFAULT_CATEGORIES

    @property
    def admin_id_list(self) -> list[int]:
        ids: list[int] = []
        for raw in self.admin_ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                ids.append(int(raw))
            except ValueError:
                continue
        return ids

    @property
    def admin_id_set(self) -> set[int]:
        return set(self.admin_id_list)

    @property
    def channel_id(self) -> int | None:
        raw = (self.incidents_channel_id or "").strip()
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    @property
    def category_list(self) -> list[str]:
        items = [c.strip().lower() for c in (self.categories or "").split(",") if c.strip()]
        if not items:
            items = [c.strip() for c in DEFAULT_CATEGORIES.split(",")]
        # eliminar duplicados conservando el orden
        seen: list[str] = []
        for item in items:
            if item not in seen:
                seen.append(item)
        return seen

    @property
    def upload_path(self) -> Path:
        return Path(self.upload_dir)

    @property
    def public_url(self) -> str:
        return self.base_url.rstrip("/")


settings = Settings()
