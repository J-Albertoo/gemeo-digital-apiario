"""Configuração do gêmeo (variáveis de ambiente com valores padrão sensatos)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env(name, default):
    v = os.environ.get(name)
    return default if v in (None, "") else v


@dataclass
class Settings:
    apiary: str = field(default_factory=lambda: _env("APIARY_ID", "apiario-demo"))
    mqtt_host: str = field(default_factory=lambda: _env("MQTT_HOST", "localhost"))
    mqtt_port: int = field(default_factory=lambda: int(_env("MQTT_PORT", 1883)))
    mqtt_user: str | None = field(default_factory=lambda: os.environ.get("MQTT_USER"))
    mqtt_pass: str | None = field(default_factory=lambda: os.environ.get("MQTT_PASS"))
    topic_root: str = field(default_factory=lambda: _env("TOPIC_ROOT", "apiario/v1"))
    db_path: Path = field(default_factory=lambda: Path(_env("TWIN_DB", ROOT / "data" / "twin.db")))
    model_path: Path = field(default_factory=lambda: Path(_env("MODEL_PATH", ROOT / "models" / "artifacts" / "model.joblib")))
    http_host: str = field(default_factory=lambda: _env("HTTP_HOST", "0.0.0.0"))
    http_port: int = field(default_factory=lambda: int(_env("HTTP_PORT", 8000)))
    # clima real (Open-Meteo) quando não há simulador de mundo publicando o clima
    lat: float = field(default_factory=lambda: float(_env("APIARY_LAT", -15.79)))
    lon: float = field(default_factory=lambda: float(_env("APIARY_LON", -47.88)))
    default_tare_kg: float = field(default_factory=lambda: float(_env("DEFAULT_TARE_KG", 24.0)))
    buffer_days: float = 12.0
    lab_mode: bool = field(default_factory=lambda: _env("LAB_MODE", "1") == "1")

    @property
    def prefix(self) -> str:
        return f"{self.topic_root}/{self.apiary}"


settings = Settings()
