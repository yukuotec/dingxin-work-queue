"""
JWT Token Client

Polls the token server for JWT token updates.
Use this on all machines that need to share tokens.

Usage:
    from token_client import TokenClient, get_token, register_token

    # Initialize client
    client = TokenClient(server_url="http://192.168.1.100:8555")

    # Get current token (with local caching)
    token = client.get_token()

    # Register a new token (when your app refreshes)
    client.register_token(jwt_token, device_id="my-machine")

    # Or use module-level helpers (must init first)
    init_token_client("http://192.168.1.100:8555")
    token = get_token()
"""

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Any, Callable

import requests

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Default configuration
DEFAULT_POLL_INTERVAL_SECONDS = 300  # 5 minutes
DEFAULT_CACHE_FILE = Path("token_cache.json")


# ==================== Token Client ====================

class TokenClient:
    """Client for polling JWT tokens from a remote server."""

    def __init__(
        self,
        server_url: str,
        poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
        cache_file: Path = DEFAULT_CACHE_FILE,
    ):
        """
        Initialize the token client.

        Args:
            server_url: URL of the token server (e.g., "http://192.168.1.100:8555")
            poll_interval: How often to poll for updates (seconds)
            cache_file: Local file to cache tokens
        """
        self.server_url = server_url.rstrip("/")
        self.poll_interval = poll_interval
        self.cache_file = cache_file

        self._local_token: Optional[Dict[str, Any]] = None
        self._last_sync: Optional[datetime] = None
        self._lock = threading.Lock()
        self._stop_polling = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._callbacks: list[Callable[[Optional[Dict]], None]] = []

        # Load cached token
        self._load_cache()

        # Start background polling
        self.start_polling()

    def _load_cache(self) -> None:
        """Load token from local cache."""
        if self.cache_file.exists():
            try:
                data = json.loads(self.cache_file.read_text())
                self._local_token = data.get("token")
                self._last_sync = (
                    datetime.fromisoformat(data["last_sync"])
                    if data.get("last_sync") else None
                )
                logger.info(f"Loaded cached token (updated: {self._last_sync})")
            except Exception as e:
                logger.warning(f"Failed to load cache: {e}")

    def _save_cache(self) -> None:
        """Save token to local cache."""
        data = {
            "token": self._local_token,
            "last_sync": self._last_sync.isoformat() if self._last_sync else None,
        }
        self.cache_file.write_text(json.dumps(data, indent=2))

    def _fetch_token(self) -> Optional[Dict[str, Any]]:
        """Fetch token from server."""
        try:
            response = requests.get(f"{self.server_url}/tokens", timeout=10)
            response.raise_for_status()
            data = response.json()

            if data.get("status") == "ok" and data.get("token"):
                return data["token"]
            return None
        except requests.RequestException as e:
            logger.warning(f"Failed to fetch token: {e}")
            return None

    def _poll_once(self) -> bool:
        """Poll server once. Returns True if token was updated."""
        remote_token = self._fetch_token()

        with self._lock:
            # Check if token changed
            remote_jwt = remote_token.get("jwt_token") if remote_token else None
            local_jwt = self._local_token.get("jwt_token") if self._local_token else None

            if remote_jwt and remote_jwt != local_jwt:
                logger.info("Token updated from server")
                self._local_token = remote_token
                self._last_sync = datetime.now()
                self._save_cache()

                # Notify callbacks
                for callback in self._callbacks:
                    try:
                        callback(self._local_token)
                    except Exception as e:
                        logger.error(f"Callback error: {e}")

                return True

            return False

    def _poll_loop(self) -> None:
        """Background polling loop."""
        logger.info(f"Started polling {self.server_url} every {self.poll_interval}s")
        while not self._stop_polling.is_set():
            try:
                self._poll_once()
            except Exception as e:
                logger.error(f"Polling error: {e}")

            # Wait for next poll
            self._stop_polling.wait(self.poll_interval)

    def start_polling(self) -> None:
        """Start background polling thread."""
        if self._poll_thread and self._poll_thread.is_alive():
            return

        self._stop_polling.clear()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    def stop_polling(self) -> None:
        """Stop background polling thread."""
        self._stop_polling.set()
        if self._poll_thread:
            self._poll_thread.join(timeout=5)

    def get_token(self) -> Optional[Dict[str, Any]]:
        """
        Get the current JWT token.

        Returns the locally cached token immediately.
        The background thread keeps it synced with the server.

        Returns:
            Token dict with keys: jwt_token, device_id, expires_at, etc.
            None if no token available.
        """
        with self._lock:
            return self._local_token.copy() if self._local_token else None

    def get_jwt_token(self) -> Optional[str]:
        """Get just the JWT token string."""
        token = self.get_token()
        return token.get("jwt_token") if token else None

    def register_token(
        self,
        jwt_token: str,
        device_id: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> bool:
        """
        Register a new token with the server.

        Use this when your application refreshes its JWT token.

        Args:
            jwt_token: The JWT token string
            device_id: Optional device identifier
            expires_at: Optional ISO format expiry time

        Returns:
            True if registration succeeded
        """
        try:
            payload = {
                "jwt_token": jwt_token,
                "device_id": device_id,
                "expires_at": expires_at,
                "source": _get_hostname(),
            }

            response = requests.post(
                f"{self.server_url}/tokens",
                json=payload,
                timeout=10,
            )
            response.raise_for_status()

            logger.info("Token registered successfully")

            # Update local cache immediately
            with self._lock:
                self._local_token = payload
                self._last_sync = datetime.now()
                self._save_cache()

            return True

        except requests.RequestException as e:
            logger.error(f"Failed to register token: {e}")
            return False

    def on_token_update(self, callback: Callable[[Optional[Dict]], None]) -> None:
        """
        Register a callback for token updates.

        Callback is called when a new token is received from the server.
        """
        self._callbacks.append(callback)

    def health_check(self) -> Optional[Dict[str, Any]]:
        """Check server health. Returns None if unreachable."""
        try:
            response = requests.get(f"{self.server_url}/health", timeout=5)
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            return None


# ==================== Module-level Helpers ====================

_default_client: Optional[TokenClient] = None


def init_token_client(
    server_url: str,
    poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
) -> TokenClient:
    """
    Initialize the default token client.

    Call this once at application startup.

    Args:
        server_url: URL of the token server
        poll_interval: Poll interval in seconds (default: 5 minutes)

    Returns:
        The initialized TokenClient
    """
    global _default_client
    _default_client = TokenClient(server_url, poll_interval)
    return _default_client


def get_token_client() -> Optional[TokenClient]:
    """Get the default token client."""
    return _default_client


def get_token() -> Optional[Dict[str, Any]]:
    """
    Get the current JWT token from the default client.

    Returns None if client not initialized or no token available.
    """
    if _default_client:
        return _default_client.get_token()
    logger.warning("Token client not initialized")
    return None


def get_jwt_token() -> Optional[str]:
    """Get just the JWT token string."""
    if _default_client:
        return _default_client.get_jwt_token()
    return None


def register_token(
    jwt_token: str,
    device_id: Optional[str] = None,
    expires_at: Optional[str] = None,
) -> bool:
    """Register a new token with the server."""
    if _default_client:
        return _default_client.register_token(jwt_token, device_id, expires_at)
    logger.warning("Token client not initialized")
    return False


# ==================== Utilities ====================

def _get_hostname() -> str:
    """Get the current machine's hostname."""
    import socket
    try:
        return socket.gethostname()
    except Exception:
        return "unknown"


# ==================== CLI ====================

if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="JWT Token Client CLI")
    parser.add_argument(
        "--server", "-s",
        required=True,
        help="Token server URL (e.g., http://192.168.1.100:8555)",
    )
    parser.add_argument(
        "--action", "-a",
        choices=["get", "register", "health"],
        default="get",
        help="Action to perform",
    )
    parser.add_argument(
        "--token", "-t",
        help="JWT token to register (required for --action register)",
    )
    parser.add_argument(
        "--device-id", "-d",
        help="Device ID for token registration",
    )

    args = parser.parse_args()

    if args.action == "health":
        client = TokenClient(args.server, poll_interval=3600)
        health = client.health_check()
        if health:
            print(json.dumps(health, indent=2))
            sys.exit(0)
        else:
            print("Server unreachable", file=sys.stderr)
            sys.exit(1)

    elif args.action == "register":
        if not args.token:
            print("--token is required for register action", file=sys.stderr)
            sys.exit(1)

        client = TokenClient(args.server, poll_interval=3600)
        success = client.register_token(args.token, args.device_id)
        if success:
            print("Token registered successfully")
            sys.exit(0)
        else:
            print("Failed to register token", file=sys.stderr)
            sys.exit(1)

    elif args.action == "get":
        client = TokenClient(args.server, poll_interval=3600)
        # Do one immediate poll
        client._poll_once()
        token = client.get_token()
        if token:
            print(json.dumps(token, indent=2))
            sys.exit(0)
        else:
            print("No token available", file=sys.stderr)
            sys.exit(1)
