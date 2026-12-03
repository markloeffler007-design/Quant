"""Database connection settings shared by the Quant commands."""

import os
from pathlib import Path
from urllib.parse import quote

from dotenv import dotenv_values


def get_database_url() -> str:
    settings = {**dotenv_values(Path(__file__).with_name(".env")), **os.environ}
    if settings.get("DATABASE_URL"):
        return settings["DATABASE_URL"]
    port = settings.get("POSTGRES_PORT") or "5432"
    password = quote(settings.get("POSTGRES_PASSWORD") or "quant", safe="")
    return f"postgresql://quant:{password}@127.0.0.1:{port}/quant"
