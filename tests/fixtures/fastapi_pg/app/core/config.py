from pydantic import BaseModel


class Settings(BaseModel):
    database_url: str = "postgresql+asyncpg://inventory:inventory@localhost:5432/inventory"
    jwt_secret: str = "change-me"
    webhook_url: str = "https://hooks.example.com/stock"


settings = Settings()
