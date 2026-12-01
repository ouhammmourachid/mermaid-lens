from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import auth, items, users

app = FastAPI(title="Inventory API")
app.add_middleware(CORSMiddleware, allow_origins=["*"])

app.include_router(auth.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(items.router, prefix="/api")


@app.get("/health")
def health():
    return {"status": "ok"}
