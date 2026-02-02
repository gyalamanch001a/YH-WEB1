import os
from typing import List
from pydantic import BaseModel


class Settings(BaseModel):
    app_version: str = "0.1.0"
    # Allow empty string to disable Mongo (treat default localhost as opt-in only if reachable)
    mongo_url: str = os.environ.get("MONGO_URL", "")
    db_name: str = os.environ.get("DB_NAME", "test_database")
    openai_api_key: str | None = os.environ.get("OPENAI_API_KEY") or os.environ.get("EMERGENT_LLM_KEY")
    openai_model: str = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    bing_api_key: str | None = os.environ.get("BING_API_KEY")
    cors_origins: List[str] = (
        [s.strip() for s in os.environ.get("CORS_ORIGINS", "*").split(",") if s.strip()] or ["*"]
    )
    # Scanner behavior
    scan_max_tickers: int = int(os.environ.get("SCAN_MAX_TICKERS", "1000"))
    scan_batch_size: int = int(os.environ.get("SCAN_BATCH_SIZE", "40"))


settings = Settings()
