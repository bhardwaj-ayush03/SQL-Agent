from pydantic_settings import BaseSettings, SettingsConfigDict
import os
from dotenv import load_dotenv
load_dotenv()

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # --- LLM providers ---
    groq_api_key: str = os.getenv('GROQ_API_KEY')
    groq_model: str = "openai/gpt-oss-120b"

    nvidia_api_key: str
    nvidia_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"

    # --- Retry / correction ---
    max_sql_retries: int = 2

    # --- DuckDB ---
    duckdb_path: str = ":memory:"  

    # --- Embeddings ---
    semantic_retrieval: bool = True
    gemini_api_key: str = ""
    gemini_embedding_model: str = "gemini-embedding-2"

    # --- App ---
    app_env: str = "dev"


settings = Settings()