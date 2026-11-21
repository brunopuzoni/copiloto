from typing import Annotated

from fastapi import Depends, FastAPI

from copiloto.config import Settings, get_settings

app = FastAPI(title="Copiloto de Atendimento", version="0.1.0")


@app.get("/health")
def health(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    return {"status": "ok", "env": settings.app_env}
