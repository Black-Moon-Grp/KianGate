from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "KianGate"
    HOST: str = "0.0.0.0"
    PORT: int = 8080

    JWT_SECRET: str = "change-this-to-a-long-random-secret-in-production"
    JWT_EXPIRE_HOURS: int = 24
    DEFAULT_ADMIN_USER: str = "admin"
    DEFAULT_ADMIN_PASS: str = "admin123"

    PUBLIC_HOST: str = ""
    EXIT_PORT_START: int = 21000
    XRAY_BIN: str = "/usr/local/bin/xray"
    XRAY_ASSETS_DIR: str = "/usr/local/share/xray"
    DATA_DIR: str = "/var/lib/kiangate"
    XRAY_GRPC_ADDR: str = "127.0.0.1:10086"

    STATS_POLL_INTERVAL_SEC: int = 12
    GEOIP_URL: str = "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat"
    GEOSITE_URL: str = "https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat"
    GITHUB_REPO_URL: str = "https://github.com/Black-Moon-Grp/KianGate.git"

    @property
    def data_path(self) -> Path:
        return Path(self.DATA_DIR)

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{(self.data_path / 'kiangate.db').as_posix()}"

    @property
    def xray_config_path(self) -> Path:
        return self.data_path / "xray_server.json"

    @property
    def assets_path(self) -> Path:
        return Path(self.XRAY_ASSETS_DIR)


settings = Settings()
