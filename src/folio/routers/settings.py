from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from folio.routers.dependencies import RuntimeDep
from folio.services.provider import ModelListError, ProviderBusy

router = APIRouter(prefix="/api/settings")


class ProviderInput(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str = Field(default="", max_length=2000)


class ModelListInput(BaseModel):
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str = Field(default="", max_length=2000)


@router.get("")
def get_settings(runtime: RuntimeDep):
    return runtime.provider.public_settings()


@router.post("/models")
def list_models(body: ModelListInput, runtime: RuntimeDep):
    try:
        return runtime.provider.list_models(body.base_url, body.api_key)
    except ModelListError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.put("")
def save_settings(body: ProviderInput, runtime: RuntimeDep):
    try:
        return runtime.provider.save(body.model, body.base_url, body.api_key)
    except ProviderBusy as exc:
        raise HTTPException(409, str(exc)) from exc
