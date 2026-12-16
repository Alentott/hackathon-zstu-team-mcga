"""Single-process, atomically replaced model configuration. Never persist a raw key."""
import hashlib
import json
import os
import re
import secrets
import sys
from contextlib import contextmanager
from dataclasses import replace
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from app.errors import ApiError
from app.services.model_execution import available

AUTO_STORE = object()
SERVICE = "TraceReview.AIStore"
FIELDS = {
    "enabled": "generation_enabled", "base_url": "model_base_url",
    "fast_model_id": "fast_model_id", "reasoning_model_id": "reasoning_model_id",
    "review_model_id": "review_model_id", "review_enabled": "review_enabled",
    "session_daily_limit": "session_daily_limit", "global_daily_limit": "global_daily_limit",
    "max_tokens_per_request": "max_tokens_per_request",
}


def system_store():
    """Explicit native backends only, never a plaintext fallback plugin."""
    try:
        if sys.platform == "darwin":
            from keyring.backends.macOS import Keyring
        elif sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Keyring
        else:
            from keyring.backends.SecretService import Keyring
        return Keyring()
    except (ImportError, RuntimeError, OSError):
        return None


def provider_label(settings):
    if settings.app_mode == "public":
        return "AI Store"
    return "AI Store · " + (urlsplit(settings.model_base_url).hostname or "")


def _account(base, binding):
    return hashlib.sha256(f"{base}\0{binding}".encode()).hexdigest()


def _validate(values):
    for name, value in values.items():
        if name not in FIELDS:
            raise ValueError("Invalid setting")
        if name.endswith("_id"):
            if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", value)
                    or value.lower().startswith("sk-") or "//" in value or ".." in value):
                raise ValueError("Invalid model")
        elif name == "base_url":
            if (not isinstance(value, str) or len(value) > 512 or not value.startswith("https://")
                    or any(c in value for c in "?#\\@") or not value.isascii()):
                raise ValueError("Invalid base")
        elif name.endswith("enabled"):
            if type(value) is not bool:
                raise ValueError("Invalid switch")
        elif type(value) is not int or not 1 <= value <= (2800 if name == "max_tokens_per_request" else 10**8):
            raise ValueError("Invalid limit")


