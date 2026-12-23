import asyncio
import email.utils
import logging
import re
import sys
import time
from urllib.parse import urlparse

import httpx

from job_scout.store import get_app_dir

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)

logger = logging.getLogger("job_scout.http")


def setup_logging() -> None:
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return

    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s"
    )

    # Stderr handler (NEVER stdout per Section 3.3)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(formatter)
    root_logger.addHandler(stderr_handler)

    # File handler to ~/.job-scout/server.log
    try:
        log_file = get_app_dir() / "server.log"
        file_handler = logging.FileHandler(str(log_file), encoding="utf-8")
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)
    except Exception as e:
        sys.stderr.write(f"Failed to initialize file logger: {e}\n")


class RobotsDisallowed(Exception):
    pass


def robots_allows(robots_txt: str, path: str) -> bool:
    """RFC 9309 matching of the "*" groups: the longest rule wins and Allow wins a tie."""
    rules: list[tuple[int, bool]] = []
    agents: list[str] = []
    in_rules = False
    for line in robots_txt.splitlines():
        field, separator, value = line.split("#", 1)[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if not separator:
            continue
        if field == "user-agent":
            if in_rules:
                agents, in_rules = [], False
            agents.append(value)
        elif field in ("allow", "disallow"):
            in_rules = True
            if "*" in agents and value:
                pattern = re.escape(value).replace(r"\*", ".*")
                if pattern.endswith(r"\$"):
                    pattern = pattern[:-2] + "$"
                if re.match(pattern, path):
                    rules.append((len(value), field == "allow"))
    return max(rules)[1] if rules else True


class HostRateLimiter:
    def __init__(self, min_interval_seconds: float = 2.0, max_concurrent: int = 2) -> None:
        self.min_interval = min_interval_seconds
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.lock = asyncio.Lock()
        self.last_request_time: float = 0.0

    async def acquire(self) -> None:
        await self.semaphore.acquire()
        try:
            async with self.lock:
                now = time.monotonic()
                elapsed = now - self.last_request_time
                if elapsed < self.min_interval:
                    wait_time = self.min_interval - elapsed
                    await asyncio.sleep(wait_time)
                self.last_request_time = time.monotonic()
        except asyncio.CancelledError:
            # A detail fetch cancelled while waiting must not keep its slot.
            self.semaphore.release()
            raise

    def release(self) -> None:
        self.semaphore.release()


class HttpClient:
    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 30.0,
        min_interval_seconds: float = 2.0,
        max_concurrent: int = 2,
    ) -> None:
        setup_logging()
        self.user_agent = user_agent
        self.timeout = timeout
        self.min_interval_seconds = min_interval_seconds
        self.max_concurrent = max_concurrent
        self._limiters: dict[str, HostRateLimiter] = {}
        self._robots: dict[str, asyncio.Future[str]] = {}

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
            "DNT": "1",
        }
        self._h1_hosts: set[str] = {
            "pracuj.pl",
            "www.pracuj.pl",
            "theprotocol.it",
            "www.theprotocol.it",
        }
        self.client = httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=True,
            headers=headers,
            event_hooks={"request": [self._enforce_robots]},
        )
        self.client_h1 = httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=True,
            headers=headers,
            event_hooks={"request": [self._enforce_robots]},
        )

    def _get_limiter(self, host: str) -> HostRateLimiter:
        if host not in self._limiters:
            self._limiters[host] = HostRateLimiter(
                min_interval_seconds=self.min_interval_seconds,
                max_concurrent=self.max_concurrent,
            )
        return self._limiters[host]

    async def _fetch_robots(self, scheme: str, host: str) -> str:
        client = self.client_h1 if host in self._h1_hosts else self.client
        # The extension exempts this request and its redirects from the robots hook.
        resp = await client.get(
            f"{scheme}://{host}/robots.txt", timeout=10.0, extensions={"robots_fetch": True}
        )
        return resp.text if resp.status_code == 200 else ""

    async def check_robots(self, url: str) -> bool:
        """False only on an explicit disallow; an unreadable robots.txt allows."""
        parsed = httpx.URL(url)
        host = parsed.netloc.decode().lower()
        task = self._robots.get(host)
        if task is None:
            task = self._robots[host] = asyncio.ensure_future(
                self._fetch_robots(parsed.scheme, host)
            )
        try:
            text = await asyncio.shield(task)
        except Exception as e:
            logger.warning("Failed to fetch robots.txt for %s: %s", host, e)
            self._robots.pop(host, None)
            return True
        return robots_allows(text, parsed.raw_path.decode())

    async def _enforce_robots(self, request: httpx.Request) -> None:
        if request.extensions.get("robots_fetch"):
            return
        if not await self.check_robots(str(request.url)):
            raise RobotsDisallowed(
                f"robots.txt of {request.url.host} disallows {request.url.path}"
            )

    async def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str | int] | None = None,
        json_data: dict[str, object] | None = None,
        max_retries: int = 3,
        base_backoff: float = 5.0,
    ) -> httpx.Response:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        limiter = self._get_limiter(host)

        attempt = 0
        while True:
            await limiter.acquire()
            try:
                active_client = (
                    self.client_h1 if host in self._h1_hosts else self.client
                )
                logger.info("%s %s (attempt %d)", method, url, attempt + 1)
                resp = await active_client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_data,
                )

                if resp.status_code in (429, 503) and attempt < max_retries:
                    retry_after = resp.headers.get("Retry-After")
                    delay = base_backoff * (2**attempt)
                    if retry_after:
                        try:
                            delay = float(retry_after)
                        except ValueError:
                            try:
                                date_tuple = email.utils.parsedate_tz(retry_after)
                                if date_tuple:
                                    target_ts = email.utils.mktime_tz(date_tuple)
                                    delay = max(0.0, target_ts - time.time())
                            except Exception as parse_err:
                                logger.debug("Retry-After parse failed: %s", parse_err)
                    logger.warning(
                        "Received HTTP %d for %s. Backing off for %.1fs (attempt %d/%d)",
                        resp.status_code,
                        url,
                        delay,
                        attempt + 1,
                        max_retries,
                    )
                    await asyncio.sleep(delay)
                    attempt += 1
                    continue

                return resp
            # A cancelled HTTP/2 request can leave its connection unusable (ProtocolError).
            except (
                httpx.ConnectError,
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.ProtocolError,
            ) as net_err:
                if attempt < max_retries:
                    delay = 2.0 * (attempt + 1)
                    logger.warning(
                        "Network error %s for %s. Retrying in %.1fs (attempt %d/%d)",
                        net_err,
                        url,
                        delay,
                        attempt + 1,
                        max_retries,
                    )
                    await asyncio.sleep(delay)
                    attempt += 1
                    continue
                raise
            finally:
                limiter.release()

    async def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, str | int] | None = None,
        max_retries: int = 3,
    ) -> httpx.Response:
        return await self.request(
            "GET", url, headers=headers, params=params, max_retries=max_retries
        )

    async def post(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        json_data: dict[str, object] | None = None,
        max_retries: int = 3,
    ) -> httpx.Response:
        return await self.request(
            "POST", url, headers=headers, json_data=json_data, max_retries=max_retries
        )

    async def close(self) -> None:
        await self.client.aclose()
        await self.client_h1.aclose()


_shared_client: HttpClient | None = None


def get_http_client() -> HttpClient:
    global _shared_client
    if _shared_client is None:
        _shared_client = HttpClient()
    return _shared_client
