from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"

    max_iterations: int = 3
    sandbox_mode: str = "docker"
    sandbox_image: str = "cadloop-sandbox"
    sandbox_timeout_sec: int = 30

    artifacts_dir: Path = ROOT_DIR / "artifacts"

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()