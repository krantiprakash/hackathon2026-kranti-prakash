from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "ShopWave Support Agent"
    APP_ENV: str = "dev"
    LOG_LEVEL: str = "INFO"

    BASE_DIR: Path = Path(__file__).resolve().parent.parent
    DATA_DIR: Path = Field(default_factory=lambda: Path(__file__).resolve().parent.parent / "data")
    OUTPUT_DIR: Path = Field(default_factory=lambda: Path(__file__).resolve().parent.parent / "outputs")
    EXPERIMENTS_DIR: Path = Field(default_factory=lambda: Path(__file__).resolve().parent.parent / "outputs" / "experiments")

    DEFAULT_EXPERIMENT_NAME: str = "v1_baseline"

    ENABLE_LLM_DECISION: bool = True
    ENABLE_MOCK_FAILURES: bool = False

    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "llama-3.1-8b-instant"

    MAX_CONCURRENT_TICKETS: int = 5
    TOOL_TIMEOUT_SECONDS: int = 8
    TOOL_MAX_RETRIES: int = 2
    AGENT_MAX_REASONING_STEPS: int = 6


settings = Settings()


def ensure_directories() -> None:
    settings.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    settings.EXPERIMENTS_DIR.mkdir(parents=True, exist_ok=True)


def main() -> None:
    ensure_directories()

    print("\n=== CONFIG CHECK ===")
    print(f"APP_NAME: {settings.APP_NAME}")
    print(f"APP_ENV: {settings.APP_ENV}")
    print(f"BASE_DIR: {settings.BASE_DIR}")
    print(f"DATA_DIR: {settings.DATA_DIR}")
    print(f"OUTPUT_DIR: {settings.OUTPUT_DIR}")
    print(f"EXPERIMENTS_DIR: {settings.EXPERIMENTS_DIR}")
    print(f"GROQ_MODEL: {settings.GROQ_MODEL}")
    print(f"MAX_CONCURRENT_TICKETS: {settings.MAX_CONCURRENT_TICKETS}")
    print(f"TOOL_TIMEOUT_SECONDS: {settings.TOOL_TIMEOUT_SECONDS}")
    print(f"TOOL_MAX_RETRIES: {settings.TOOL_MAX_RETRIES}")
    print(f"AGENT_MAX_REASONING_STEPS: {settings.AGENT_MAX_REASONING_STEPS}")
    print(f"ENABLE_LLM_DECISION: {settings.ENABLE_LLM_DECISION}")
    print(f"ENABLE_MOCK_FAILURES: {settings.ENABLE_MOCK_FAILURES}")
    print(f"GROQ_API_KEY_SET: {bool(settings.GROQ_API_KEY)}")
    print("CONFIG STATUS: OK")


if __name__ == "__main__":
    main()