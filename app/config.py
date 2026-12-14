from dotenv import load_dotenv
from pydantic_settings import BaseSettings

# Load .env into the environment, so Pydantic AI also finds ANTHROPIC_API_KEY.
load_dotenv(override=True)


class Settings(BaseSettings):
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str
    database_url: str
    classifier_model: str = "anthropic:claude-haiku-5-5"
    agent_model: str = "anthropic:claude-haiku-5-5"
    poll_interval_seconds: int = 120
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    healthcheck_url: str = ""

settings = Settings()