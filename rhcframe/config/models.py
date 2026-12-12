"""Configuration schema (section 6.3). Unknown keys are errors everywhere."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, SecretStr, field_validator, model_validator

Access = Literal["public", "optional", "authenticated", "admin"]
Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]

ID_PATTERN = r"^[a-z][a-z0-9_.-]{0,99}$"


def _upper_methods(value: Any) -> Any:
    if isinstance(value, str):
        value = [value]
    if isinstance(value, (list, tuple)):
        return tuple(v.upper() if isinstance(v, str) else v for v in value)
    return value


class RHCConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    id: str = Field(pattern=ID_PATTERN)
    location: Path
    class_name: str | None = Field(None, alias="class")
    methods: tuple[Method, ...] | None = None
    access: Access | None = None
    enabled: bool = True
    timeout_seconds: float = Field(30, ge=0.1, le=55)
    description: str | None = None
    settings: dict[str, Any] = {}
    source_file: Path | None = Field(None, exclude=True)  # set by the loader, never by YAML

    _normalise_methods = field_validator("methods", mode="before")(_upper_methods)

    @field_validator("methods")
    @classmethod
    def _non_empty(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if value is not None and not value:
            raise ValueError("methods must list at least one method")
        return value


class ModuleDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access: Access | None = None
    methods: tuple[Method, ...] | None = None
    timeout_seconds: float | None = Field(None, ge=0.1, le=55)
    enabled: bool | None = None

    _normalise_methods = field_validator("methods", mode="before")(_upper_methods)


class ModuleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    defaults: ModuleDefaults = ModuleDefaults()
    rhcs: list[RHCConfig]


class StoreConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    type: Literal["memory", "sqlite"] | None = None
    class_path: str | None = Field(None, alias="class")  # "pkg.mod:Class"; exactly one of type/class
    settings: dict[str, Any] = {}

    @model_validator(mode="after")
    def _exactly_one(self) -> "StoreConfig":
        if (self.type is None) == (self.class_path is None):
            raise ValueError("exactly one of 'type' or 'class' must be set")
        return self


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    environment: Literal["production", "dev", "test"] = "production"
    base_url: str
    handler_root: Path = Path("handlers")
    reload_also: list[Path] = []
    home_rhc: str
    dispatch_prefix: str = "/rhc"
    templates_dir: Path = Path("templates")
    static_dir: Path = Path("static")
    data_dir: Path = Path("var")
    hot_reload: Literal["watch", "manual", "off"] = "watch"
    services: str | None = None
    max_body_bytes: int = Field(1_048_576, ge=1)

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not (value.startswith("https://") or value.startswith("http://")):
            raise ValueError("base_url must start with https:// (or http:// outside production)")
        return value

    @field_validator("dispatch_prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        value = value.rstrip("/")
        if not value.startswith("/") or len(value) < 2:
            raise ValueError("dispatch_prefix must start with '/' and name a path, e.g. /rhc")
        return value

    @field_validator("services")
    @classmethod
    def _services_ref(cls, value: str | None) -> str | None:
        if value is not None and value.count(":") != 1:
            raise ValueError("services must be 'module:function'")
        return value

    @model_validator(mode="after")
    def _https_in_production(self) -> "AppConfig":
        if self.environment == "production" and not self.base_url.startswith("https://"):
            raise ValueError("in production, app.base_url must start with https://")
        return self

    @property
    def is_dev_like(self) -> bool:
        return self.environment in ("dev", "test")

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    store: StoreConfig = StoreConfig(type="sqlite")
    cookie_name: str = Field("rhc_sid", pattern=r"^[A-Za-z0-9_\-]{1,64}$")
    secret_key: SecretStr
    idle_timeout_minutes: int = Field(30, ge=1)
    absolute_timeout_hours: int = Field(12, ge=1)

    @field_validator("secret_key")
    @classmethod
    def _secret_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("session.secret_key must be at least 32 characters")
        return value


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")
    class_path: str = Field(alias="class")
    settings: dict[str, Any] = {}


class AuthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_access: Literal["authenticated", "admin"] = "authenticated"
    admins: list[str] = []
    admin_providers: list[str] = ["google"]
    max_pending_requests: int = Field(200, ge=1)
    access_store: StoreConfig = StoreConfig(type="sqlite")
    providers: list[ProviderConfig]

    @field_validator("admins")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [v.strip().lower() for v in value]

    @model_validator(mode="after")
    def _providers(self) -> "AuthConfig":
        ids = [p.id for p in self.providers]
        if len(ids) != len(set(ids)):
            raise ValueError("auth.providers ids must be unique")
        unknown = [p for p in self.admin_providers if p not in ids]
        if unknown:
            raise ValueError(f"auth.admin_providers names providers that are not configured: {unknown}")
        return self


class FrameworkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: AppConfig
    include: list[str] = []
    middleware: list[str] = []
    session: SessionConfig
    auth: AuthConfig
    rhcs: list[RHCConfig] = []  # filled from the included files

    _config_path: Path | None = PrivateAttr(None)
    _module_files: tuple[Path, ...] = PrivateAttr(())

    @property
    def config_path(self) -> Path:
        assert self._config_path is not None
        return self._config_path

    @property
    def app_root(self) -> Path:
        return self.config_path.parent

    @property
    def module_files(self) -> tuple[Path, ...]:
        return self._module_files

    def resolve_path(self, path: Path) -> Path:
        return path if path.is_absolute() else (self.app_root / path)