class ModelConfig:
    def __init__(self, state, store=AUTO_STORE, transport=None):
        self.state = state
        self.transport = transport
        self.lock = RLock()
        self.store = store
        self.loaded = False
        self.leases = {}
        self.status = "unconfigured"
        self.storage = "none"
        self.preferences = {}
        self.binding = None
        self.bound_endpoint = None
        self.probes = []
        self.nonce = secrets.token_bytes(32)
        self.defaults = s = state.settings
        self.local = s.app_mode in ("local", "desktop")
        self.path = s.data_dir / "models.json"
        self.readonly = {name for name, attr in FIELDS.items() if os.getenv(attr.upper(), "").strip()}
        if os.getenv("MODEL_ID", "").strip():
            self.readonly.add("fast_model_id")
        if s.model_api_key:
            # An environment key is only intended for the environment's endpoint.
            self.readonly.update(("api_key", "base_url"))

    def load(self):
        with self.lock:
            if self.loaded or self.defaults.app_mode == "test":
                return
            s = self.defaults
            if self.local:
                if self.store is AUTO_STORE:
                    self.store = system_store()
                if self.path.is_file():
                    try:
                        saved = json.loads(self.path.read_text("utf-8"))
                        prefs = saved["preferences"]
                        _validate(prefs)
                        updated = replace(s, **{FIELDS[k]: v for k, v in prefs.items() if k not in self.readonly})
                        self.preferences = prefs
                        s = updated
                        if saved.get("binding"):
                            self.bound_endpoint = saved["endpoint"]
                            self.binding = saved.get("binding")
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        self.status = "failed"
            if s.model_api_key:
                self.storage = "environment"
            elif self.binding and self.bound_endpoint == s.model_base_url:
                try:
                    if not self.store:
                        raise RuntimeError("No system store")
                    secret = self.store.get_password(SERVICE, _account(s.model_base_url, self.binding))
                    if secret:
                        s = replace(s, model_api_key=secret)
                        self.storage = "system"
                    else:
                        self.status = "failed"
                except Exception:
                    self.status = "failed"
            self._swap(s, self._new_gateway(s))
            self.loaded = True

    def _new_gateway(self, settings):
        if not settings.model_api_key:
            return None
        from app.providers.platform import PlatformGateway

        return PlatformGateway(settings.model_base_url, settings.model_api_key, transport=self.transport)

    def _swap(self, settings, gateway):
        previous = self.state.gateway
        self.state.settings, self.state.gateway = settings, gateway
        self.nonce = secrets.token_bytes(32)
        if gateway:
            self.status = "saved"
        elif self.status != "failed":
            self.status = "unconfigured"
        if previous is not None and previous is not gateway:
            previous.revoked = True
            if previous not in self.leases:
                previous.close()

    @contextmanager
    def lease(self):
        with self.lock:
            settings, gateway = self.state.settings, self.state.gateway
            nonce = self.nonce
            if gateway:
                self.leases[gateway] = self.leases.get(gateway, 0) + 1
        try:
            yield settings, gateway, nonce
        finally:
            with self.lock:
                if gateway:
                    self.leases[gateway] -= 1
                    if not self.leases[gateway]:
                        del self.leases[gateway]
                        if getattr(gateway, "revoked", False):
                            gateway.close()

    def close(self):
        with self.lock:
            if self.defaults.app_mode != "test" and self.state.gateway:
                self.state.gateway.close()
                self.state.gateway = None
                self.loaded = False

    def describe(self):
        from app.services.meter import aggregate

        with self.lock:
            s = self.state.settings
            return {
                **{name: getattr(s, attr) for name, attr in FIELDS.items()},
                "configured": bool(s.model_api_key and s.fast_model_id and s.reasoning_model_id),
                "has_key": bool(s.model_api_key), "readonly_fields": sorted(self.readonly),
                "key_storage": self.storage, "status": self.status,
                "generation_available": available(s, self.state.gateway),
                "usage": aggregate(self.probes),
            }

    def _persist(self, prefs, endpoint, binding):
        temp = self.path.with_name(f".models-{uuid4().hex}.tmp")
        try:
            with temp.open("x", encoding="utf-8") as f:
                json.dump({"preferences": prefs, "endpoint": endpoint, "binding": binding}, f)
                f.flush()
                os.fsync(f.fileno())
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    def update(self, changes, *, delete=False):
        with self.lock:
            if self.readonly.intersection(changes) or (delete and "api_key" in self.readonly):
                raise ApiError(403, "ENV_OVERRIDE", "环境变量覆盖的配置不可编辑")
            current = self.state.settings
            secret = changes.pop("api_key", None)
            if secret is not None and not re.fullmatch(r"[!-~]{1,4096}", secret):
                raise ApiError(422, "INVALID_KEY", "密钥格式无效")
            try:
                _validate(changes)
                updated = replace(current, **{FIELDS[k]: v for k, v in changes.items()},
                                  model_api_key="" if delete else (secret or current.model_api_key))
            except (ValueError, TypeError):
                raise ApiError(422, "INVALID_SETTINGS", "请检查 HTTPS 地址、模型 ID 和额度") from None
            if current.model_api_key and updated.model_base_url != current.model_base_url and not secret:
                raise ApiError(422, "REBIND_REQUIRED", "更换地址时必须重新输入密钥")
            if "base_url" in changes:
                changes["base_url"] = updated.model_base_url
            prefs = self.preferences | changes
            for key in (current.model_api_key, updated.model_api_key):
                if key and any(key in value for value in prefs.values() if isinstance(value, str)):
                    raise ApiError(422, "INVALID_SETTINGS", "密钥只能填写在密钥输入框中")
            binding, storage = self.binding, self.storage
            if binding and not self.store and (delete or secret):
                raise ApiError(503, "SAVE_FAILED", "系统凭据库不可用，原配置未改变")
            gateway = self._new_gateway(updated)
            if delete:
                binding, storage = None, "none"
            elif secret:
                binding, storage = None, "memory"
                if self.store:
                    candidate = uuid4().hex
                    try:
                        self.store.set_password(SERVICE, _account(updated.model_base_url, candidate), secret)
                        binding, storage = candidate, "system"
                    except Exception:
                        # Only the first binding may fall back to explicitly labelled
                        # memory. A failed rotation must preserve the previous key.
                        if self.binding:
                            gateway.close()
                            raise ApiError(503, "SAVE_FAILED", "系统凭据库不可用，原配置未改变") from None
            endpoint = self.bound_endpoint if binding and binding == self.binding else updated.model_base_url
            try:
                self._persist(prefs, endpoint, binding)
                if self.binding and binding != self.binding and self.store:
                    try:
                        self.store.delete_password(SERVICE, _account(self.bound_endpoint, self.binding))
                    except Exception:
                        self._persist(self.preferences, self.bound_endpoint, self.binding)
                        raise
            except Exception:
                if gateway:
                    gateway.close()
                if binding and binding != self.binding and self.store:
                    try:
                        self.store.delete_password(SERVICE, _account(updated.model_base_url, binding))
                    except Exception:
                        pass
                raise ApiError(503, "SAVE_FAILED", "未能保存配置，请检查本机凭据库和数据目录") from None
            self.preferences, self.binding, self.storage = prefs, binding, storage
            self.bound_endpoint = endpoint if binding else None
            self.status = "unconfigured"
            self._swap(updated, gateway)
            return self.describe()
