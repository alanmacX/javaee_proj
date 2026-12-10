from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from folio.config import RUNTIME_FIELDS, RuntimeOptions
from folio.routers.dependencies import RuntimeDep
from folio.services.provider import ModelListError, ProviderAuthenticationError, ProviderBusy

router = APIRouter(prefix="/api/settings")


class ProviderInput(RuntimeOptions):
    model_config = ConfigDict(strict=True)
    model: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str = Field(default="", max_length=2000)
    verify_api_key: bool = False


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
    except ProviderAuthenticationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ModelListError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.put("")
def save_settings(body: ProviderInput, runtime: RuntimeDep):
    if body.verify_api_key and body.api_key.strip():
        try:
            runtime.provider.list_models(body.base_url, body.api_key)
        except ProviderAuthenticationError as exc:
            raise HTTPException(422, f"{exc}；未保存新密钥") from exc
        except ModelListError:
            # Some compatible services do not implement model discovery.
            pass
    try:
        return runtime.provider.save(
            body.model,
            body.base_url,
            body.api_key,
            body.model_dump(include=RUNTIME_FIELDS, exclude_unset=True),
        )
    except ProviderBusy as exc:
        raise HTTPException(409, str(exc)) from exc
