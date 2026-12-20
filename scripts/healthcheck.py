"""Docker health probe respecting APP_PORT and the configured trusted Host."""

import os
import urllib.request

from dotenv import load_dotenv

from core.config import PROJECT_ROOT


def probe() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    port = int(os.getenv("APP_PORT", "8002"))
    hosts = [host.strip() for host in os.getenv("TRUSTED_HOSTS", "").split(",")]
    host = next((host for host in hosts if host), "localhost")
    if host == "*":
        host = "localhost"
    elif host.startswith("*."):
        host = "health" + host[1:]
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/health/ready", headers={"Host": host}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=4) as response:
        if response.status != 200:
            raise RuntimeError("Service is not ready")


if __name__ == "__main__":
    probe()
