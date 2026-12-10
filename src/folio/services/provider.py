import json
import logging
import os
import tempfile
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from folio.config import RUNTIME_FIELDS, RuntimeOptions, Settings, runtime_limits
from folio.store import Store


class ProviderBusy(Exception):
    pass


class ModelListError(Exception):
    pass


class ProviderAuthenticationError(ModelListError):
    pass


_MAX_MODEL_LIST_BYTES = 4 * 1024 * 1024


def _origin(url: str):
    try:
        parsed = urlsplit(url)
        default_port = {"http": 80, "https": 443}.get(parsed.scheme)
        port = parsed.port
        if port == 0:
            return None
        if default_port and parsed.hostname:
            return parsed.scheme, parsed.hostname, default_port if port is None else port
    except ValueError:
        pass
    return None


def _validate_api_key(api_key: str) -> str:
    cleaned = api_key.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise ValueError("API Key 包含非法控制字符")
    return cleaned


def _base_url(url: str) -> str:
    url = url.strip()
    origin = _origin(url)
    if (
        origin is None
        or any(char.isspace() or ord(char) < 32 for char in url)
        or any(char in url for char in "?#\\")
        or urlsplit(url).username is not None
    ):
        raise ValueError("接口地址格式不正确")
    scheme, host, _ = origin
    if scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("远程接口需使用 HTTPS，仅本地接口支持 HTTP")
    return url.rstrip("/")


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (
            _origin(newurl) != _origin(req.full_url)
            or any(char.isspace() or ord(char) < 32 for char in newurl)
            or "\\" in newurl
            or urlsplit(newurl).username is not None
        ):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_model_list_opener = urllib.request.OpenerDirector()
for _handler in (
    urllib.request.HTTPHandler(),
    urllib.request.HTTPSHandler(),
    _SameOriginRedirects(),
    urllib.request.HTTPErrorProcessor(),
    urllib.request.HTTPDefaultErrorHandler(),
):
    _model_list_opener.add_handler(_handler)
_CONNECTION_FIELDS = {"model", "base_url", "api_key"}


def _runtime_values(settings: Settings, changes: dict) -> dict:
    values = settings.model_dump(include=RUNTIME_FIELDS)
    values.update({key: changes[key] for key in RUNTIME_FIELDS & changes.keys()})
    return RuntimeOptions.model_validate(values).model_dump()


class ProviderSettings:
    def __init__(self, settings: Settings, store: Store, *, injected_model: bool):
        self._store = store
        self._file = store.root / "provider.json"
        self._injected_model = injected_model
        self._lock = Lock()
        self._settings = settings
        with self._lock:
            if self._file.exists():
                saved = json.loads(self._file.read_text(encoding="utf-8"))
                overrides = _runtime_values(settings, saved)
                if not injected_model:
                    overrides.update({key: saved[key] for key in _CONNECTION_FIELDS & saved.keys()})
                self._settings = settings.model_copy(update=overrides)

    def snapshot(self) -> Settings:
        with self._lock:
            return self._settings

    @contextmanager
    def task_snapshot(self) -> Iterator[Settings]:
        # Keep the active-task check in save synchronized with task creation.
        with self._lock:
            yield self._settings

    def public_settings(self) -> dict:
        return self._public(self.snapshot())

    def _public(self, settings: Settings) -> dict:
        return {
            "model": settings.model,
            "base_url": settings.base_url,
            "configured": bool(settings.api_key or self._injected_model),
            **settings.model_dump(include=RUNTIME_FIELDS),
            "runtime_defaults": RuntimeOptions().model_dump(),
            "runtime_limits": runtime_limits(),
        }

    def save(
        self, model: str, base_url: str, api_key: str, runtime_options: dict | None = None
    ) -> dict:
        base_url = _base_url(base_url)
        api_key = _validate_api_key(api_key)
        model = model.strip()
        if not model:
            raise ValueError("请填写模型标识")
        with self._lock:
            if self._store.has_active_tasks():
                raise ProviderBusy("当前有任务正在运行，请稍后再修改模型配置")
            saved = {
                "model": model,
                "base_url": base_url,
                "api_key": _request_key(self._settings, base_url, api_key),
                **_runtime_values(self._settings, runtime_options or {}),
            }
            fd, name = tempfile.mkstemp(dir=self._file.parent, prefix=".provider-", suffix=".tmp")
            temp = Path(name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(saved, file)
                temp.replace(self._file)
            finally:
                temp.unlink(missing_ok=True)
            self._settings = self._settings.model_copy(update=saved)
            logging.getLogger("folio").setLevel(self._settings.log_level)
            return self._public(self._settings)

    def list_models(self, base_url: str, api_key: str) -> dict:
        base_url = _base_url(base_url)
        api_key = _request_key(self.snapshot(), base_url, _validate_api_key(api_key))
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = urllib.request.Request(f"{base_url}/models", headers=headers)
        try:
            with _model_list_opener.open(request, timeout=15) as response:
                raw = response.read(_MAX_MODEL_LIST_BYTES + 1)
                if len(raw) > _MAX_MODEL_LIST_BYTES:
                    raise ModelListError("模型服务返回的列表数据过大")
                payload = json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                raise ProviderAuthenticationError(
                    "模型服务拒绝了 API Key，请检查密钥和接口地址"
                ) from exc
            if exc.code == 404:
                raise ModelListError("模型列表接口不存在，请填写服务商 API 根地址") from exc
            raise ModelListError(f"模型服务请求失败（HTTP {exc.code}）") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ModelListError("无法连接模型服务，请检查接口地址或网络") from exc
        except ValueError as exc:
            raise ModelListError("模型服务返回的数据格式不正确") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ModelListError("模型服务返回的数据格式不正确")
        models = []
        for item in payload["data"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                model_id = item["id"].strip()
                if model_id not in models:
                    models.append(model_id)
        return {"models": models}


def _request_key(settings: Settings, base_url: str, api_key: str) -> str:
    return api_key.strip() or (
        settings.api_key if _origin(base_url) == _origin(settings.base_url) else ""
    )
