"""설정 — 키는 .env 에만 (저장소에 올리지 않음). SecretStr 이라 print 해도 '**********'."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")
    openai_api_key: SecretStr | None = None

    def has_openai_key(self) -> bool:
        return self.openai_api_key is not None and self.openai_api_key.get_secret_value().strip() != ""


def get_settings() -> Settings:
    return Settings()


if __name__ == "__main__":
    print(f"OpenAI 키: {'설정됨' if get_settings().has_openai_key() else '없음 — .env 에 OPENAI_API_KEY=... 를 넣으세요'}")
