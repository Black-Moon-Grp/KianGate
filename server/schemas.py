from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=6, max_length=128)


class BulkImportRequest(BaseModel):
    links_text: Optional[str] = None
    subscription_url: Optional[str] = None


class BulkImportResponse(BaseModel):
    imported: int
    skipped_duplicates: int
    errors: list[str]


class ExitConfigResponse(BaseModel):
    id: int
    name: str
    protocol: str
    address: str
    port: int
    exit_port: int
    enabled: bool
    is_alive: bool
    latency_ms: Optional[float] = None
    last_error: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ClientCreate(BaseModel):
    username: str = Field(..., min_length=2, max_length=48, pattern=r"^[a-zA-Z0-9_.-]+$")
    quota_mb: float = Field(default=0.0, ge=0.0)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)
    enabled: bool = True


class ClientUpdate(BaseModel):
    quota_mb: Optional[float] = Field(default=None, ge=0.0)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)
    clear_expiration: bool = False
    enabled: Optional[bool] = None
    reset_traffic: bool = False


class ClientResponse(BaseModel):
    id: int
    username: str
    email: str
    enabled: bool
    revoked_reason: Optional[str] = None
    quota_bytes: int
    upload_bytes: int
    download_bytes: int
    total_used_bytes: int
    expires_at: Optional[datetime] = None
    created_at: datetime
    client_token: Optional[str] = None  # Returned only once on create/regenerate

    model_config = {"from_attributes": True}


class ClientPortalAuthRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    device_id: str = Field(default="default", min_length=1, max_length=128)


class ClientSessionRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    session_id: str = Field(..., min_length=8, max_length=128)


class SettingsUpdate(BaseModel):
    public_host: Optional[str] = Field(default=None, max_length=255)
