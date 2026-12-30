import json
import os
import re
import time
import socket
import struct
import base64
import secrets
import subprocess
import ipaddress
import threading
import urllib.request
import urllib.parse
import requests

from contextvars import ContextVar
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse, urljoin
from backend.cancellation import is_cancelled, wait_for


DEBUG_PORT = 9222
DEBUG_HOST = "127.0.0.1"
DEBUG_URL = f"http://{DEBUG_HOST}:{DEBUG_PORT}"

LOCAL_APP_DATA = Path(
    __import__("os").environ.get("LOCALAPPDATA", str(Path.home()))
)

RESEARCH_PROFILE = LOCAL_APP_DATA / "Flow" / "ResearchChrome"
_browser_command_state = ContextVar(
    "flow_browser_command_state",
    default=None,
)
_target_state_lock = threading.Lock()
_last_target_id = None
_research_chrome_process = None

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)


# --------------------------------------------------
# CHROME RESEARCH ENGINE
# --------------------------------------------------

def begin_browser_command():
    with _target_state_lock:
        target_id = _last_target_id

    return _browser_command_state.set({"target_id": target_id})


def end_browser_command(token):
    _browser_command_state.reset(token)


def current_browser_target_id():
    state = _browser_command_state.get()

    if state is not None:
        return state["target_id"]

    with _target_state_lock:
        return _last_target_id


def _remember_browser_target(target_id):
    global _last_target_id

    with _target_state_lock:
        _last_target_id = target_id

    state = _browser_command_state.get()

    if state is not None:
        state["target_id"] = target_id


def _clear_browser_target(target_id):
    global _last_target_id

    with _target_state_lock:
        if _last_target_id == target_id:
            _last_target_id = None

    state = _browser_command_state.get()

    if state is not None and state["target_id"] == target_id:
        state["target_id"] = None


def _normalized_path(path):
    return os.path.normcase(
        os.path.abspath(
            os.path.normpath(os.path.expandvars(str(path)))
        )
    )


def _command_line_uses_research_profile(arguments):
    if not isinstance(arguments, list):
        return False

    profile_argument = None

    for index, argument in enumerate(arguments):
        if not isinstance(argument, str):
            continue

        if argument.startswith("--user-data-dir="):
            profile_argument = argument.split("=", 1)[1]
            break

        if (
            argument == "--user-data-dir"
            and index + 1 < len(arguments)
        ):
            profile_argument = arguments[index + 1]
            break

    return (
        profile_argument is not None
        and _normalized_path(profile_argument)
        == _normalized_path(RESEARCH_PROFILE)
    )


def _existing_research_chrome():
    try:
        response = requests.get(
            f"{DEBUG_URL}/json/version",
            timeout=2,
        )
    except requests.ConnectionError:
        return False
    except requests.Timeout as error:
        raise RuntimeError(
            "The Chrome CDP endpoint did not respond; refusing to attach."
        ) from error
    except requests.RequestException as error:
        raise RuntimeError(
            f"Could not verify the Chrome CDP endpoint: {error}"
        ) from error

    if response.status_code != 200:
        raise RuntimeError(
            "A service is using the Chrome CDP port, but it is not "
            "a verifiable Flow browser."
        )

    try:
        version = response.json()
        websocket_url = version.get("webSocketDebuggerUrl")

        if not isinstance(websocket_url, str) or not websocket_url:
            raise ValueError("Chrome did not provide a browser WebSocket URL.")

        connection = CDPConnection(websocket_url)

        try:
            result = connection.command("Browser.getBrowserCommandLine")
        finally:
            connection.close()

        if not isinstance(result, dict):
            raise ValueError("Chrome returned an invalid command line.")

    except Exception as error:
        raise RuntimeError(
            "Could not verify the CDP service's Chrome profile; "
            "refusing to attach to it."
        ) from error

    if not _command_line_uses_research_profile(
        result.get("arguments")
    ):
        raise RuntimeError(
            "The Chrome CDP endpoint does not belong to Flow's "
            "ResearchChrome profile; refusing to attach."
        )

    return True


def ensure_research_chrome():
    global _research_chrome_process

    if _existing_research_chrome():
        return True

    RESEARCH_PROFILE.mkdir(parents=True, exist_ok=True)

    chrome_paths = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path.home() / "AppData/Local/Google/Chrome/Application/chrome.exe"
    ]

    chrome = next(
        (path for path in chrome_paths if path.exists()),
        None
    )

    if chrome is None:
        raise RuntimeError("Google Chrome installation not found.")

    _research_chrome_process = subprocess.Popen(
        [
            str(chrome),
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={RESEARCH_PROFILE}",
            "--enable-automation",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            "about:blank"
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    for _ in range(20):

        time.sleep(0.5)

        if _existing_research_chrome():
            return True

    raise RuntimeError("Research Chrome failed to start.")


# --------------------------------------------------
# CREATE NEW RESEARCH TAB
# --------------------------------------------------

def create_tab(url):
    ensure_research_chrome()

    encoded_url = urllib.parse.quote(url, safe="")
    endpoint = f"{DEBUG_URL}/json/new?{encoded_url}"

    request = urllib.request.Request(
        endpoint,
        method="PUT"
    )

    with urllib.request.urlopen(request, timeout=10) as response:
        target = json.loads(response.read().decode("utf-8"))

    target_id = target.get("id") if isinstance(target, dict) else None

    if not isinstance(target_id, str) or not target_id:
        raise RuntimeError(
            "Chrome created a tab but did not return its target ID."
        )

    _remember_browser_target(target_id)
    return target


def _get_flow_page_targets():
    ensure_research_chrome()

    try:
        response = requests.get(f"{DEBUG_URL}/json", timeout=5)
        response.raise_for_status()
        targets = response.json()
    except requests.RequestException as error:
        raise RuntimeError(
            f"Could not list Flow Chrome tabs: {error}"
        ) from error
    except ValueError as error:
        raise RuntimeError(
            "Flow Chrome returned an invalid tab list."
        ) from error

    if not isinstance(targets, list):
        raise RuntimeError("Flow Chrome returned an invalid tab list.")

    return [
        target for target in targets
        if isinstance(target, dict)
        and target.get("type") == "page"
        and isinstance(target.get("id"), str)
        and isinstance(target.get("webSocketDebuggerUrl"), str)
        and isinstance(target.get("url", ""), str)
        and not target.get("url", "").startswith("devtools://")
    ]


def _url_host(url):
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except Exception:
        return ""


def _host_matches(first_url, second_url):
    first_host = _url_host(first_url)
    second_host = _url_host(second_url)

    if not first_host or not second_host:
        return False

    if first_host == second_host:
        return True

    for domain in (
        "youtube.com",
        "wikipedia.org",
        "coursera.org",
        "github.com",
    ):
        first_matches = (
            first_host == domain
            or first_host.endswith("." + domain)
        )
        second_matches = (
            second_host == domain
            or second_host.endswith("." + domain)
        )

        if first_matches and second_matches:
            return True

    suffix_hosts = (
        ("youtube.com", "www.youtube.com"),
        ("youtube.com", "m.youtube.com"),
        ("youtube.com", "music.youtube.com"),
        ("wikipedia.org", "www.wikipedia.org"),
        ("wikipedia.org", "en.wikipedia.org"),
        ("coursera.org", "www.coursera.org"),
        ("github.com", "www.github.com"),
    )

    for first_suffix, second_alias in suffix_hosts:
        if (
            first_host == first_suffix
            and second_host == second_alias
        ) or (
            first_host == second_alias
            and second_host == first_suffix
        ):
            return True

    return (
        first_host.endswith("." + second_host)
        or second_host.endswith("." + first_host)
    )


def navigate_or_create_url_tab(url):
    if is_cancelled():
        raise RuntimeError("Command cancelled.")

    if not isinstance(url, str) or not url.strip():
        raise ValueError("A URL is required.")

    url = url.strip()
    targets = _get_flow_page_targets()
    target_id = current_browser_target_id()
    target = next(
        (item for item in targets if item["id"] == target_id),
        None,
    ) if target_id else None

    if target_id and target is None:
        _clear_browser_target(target_id)

    if target is not None:
        if not _host_matches(target.get("url", ""), url):
            target = None

    if target is None and not target_id:
        matches = [
            item for item in targets
            if _host_matches(item.get("url", ""), url)
        ]

        if len(matches) == 1:
            target = matches[0]
            _remember_browser_target(target["id"])

    if target is None:
        return create_tab(url)

    if is_cancelled():
        raise RuntimeError("Command cancelled.")

    if target.get("url") == url:
        return target

    connection = None

    try:
        connection = CDPConnection(target["webSocketDebuggerUrl"])
        connection.command("Page.enable")
        connection.command(
            "Page.navigate",
            {"url": url},
        )
        _remember_browser_target(target["id"])
        return target
    except Exception as error:
        _clear_browser_target(target["id"])
        raise RuntimeError(
            "Could not navigate the selected Flow Chrome tab."
        ) from error
    finally:
        if connection:
            connection.close()


# --------------------------------------------------
# CHROME DEVTOOLS PROTOCOL
# --------------------------------------------------

class CDPConnection:

    def __init__(self, websocket_url):

        parsed = urlparse(websocket_url)

        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.path = parsed.path

        if parsed.query:
            self.path += "?" + parsed.query

        self.socket = socket.create_connection(
            (self.host, self.port),
            timeout=10
        )

        key = base64.b64encode(
            secrets.token_bytes(16)
        ).decode()

        handshake = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )

        self.socket.sendall(handshake.encode())

        response = self.socket.recv(4096).decode(
            "latin1",
            errors="ignore"
        )

        if " 101 " not in response.split("\r\n")[0]:
            raise RuntimeError(
                f"Chrome WebSocket handshake failed: {response[:300]}"
            )

        self.message_id = 0

    def _read_exact(self, length):

        data = bytearray()

        while len(data) < length:

            chunk = self.socket.recv(length - len(data))

            if not chunk:
                raise RuntimeError("Chrome WebSocket disconnected.")

            data.extend(chunk)

        return bytes(data)

    def _send(self, message):

        payload = json.dumps(message).encode("utf-8")
        length = len(payload)

        mask = secrets.token_bytes(4)
        header = bytearray([0x81])

        if length < 126:
            header.append(0x80 | length)

        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))

        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))

        masked = bytes(
            byte ^ mask[index % 4]
            for index, byte in enumerate(payload)
        )

        self.socket.sendall(
            bytes(header) + mask + masked
        )

    def _receive(self):

        first = self._read_exact(2)

        opcode = first[0] & 0x0F
        masked = bool(first[1] & 0x80)
        length = first[1] & 0x7F

        if length == 126:
            length = struct.unpack(
                "!H", self._read_exact(2)
            )[0]

        elif length == 127:
            length = struct.unpack(
                "!Q", self._read_exact(8)
            )[0]

        mask = self._read_exact(4) if masked else None
        payload = bytearray(self._read_exact(length))

        if masked:
            payload = bytearray(
                byte ^ mask[index % 4]
                for index, byte in enumerate(payload)
            )

        if opcode == 8:
            raise RuntimeError("Chrome WebSocket closed.")

        if opcode == 9:
            return self._receive()

        return payload.decode("utf-8", errors="replace")

    def command(self, method, params=None):

        self.message_id += 1
        message_id = self.message_id

        self._send({
            "id": message_id,
            "method": method,
            "params": params or {}
        })

        while True:

            response = json.loads(self._receive())

            if response.get("id") == message_id:

                if "error" in response:
                    raise RuntimeError(response["error"])

                return response.get("result", {})

    def evaluate(self, expression):

        result = self.command(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True
            }
        )

        return result.get(
            "result", {}
        ).get("value")

    def close(self):

        try:
            self.socket.close()

        except Exception:
            pass


# --------------------------------------------------
# URL VALIDATION
# --------------------------------------------------

def validate_public_url(url):

    try:

        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return False

        hostname = parsed.hostname

        if not hostname:
            return False

        hostname = hostname.rstrip(".").lower()

        if hostname == "localhost" or hostname.endswith(".localhost"):
            return False

        try:
            ip = ipaddress.ip_address(hostname)
            return ip.is_global

        except ValueError:
            pass

        addresses = socket.getaddrinfo(
            hostname,
            None,
            type=socket.SOCK_STREAM
        )

        if not addresses:
            return False

        for address in addresses:

            ip = ipaddress.ip_address(address[4][0])

            if not ip.is_global:
                return False

        return True

    except Exception:
        return False


# --------------------------------------------------
# SAFE WEB REQUESTS
# --------------------------------------------------

def safe_get(url, timeout=15, max_redirects=5):

    current_url = url

    for _ in range(max_redirects + 1):

        if not validate_public_url(current_url):
            raise ValueError(
                "URL or redirect points to a non-public address."
            )

        response = requests.get(
            current_url,
            headers={"User-Agent": USER_AGENT},
            allow_redirects=False,
            timeout=timeout
        )

        if response.status_code not in (
            301, 302, 303, 307, 308
        ):
            return response

        location = response.headers.get("Location")

        if not location:
            return response

        current_url = urljoin(current_url, location)

    raise requests.RequestException("Too many webpage redirects.")


# --------------------------------------------------
# SEARCH RESULT RELEVANCE
# --------------------------------------------------

def rank_search_results(results, query):

    query_lower = query.lower()

    # Detect an explicitly requested Python release.
    import re

    version_match = re.search(
        r"\bpython\s*(\d+)\.(\d+)\.(\d+)\b",
        query_lower
    )

    requested_version = None

    if version_match:
        requested_version = (
            version_match.group(1),
            version_match.group(2),
            version_match.group(3)
        )

    ranked = []

    for item in results:

        title = item.get("title", "")
        url = item.get("google_url", "")

        title_lower = title.lower()
        url_lower = url.lower()

        score = 0

        if requested_version:

            major, minor, patch = requested_version

            version_path = f"python-{major}{minor}{patch}"

            if version_path in url_lower:
                score += 100

            if (
                f"python {major}.{minor}.{patch}" in title_lower
                or f"python release python {major}.{minor}.{patch}" in title_lower
            ):
                score += 80

            # Avoid prerelease results when a stable version was requested.
            prerelease = any(
                marker in url_lower
                for marker in (
                    "a1", "a2", "a3", "a4", "a5",
                    "b1", "b2", "b3", "b4", "b5",
                    "rc1", "rc2", "rc3", "rc4",
                    "dev"
                )
            )

            if prerelease:
                score -= 100

        else:

            words = [
                word for word in re.findall(
                    r"[a-z0-9.]+", query_lower
                )
                if len(word) > 2
            ]

            combined = title_lower + " " + url_lower

            for word in words:

                if word in title_lower:
                    score += 3

                elif word in combined:
                    score += 1

        ranked.append((score, item))

    ranked.sort(
        key=lambda entry: entry[0],
        reverse=True
    )

    return [item for _, item in ranked]


# --------------------------------------------------
# GOOGLE SEARCH
# --------------------------------------------------

def search_web(query, max_results=5):

    if not isinstance(query, str) or not query.strip():
        return "Error: Search query cannot be empty."

    if (
        not isinstance(max_results, int)
        or isinstance(max_results, bool)
        or not 1 <= max_results <= 8
    ):
        return "Error: max_results must be between 1 and 8."

    connection = None

    try:

        search_url = (
            "https://www.google.com/search?q="
            + urllib.parse.quote_plus(query.strip())
            + "&udm=14"
        )

        target = navigate_or_create_url_tab(search_url)

        connection = CDPConnection(
            target["webSocketDebuggerUrl"]
        )

        connection.command("Page.enable")
        connection.command("Runtime.enable")

        expression = """
        JSON.stringify({
            title: document.title,

            body: document.body
                ? document.body.innerText.slice(0, 7000)
                : "",

            results: Array.from(
                document.querySelectorAll("a:has(h3)")
            ).map(a => {

                const h = a.querySelector("h3");

                const card =
                    a.closest(".MjjYud") ||
                    a.parentElement;

                const cite = card?.querySelector(".qLRx3b");

                return {
                    title: h?.innerText?.trim() || "",
                    google_url: a.href || "",
                    displayed_url: cite?.innerText?.trim() || "",
                    snippet: card?.innerText?.trim()?.slice(0, 900) || ""
                };

            }).filter(x => x.title && x.google_url).slice(0, 20)
        })
        """

        deadline = time.monotonic() + 5
        data = None
        raw = None

        while True:
            if is_cancelled():
                return "Command cancelled."

            raw = connection.evaluate(expression)

            if isinstance(raw, str):
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    data = None

            if isinstance(data, dict):
                if data.get("results") or data.get("body"):
                    break

            if time.monotonic() >= deadline:
                break

            time.sleep(min(0.2, max(0, deadline - time.monotonic())))

        if not isinstance(raw, str) or not isinstance(data, dict):
            return "Google did not return readable search results."
        results = data.get("results", [])

        if not results:

            body = data.get("body", "")

            if (
                "captcha" in body.lower()
                or "unusual traffic" in body.lower()
            ):
                return (
                    "Google requires verification. "
                    "Complete it in the research Chrome window."
                )

            if body.strip():

                return (
                    f"GOOGLE SEARCH: {query.strip()}\n"
                    f"SEARCH PAGE: {search_url}\n\n"
                    f"VISIBLE RESULTS:\n{body[:6500]}"
                )

            return "Google returned an empty search page."

        results = rank_search_results(
            results,
            query.strip()
        )

        output = [
            f"GOOGLE SEARCH: {query.strip()}",
            f"SEARCH PAGE: {search_url}",
            ""
        ]

        count = 0
        seen = set()

        for item in results:

            google_url = item.get("google_url", "")

            if not google_url.startswith(("http://", "https://")):
                continue

            try:

                response = safe_get(
                    google_url,
                    timeout=12
                )

                final_url = response.url

            except (requests.RequestException, ValueError):
                continue

            if not final_url.startswith(("http://", "https://")):
                continue

            hostname = urlparse(final_url).hostname or ""

            if hostname.lower().endswith("google.com"):
                continue

            if final_url in seen:
                continue

            seen.add(final_url)
            count += 1

            output.append(
                f"{count}. {item.get('title', 'Untitled')}\n"
                f"URL: {final_url}\n"
                f"SOURCE: {item.get('displayed_url', '')}\n"
                f"SNIPPET: {item.get('snippet', '')}\n"
            )

            if count >= max_results:
                break

        if not count:
            return "No usable search results were found."

        return "\n".join(output)

    except Exception as error:

        return f"Chrome research search failed: {error}"

    finally:

        if connection:
            connection.close()


# --------------------------------------------------
# WEBPAGE HTML PARSER
# --------------------------------------------------

class PageTextParser(HTMLParser):

    SKIP_TAGS = {
        "script",
        "style",
        "noscript",
        "svg",
        "nav",
        "footer",
        "header",
        "aside",
        "form",
        "button",
        "iframe",
        "template"
    }

    BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "main",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ul",
        "ol",
        "br",
        "tr",
        "td",
        "th",
        "blockquote",
        "pre"
    }

    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr"
    }

    def __init__(self):

        super().__init__(convert_charrefs=True)

        self.text = []
        self.skip_depth = 0
        self.title_parts = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):

        tag = tag.lower()

        if tag == "title":
            self.in_title = True

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1

        if tag in self.BLOCK_TAGS and not self.skip_depth:
            self.text.append("\n")

    def handle_endtag(self, tag):

        tag = tag.lower()

        if tag == "title":
            self.in_title = False

        if tag in self.SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)

        if tag in self.BLOCK_TAGS and not self.skip_depth:
            self.text.append("\n")

    def handle_data(self, data):

        cleaned = " ".join(data.split())

        if not cleaned:
            return

        if self.in_title:
            self.title_parts.append(cleaned)

        if not self.skip_depth:
            self.text.append(cleaned)

    def get_title(self):

        return " ".join(self.title_parts).strip()

    def get_text(self):

        content = "\n".join(self.text)

        lines = [
            " ".join(line.split())
            for line in content.splitlines()
        ]

        cleaned_lines = []

        for line in lines:

            if line and (
                not cleaned_lines
                or cleaned_lines[-1] != line
            ):
                cleaned_lines.append(line)

        return "\n".join(cleaned_lines).strip()


# --------------------------------------------------
# WEBPAGE READER
# --------------------------------------------------

def read_webpage(url):

    if not isinstance(url, str) or not url.strip():
        return "Error: URL cannot be empty."

    url = url.strip()

    if not validate_public_url(url):
        return "Error: Invalid or non-public URL."

    try:

        response = safe_get(
            url,
            timeout=20
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        if "text/html" not in content_type:
            return "The requested page is not an HTML webpage."

        parser = PageTextParser()
        parser.feed(response.text)
        parser.close()

        page_title = parser.get_title()
        page_text = parser.get_text()

        if not page_text:
            return "No readable webpage content was found."

        if not page_title:
            page_title = "Title unavailable"

        return (
            f"WEBPAGE: {response.url}\n"
            f"TITLE: {page_title}\n\n"
            f"CONTENT:\n{page_text[:12000]}"
        )

    except requests.RequestException as error:

        return f"Webpage reading failed: {error}"

    except ValueError as error:

        return f"Webpage reading failed: {error}"

    except Exception as error:

        return f"Webpage processing failed: {error}"

# --------------------------------------------------
# VISIBLE CHROME PAGE INTERACTION
# --------------------------------------------------

def connect_active_page():

    ensure_research_chrome()

    try:
        response = requests.get(f"{DEBUG_URL}/json", timeout=5)
        response.raise_for_status()
        targets = response.json()
    except requests.RequestException as error:
        raise RuntimeError(
            f"Could not list Flow Chrome tabs: {error}"
        ) from error
    except ValueError as error:
        raise RuntimeError(
            "Flow Chrome returned an invalid tab list."
        ) from error

    if not isinstance(targets, list):
        raise RuntimeError("Flow Chrome returned an invalid tab list.")

    pages = [
        target for target in targets
        if isinstance(target, dict)
        and target.get("type") == "page"
        and isinstance(target.get("id"), str)
        and isinstance(target.get("webSocketDebuggerUrl"), str)
        and isinstance(target.get("url", ""), str)
        and not target.get("url", "").startswith("devtools://")
    ]

    target_id = current_browser_target_id()
    target = next(
        (page for page in pages if page["id"] == target_id),
        None,
    ) if target_id else None

    if target_id and target is None:
        _clear_browser_target(target_id)
        raise RuntimeError(
            "The selected Flow Chrome tab was closed. Open a URL "
            "again before using browser actions."
        )

    if target is None:
        website_pages = [
            page for page in pages
            if page.get("url") not in ("", "about:blank")
        ]

        if len(website_pages) == 1:
            target = website_pages[0]
            _remember_browser_target(target["id"])
        elif not website_pages:
            raise RuntimeError(
                "No Flow-managed website tab is selected. Open a URL "
                "before using browser actions."
            )
        else:
            raise RuntimeError(
                "Multiple Flow Chrome tabs are open and none is selected. "
                "Open the intended URL before using browser actions."
            )

    connection = None

    try:
        connection = CDPConnection(target["webSocketDebuggerUrl"])
        connection.command("Runtime.enable")
        return connection
    except Exception as error:
        if connection:
            connection.close()

        _clear_browser_target(target["id"])
        raise RuntimeError(
            "Could not connect to the selected Flow Chrome tab. "
            "It may have closed; open the URL again."
        ) from error


_PAGE_INSPECTION_SCRIPT = """
JSON.stringify({
    title: document.title,
    url: location.href,
    text: (document.body?.innerText || "").slice(0, 6000),

    elements: Array.from(
        document.querySelectorAll(
            'a, button, input, textarea, select, [role="button"]'
        )
    ).filter(el => {
        const tag = el.tagName.toLowerCase();
        const isField = ["input", "textarea", "select"].includes(tag);

        if (isField) {
            const type = (el.getAttribute("type") || "").toLowerCase();
            const labels = Array.from(el.labels || [])
                .map(label => label.innerText || label.textContent || "");
            const description = [
                type,
                el.getAttribute("autocomplete"),
                el.name,
                el.id,
                el.placeholder,
                el.getAttribute("aria-label"),
                ...labels
            ].join(" ").toLowerCase();
            const sensitive = /password|passwd|passcode|credential|authentication|authorization|\\bauth\\b|user[-_ ]?name|login|e-?mail|one[-_ ]?time|otp|verification[-_ ]?code|token|secret|credit.?card|card.?number|cc-[\\w-]+|cvv|cvc|security[-_ ]?code|payment|billing|\\bpin\\b/.test(description);
            const credentialForm = el.closest("form")
                ?.querySelector('input[type="password"]');

            if (type === "password" || sensitive || credentialForm) {
                return false;
            }
        }

        const rect = el.getBoundingClientRect();
        const style = getComputedStyle(el);

        return rect.width > 0 &&
               rect.height > 0 &&
               style.visibility !== "hidden" &&
               style.display !== "none" &&
               el.getAttribute("aria-hidden") !== "true";
    }).slice(0, 60).map((el, index) => {
        const tag = el.tagName.toLowerCase();
        const labelledBy = (el.getAttribute("aria-labelledby") || "")
            .split(/\\s+/)
            .map(id => document.getElementById(id)?.innerText || "")
            .filter(Boolean)
            .join(" ");
        const labels = Array.from(el.labels || [])
            .map(label => label.innerText || label.textContent || "")
            .filter(Boolean)
            .join(" ");
        const implicitRole = {
            a: "link",
            button: "button",
            input: (el.type || "").toLowerCase() === "search"
                ? "searchbox"
                : "textbox",
            textarea: "textbox",
            select: "combobox"
        }[tag] || "";

        return {
            index,
            tag,
            role: el.getAttribute("role") || implicitRole,
            label: el.getAttribute("aria-label") ||
                   labelledBy ||
                   labels ||
                   el.getAttribute("title") ||
                   el.getAttribute("placeholder") ||
                   (el.innerText || el.textContent || "").trim().slice(0, 150),
            text: (el.innerText || el.textContent || "").trim().slice(0, 150),
            placeholder: el.getAttribute("placeholder") || "",
            aria: el.getAttribute("aria-label") || "",
            type: el.getAttribute("type") || "",
            href: el.href || "",
            visible: true,
            disabled: Boolean(el.disabled)
        };
    })
})
"""


def inspect_current_page():
    """Read the current page and identify interactive elements."""

    connection = None

    try:
        connection = connect_active_page()
        raw = connection.evaluate(_PAGE_INSPECTION_SCRIPT)

        if not isinstance(raw, str):
            return "Could not inspect the current webpage."

        data = json.loads(raw)

        return json.dumps(data, ensure_ascii=False, indent=2)

    except Exception as error:
        return f"Page inspection failed: {error}"

    finally:
        if connection:
            connection.close()


def click_page_element(index):
    """Click a visible interactive element by its inspection index."""

    if not isinstance(index, int) or isinstance(index, bool):
        return "Error: Element index must be an integer."

    connection = None

    try:
        connection = connect_active_page()

        expression = f"""
        (() => {{
            const elements = Array.from(
                document.querySelectorAll(
                    'a, button, input, textarea, select, [role="button"]'
                )
            ).filter(el => {{
                const r = el.getBoundingClientRect();
                const s = getComputedStyle(el);

                return r.width > 0 &&
                       r.height > 0 &&
                       s.visibility !== "hidden" &&
                       s.display !== "none";
            }});

            const el = elements[{index}];

            if (!el) return "Element not found.";

            el.scrollIntoView({{block: "center"}});
            el.click();

            return "Clicked: " +
                (el.innerText || el.getAttribute("aria-label") || el.tagName);
        }})()
        """

        return connection.evaluate(expression)

    except Exception as error:
        return f"Click failed: {error}"

    finally:
        if connection:
            connection.close()


_NATIVE_SEARCH_INSPECTION_SCRIPT = r"""
/* FLOW_NATIVE_SEARCH_INSPECTION */
(() => {
    const fieldMarker = __FIELD_MARKER__;
    const buttonMarker = __BUTTON_MARKER__;
    const query = __SEARCH_QUERY__;
    const searchWord = /search|query|find|keyword/i;
    const sensitiveWord = /password|passwd|passcode|credential|authentication|authorization|\bauth\b|user[-_ ]?name|login|e-?mail|one[-_ ]?time|otp|verification[-_ ]?code|token|secret|credit.?card|card.?number|cc-[\w-]+|cvv|cvc|security[-_ ]?code|payment|billing|\bpin\b/i;
    const searchUrlWord = /search|query|results|find|special:search/i;

    const visible = element => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);

        return rect.width > 0 &&
               rect.height > 0 &&
               style.visibility !== "hidden" &&
               style.display !== "none" &&
               element.getAttribute("aria-hidden") !== "true";
    };

    const hash = value => {
        let output = 2166136261;

        for (let index = 0; index < value.length; index += 1) {
            output = Math.imul(output ^ value.charCodeAt(index), 16777619);
        }

        return (output >>> 0).toString(16);
    };

    const normalize = value => value.toLowerCase().replace(/\s+/g, " ").trim();
    const bodyText = normalize(document.body?.innerText || "");
    const title = document.title || "";
    let decodedUrl = location.href;

    try {
        decodedUrl = decodeURIComponent(location.href.replace(/\+/g, " "));
    } catch (_error) {
        decodedUrl = location.href;
    }

    const normalizedQuery = normalize(query);
    const queryInText = value => {
        const text = normalize(value);
        const terms = normalizedQuery
            .split(" ")
            .filter(term => term.length > 2);

        return Boolean(
            normalizedQuery &&
            (
                text.includes(normalizedQuery) ||
                (terms.length > 0 && terms.every(term => text.includes(term)))
            )
        );
    };

    const resultNodes = Array.from(document.querySelectorAll(
        '[id*="result" i], [class*="result" i], ' +
        '[data-testid*="result" i], article, main [role="listitem"], ' +
        'ytd-video-renderer, ytd-playlist-renderer'
    )).filter(visible).slice(0, 100);
    const resultText = resultNodes
        .map(element => normalize(element.innerText || ""))
        .join("\n");

    let searchUrl = searchUrlWord.test(location.pathname);
    try {
        searchUrl = searchUrl || Array.from(
            new URL(location.href).searchParams.keys()
        ).some(key => /^(q|query|search|search_query|keyword|keywords|term)$/i.test(key));
    } catch (_error) {
        searchUrl = searchUrlWord.test(location.href);
    }

    const state = {
        url: location.href,
        title,
        ready_state: document.readyState,
        body_hash: hash(bodyText),
        body_length: bodyText.length,
        results_hash: hash(resultText),
        result_count: resultNodes.length,
        search_url: searchUrl,
        query_in_url: queryInText(decodedUrl),
        query_in_body: queryInText(bodyText),
        query_in_title: queryInText(title)
    };

    const fields = Array.from(document.querySelectorAll(
        'input:not([type="hidden"]), textarea, [role="searchbox"], ' +
        '[contenteditable="true"]'
    ));
    const buttons = Array.from(document.querySelectorAll(
        'button, input[type="submit"], input[type="button"], [role="button"]'
    )).filter(visible);

    const describedBy = element => (element.getAttribute("aria-labelledby") || "")
        .split(/\s+/)
        .map(id => document.getElementById(id)?.innerText || "")
        .filter(Boolean)
        .join(" ");

    const fieldLabel = element => {
        const labels = Array.from(element.labels || [])
            .map(label => label.innerText || label.textContent || "")
            .filter(Boolean)
            .join(" ");

        return element.getAttribute("aria-label") ||
               describedBy(element) ||
               labels ||
               element.getAttribute("placeholder") ||
               element.getAttribute("title") ||
               "";
    };

    const buttonMetadata = (element, index) => {
        element.setAttribute(buttonMarker, "button-" + index);
        const tag = element.tagName.toLowerCase();

        return {
            token: "button-" + index,
            tag,
            role: element.getAttribute("role") ||
                (tag === "button" ? "button" : ""),
            label: element.getAttribute("aria-label") ||
                   describedBy(element) ||
                   (element.innerText || element.textContent || "").trim() ||
                   element.getAttribute("title") ||
                   "",
            type: element.getAttribute("type") || "",
            name: element.getAttribute("name") || "",
            id: element.id || "",
            disabled: Boolean(element.disabled)
        };
    };

    const visibleButtons = buttons.map(buttonMetadata);

    const candidates = fields.filter(element => {
        if (!visible(element) || element.disabled || element.readOnly) {
            return false;
        }

        const type = (element.getAttribute("type") || "").toLowerCase();
        const form = element.form || element.closest("form");
        const formHasPassword = Boolean(
            form?.querySelector('input[type="password"]')
        );
        const labels = Array.from(element.labels || [])
            .map(label => label.innerText || label.textContent || "");
        const description = [
            type,
            element.getAttribute("autocomplete"),
            element.name,
            element.id,
            element.getAttribute("role"),
            element.getAttribute("aria-label"),
            describedBy(element),
            element.getAttribute("placeholder"),
            ...labels
        ].join(" ");

        return type !== "password" &&
               !formHasPassword &&
               !sensitiveWord.test(description);
    });

    const candidateData = candidates.map((element, index) => {
        element.setAttribute(fieldMarker, "field-" + index);
        const form = element.form || element.closest("form");
        const formDescription = form
            ? [
                form.getAttribute("role"),
                form.getAttribute("aria-label"),
                describedBy(form),
                form.getAttribute("name"),
                form.id,
                form.className,
                form.getAttribute("action")
            ].join(" ")
            : "";
        const formSignals = {
            role: form?.getAttribute("role") || "",
            label: form
                ? (form.getAttribute("aria-label") || describedBy(form))
                : "",
            name: form?.getAttribute("name") || "",
            id: form?.id || "",
            class_name: typeof form?.className === "string" ? form.className : "",
            method: form?.getAttribute("method") || "",
            search_related: searchWord.test(formDescription),
            contact_related: /contact|feedback|support|message|newsletter/i.test(formDescription),
            account_related: /account|profile|settings|sign.?in|log.?in|register/i.test(formDescription),
            has_email_and_message: Boolean(
                form &&
                form.querySelector('input[type="email"], input[autocomplete*="email" i]') &&
                form.querySelector("textarea")
            )
        };

        let nearbyButtons = [];

        if (form) {
            nearbyButtons = visibleButtons.filter(button => {
                const buttonElement = buttons.find(
                    item => item.getAttribute(buttonMarker) === button.token
                );
                return buttonElement && form.contains(buttonElement);
            });
        } else {
            let ancestor = element.parentElement;

            for (let depth = 0; ancestor && depth < 3; depth += 1) {
                nearbyButtons = visibleButtons.filter(button => {
                    const buttonElement = buttons.find(
                        item => item.getAttribute(buttonMarker) === button.token
                    );
                    return buttonElement &&
                           ancestor.contains(buttonElement) &&
                           searchWord.test([
                               button.label,
                               button.name,
                               button.id
                           ].join(" "));
                });

                if (nearbyButtons.length) {
                    break;
                }

                ancestor = ancestor.parentElement;
            }
        }

        return {
            token: "field-" + index,
            tag: element.tagName.toLowerCase(),
            type: element.getAttribute("type") || "",
            role: element.getAttribute("role") || "",
            accessible_name: fieldLabel(element),
            label: Array.from(element.labels || [])
                .map(label => label.innerText || label.textContent || "")
                .filter(Boolean)
                .join(" "),
            aria_label: element.getAttribute("aria-label") || "",
            placeholder: element.getAttribute("placeholder") || "",
            name: element.getAttribute("name") || "",
            id: element.id || "",
            autocomplete: element.getAttribute("autocomplete") || "",
            form: formSignals,
            buttons: nearbyButtons
        };
    });

    return JSON.stringify({state, candidates: candidateData});
})()
"""

_NATIVE_SEARCH_STATE_SCRIPT = r"""
/* FLOW_NATIVE_SEARCH_STATE */
(() => {
    const query = __SEARCH_QUERY__;
    const normalize = value => value.toLowerCase().replace(/\s+/g, " ").trim();
    const hash = value => {
        let output = 2166136261;

        for (let index = 0; index < value.length; index += 1) {
            output = Math.imul(output ^ value.charCodeAt(index), 16777619);
        }

        return (output >>> 0).toString(16);
    };
    const bodyText = normalize(document.body?.innerText || "");
    const title = document.title || "";
    let decodedUrl = location.href;

    try {
        decodedUrl = decodeURIComponent(location.href.replace(/\+/g, " "));
    } catch (_error) {
        decodedUrl = location.href;
    }

    const normalizedQuery = normalize(query);
    const queryInText = value => {
        const text = normalize(value);
        const terms = normalizedQuery
            .split(" ")
            .filter(term => term.length > 2);

        return Boolean(
            normalizedQuery &&
            (
                text.includes(normalizedQuery) ||
                (terms.length > 0 && terms.every(term => text.includes(term)))
            )
        );
    };

    const resultNodes = Array.from(document.querySelectorAll(
        '[id*="result" i], [class*="result" i], ' +
        '[data-testid*="result" i], article, main [role="listitem"], ' +
        'ytd-video-renderer, ytd-playlist-renderer'
    )).filter(element => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);

        return rect.width > 0 &&
               rect.height > 0 &&
               style.visibility !== "hidden" &&
               style.display !== "none" &&
               element.getAttribute("aria-hidden") !== "true";
    }).slice(0, 100);
    const resultText = resultNodes
        .map(element => normalize(element.innerText || ""))
        .join("\n");

    let searchUrl = /search|query|results|find|special:search/i.test(location.pathname);
    try {
        searchUrl = searchUrl || Array.from(
            new URL(location.href).searchParams.keys()
        ).some(key => /^(q|query|search|search_query|keyword|keywords|term)$/i.test(key));
    } catch (_error) {
        searchUrl = /search|query|results|find|special:search/i.test(location.href);
    }

    return JSON.stringify({
        url: location.href,
        title,
        ready_state: document.readyState,
        body_hash: hash(bodyText),
        body_length: bodyText.length,
        results_hash: hash(resultText),
        result_count: resultNodes.length,
        search_url: searchUrl,
        query_in_url: queryInText(decodedUrl),
        query_in_body: queryInText(bodyText),
        query_in_title: queryInText(title)
    });
})()
"""


def _search_signal(text):
    value = text if isinstance(text, str) else ""
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)

    return bool(re.search(
        r"(?<![a-z0-9])(search|query|find|keywords?)(?![a-z0-9])",
        value,
        re.I,
    ))


def _search_signal_score(text, weight):
    value = text if isinstance(text, str) else ""
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)

    if re.search(r"(?<![a-z0-9])search(?![a-z0-9])", value, re.I):
        return weight
    if re.search(r"(?<![a-z0-9])query(?![a-z0-9])", value, re.I):
        return weight - 1
    if re.search(r"(?<![a-z0-9])find(?![a-z0-9])", value, re.I):
        return weight - 2
    if re.search(r"(?<![a-z0-9])keywords?(?![a-z0-9])", value, re.I):
        return weight - 3

    return 0


def _score_search_candidate(candidate):
    if not isinstance(candidate, dict):
        return None

    if (
        candidate.get("sensitive")
        or candidate.get("disabled")
        or candidate.get("readonly")
        or str(candidate.get("type", "")).lower() == "password"
    ):
        return None

    form = candidate.get("form") or {}
    if not isinstance(form, dict):
        form = {}

    field_parts = [
        candidate.get(key, "")
        for key in (
            "accessible_name",
            "label",
            "aria_label",
            "placeholder",
            "name",
            "id",
            "autocomplete",
        )
    ]
    field_text = " ".join(
        item for item in field_parts if isinstance(item, str)
    )
    form_text = " ".join(
        form.get(key, "")
        for key in ("role", "label", "name", "id", "class_name")
        if isinstance(form.get(key, ""), str)
    )
    field_text = re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])",
        " ",
        field_text,
    ).lower()
    form_text = re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])",
        " ",
        form_text,
    ).lower()

    if (
        form.get("contact_related")
        or form.get("account_related")
        or form.get("has_email_and_message")
        or re.search(
            r"password|passwd|passcode|credential|authentication|authorization|"
            r"\bauth\b|user[-_ ]?name|login|e-?mail|one[-_ ]?time|otp|"
            r"verification[-_ ]?code|token|secret|credit.?card|card.?number|"
            r"cc-[\w-]+|cvv|cvc|security[-_ ]?code|payment|billing|\bpin\b",
            field_text,
        )
        or re.search(
            r"\b(account|profile|settings|contact|feedback|support|"
            r"message|newsletter|billing|payment|sign.?in|log.?in|register)\b",
            field_text,
        )
    ):
        return None

    score = 0

    if str(candidate.get("type", "")).lower() == "search":
        score += 12

    if str(candidate.get("role", "")).lower() == "searchbox":
        score += 12

    for key, weight in (
        ("accessible_name", 10),
        ("label", 9),
        ("aria_label", 10),
        ("placeholder", 9),
        ("name", 6),
        ("id", 6),
    ):
        score += _search_signal_score(candidate.get(key, ""), weight)

    if form.get("role", "").lower() == "search":
        score += 8
    elif form.get("search_related") or _search_signal(form_text):
        score += 5

    buttons = candidate.get("buttons") or []
    if any(
        isinstance(button, dict)
        and _search_signal(
            " ".join(
                str(button.get(key, ""))
                for key in ("label", "name", "id")
            )
        )
        for button in buttons
    ):
        score += 5

    return score if score >= 5 else None


def _choose_search_candidate(candidates):
    scored = [
        (score, candidate)
        for candidate in candidates
        if (score := _score_search_candidate(candidate)) is not None
    ]

    if not scored:
        return "not_found", None

    best_score = max(score for score, _candidate in scored)
    best = [
        candidate
        for score, candidate in scored
        if score == best_score
    ]

    if len(best) != 1:
        return "ambiguous", None

    return "selected", best[0]


def _score_search_button(button):
    if not isinstance(button, dict) or button.get("disabled"):
        return None

    description = " ".join(
        str(button.get(key, ""))
        for key in ("label", "name", "id")
    ).lower()

    if re.search(r"\b(cancel|reset|clear|sign.?in|log.?in|delete)\b", description):
        return None

    score = 0

    if re.search(r"\b(search|find|go)\b", description):
        score += 10

    if str(button.get("type", "")).lower() == "submit":
        score += 2

    return score if score else None


def _choose_search_button(buttons):
    scored = [
        (score, button)
        for button in buttons
        if (score := _score_search_button(button)) is not None
    ]

    if not scored:
        return None

    best_score = max(score for score, _button in scored)
    best = [
        button
        for score, button in scored
        if score == best_score
    ]

    return best[0] if len(best) == 1 else None


def _search_verification_evidence(before, after):
    url_changed = before.get("url") != after.get("url")
    body_changed = before.get("body_hash") != after.get("body_hash")
    results_changed = (
        after.get("result_count", 0) > 0
        and (
            before.get("results_hash") != after.get("results_hash")
            or before.get("result_count") != after.get("result_count")
        )
    )
    query_visible = any(
        after.get(key) and not before.get(key)
        for key in ("query_in_url", "query_in_body", "query_in_title")
    )
    evidence = []

    if (
        url_changed
        and after.get("search_url")
        and query_visible
        and after.get("ready_state") == "complete"
    ):
        evidence.append("search_results_navigation")

    if results_changed:
        evidence.append("search_results_content_changed")

    if body_changed and (
        (after.get("query_in_body") and not before.get("query_in_body"))
        or (after.get("query_in_title") and not before.get("query_in_title"))
    ):
        evidence.append("search_page_content_changed")

    return {
        "verified": bool(evidence),
        "evidence": evidence,
        "url_changed": url_changed,
        "results_changed": results_changed,
        "page_content_changed": body_changed,
    }


def _native_search_result(status, query, message, **details):
    result = {
        "status": status,
        "query": query,
        "message": message,
    }
    result.update(details)
    return result


def _script_with_search_query(script, query):
    return script.replace("__SEARCH_QUERY__", json.dumps(query))


def _dispatch_key(connection, key, code, virtual_key, modifiers=0, text=None):
    for event_type in ("keyDown", "char", "keyUp"):
        if event_type == "char" and text is None:
            continue

        params = {
            "type": event_type,
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": virtual_key,
            "nativeVirtualKeyCode": virtual_key,
            "modifiers": modifiers,
        }

        if event_type == "char":
            params["text"] = text
            params["unmodifiedText"] = text

        connection.command("Input.dispatchKeyEvent", params)


def _replace_search_text(connection, query):
    connection.command("Input.dispatchKeyEvent", {
        "type": "keyDown",
        "key": "Control",
        "code": "ControlLeft",
        "windowsVirtualKeyCode": 17,
        "nativeVirtualKeyCode": 17,
    })
    for event_type in ("keyDown", "keyUp"):
        connection.command("Input.dispatchKeyEvent", {
            "type": event_type,
            "key": "a",
            "code": "KeyA",
            "windowsVirtualKeyCode": 65,
            "nativeVirtualKeyCode": 65,
            "modifiers": 2,
        })
    connection.command("Input.dispatchKeyEvent", {
        "type": "keyUp",
        "key": "Control",
        "code": "ControlLeft",
        "windowsVirtualKeyCode": 17,
        "nativeVirtualKeyCode": 17,
    })
    connection.command("Input.insertText", {"text": query})


def _press_search_enter(connection):
    _dispatch_key(
        connection,
        "Enter",
        "Enter",
        13,
        text="\r",
    )


def _marker_selector(marker_name, token):
    return json.dumps(f'[{marker_name}="{token}"]')


def _focus_search_field(connection, marker_name, token):
    selector = _marker_selector(marker_name, token)
    expression = f"""
    /* FLOW_NATIVE_SEARCH_FOCUS */
    (() => {{
        const element = document.querySelector({selector});

        if (!element || !element.isConnected ||
            element.disabled || element.readOnly) {{
            return false;
        }}

        element.scrollIntoView({{block: "center", inline: "nearest"}});
        element.focus({{preventScroll: true}});
        return document.activeElement === element;
    }})()
    """
    return connection.evaluate(expression) is True


def _click_search_button(connection, marker_name, token):
    selector = _marker_selector(marker_name, token)
    expression = f"""
    /* FLOW_NATIVE_SEARCH_BUTTON */
    (() => {{
        const button = document.querySelector({selector});

        if (!button || !button.isConnected ||
            button.disabled || button.getAttribute("aria-disabled") === "true") {{
            return null;
        }}

        button.scrollIntoView({{block: "center", inline: "nearest"}});
        const rect = button.getBoundingClientRect();
        const style = getComputedStyle(button);

        if (rect.width <= 0 || rect.height <= 0 ||
            style.visibility === "hidden" || style.display === "none") {{
            return null;
        }}

        return JSON.stringify({{
            x: rect.left + rect.width / 2,
            y: rect.top + rect.height / 2
        }});
    }})()
    """
    raw = connection.evaluate(expression)

    if not isinstance(raw, str):
        return False

    try:
        point = json.loads(raw)
        x = float(point["x"])
        y = float(point["y"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False

    for event_type in ("mouseMoved", "mousePressed", "mouseReleased"):
        params = {
            "type": event_type,
            "x": x,
            "y": y,
            "button": "left",
            "buttons": 1 if event_type == "mousePressed" else 0,
            "clickCount": 1,
        }
        connection.command("Input.dispatchMouseEvent", params)

    return True


def _cleanup_search_markers(connection, field_marker, button_marker):
    expression = f"""
    /* FLOW_NATIVE_SEARCH_CLEANUP */
    (() => {{
        document.querySelectorAll("[{field_marker}], [{button_marker}]")
            .forEach(element => {{
                element.removeAttribute({json.dumps(field_marker)});
                element.removeAttribute({json.dumps(button_marker)});
            }});
        return true;
    }})()
    """
    connection.evaluate(expression)


def search_current_page(query, timeout=8):
    """Search the selected Flow-owned page using its native search field."""

    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        return _native_search_result(
            "search_submission_failed",
            query if isinstance(query, str) else "",
            "The search query must contain 1 to 500 characters.",
        )

    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not 0 < timeout <= 30
    ):
        return _native_search_result(
            "browser_error",
            query.strip(),
            "The native-search timeout must be between 0 and 30 seconds.",
        )

    query = query.strip()
    connection = None
    field_marker = "data-flow-search-" + secrets.token_hex(8)
    button_marker = "data-flow-search-button-" + secrets.token_hex(8)
    submitted = False
    last_poll_error = None
    last_state = None
    outcome = None

    try:
        if is_cancelled():
            return _native_search_result(
                "browser_error",
                query,
                "Command cancelled.",
            )

        connection = connect_active_page()
        connection.command("Page.enable")

        inspection_script = (
            _NATIVE_SEARCH_INSPECTION_SCRIPT
            .replace("__FIELD_MARKER__", json.dumps(field_marker))
            .replace("__BUTTON_MARKER__", json.dumps(button_marker))
            .replace("__SEARCH_QUERY__", json.dumps(query))
        )
        discovery_deadline = time.monotonic() + min(timeout, 6)
        loaded_since = None

        while True:
            if is_cancelled():
                return _native_search_result(
                    "browser_error",
                    query,
                    "Command cancelled.",
                )

            raw = connection.evaluate(inspection_script)

            if not isinstance(raw, str):
                return _native_search_result(
                    "browser_error",
                    query,
                    "Flow Chrome returned invalid search-field metadata.",
                )

            inspection = json.loads(raw)
            candidates = inspection.get("candidates")
            baseline = inspection.get("state")

            if not isinstance(candidates, list) or not isinstance(baseline, dict):
                return _native_search_result(
                    "browser_error",
                    query,
                    "Flow Chrome returned incomplete search-page metadata.",
                )

            page_loaded = (
                baseline.get("url") not in (None, "", "about:blank")
                and baseline.get("ready_state") == "complete"
            )
            now = time.monotonic()

            if page_loaded and candidates:
                break

            if page_loaded:
                if loaded_since is None:
                    loaded_since = now
                elif now - loaded_since >= min(0.8, timeout):
                    break
            else:
                loaded_since = None

            remaining = discovery_deadline - now
            if remaining <= 0:
                break

            if wait_for(None, min(0.2, remaining)):
                return _native_search_result(
                    "browser_error",
                    query,
                    "Command cancelled.",
                )

        if (
            baseline.get("url") in (None, "", "about:blank")
            or baseline.get("ready_state") != "complete"
        ):
            return _native_search_result(
                "navigation_timeout",
                query,
                "The selected website did not finish loading before search-field inspection.",
            )

        selection, candidate = _choose_search_candidate(candidates)

        if selection == "not_found":
            return _native_search_result(
                "search_field_not_found",
                query,
                "No suitable native search field was found on the selected website.",
            )

        if selection == "ambiguous":
            return _native_search_result(
                "ambiguous_search_field",
                query,
                "Several equally suitable search fields were found; Flow did not choose one.",
                candidate_count=sum(
                    _score_search_candidate(item) is not None
                    for item in candidates
                ),
            )

        field_token = candidate.get("token")
        if not isinstance(field_token, str) or not field_token:
            return _native_search_result(
                "browser_error",
                query,
                "The selected search field could not be addressed safely.",
            )

        if not _focus_search_field(connection, field_marker, field_token):
            return _native_search_result(
                "search_submission_failed",
                query,
                "The selected native search field could not be focused.",
            )

        submitted = True
        _replace_search_text(connection, query)
        button = _choose_search_button(candidate.get("buttons") or [])

        if button and isinstance(button.get("token"), str):
            clicked = _click_search_button(
                connection,
                button_marker,
                button["token"],
            )

            if not clicked:
                _press_search_enter(connection)
        else:
            _press_search_enter(connection)

        deadline = time.monotonic() + timeout

        state_script = _script_with_search_query(
            _NATIVE_SEARCH_STATE_SCRIPT,
            query,
        )

        while True:
            if is_cancelled():
                return _native_search_result(
                    "browser_error",
                    query,
                    "Command cancelled.",
                )

            try:
                state_raw = connection.evaluate(state_script)

                if not isinstance(state_raw, str):
                    raise RuntimeError(
                        "Flow Chrome returned invalid search verification data."
                    )

                last_state = json.loads(state_raw)
                evidence = _search_verification_evidence(
                    baseline,
                    last_state,
                )

                if evidence["verified"]:
                    outcome = _native_search_result(
                        "search_completed",
                        query,
                        "The website's native search completed and results were verified.",
                        evidence=evidence["evidence"],
                    )
                    return outcome

                last_poll_error = None

            except Exception as error:
                last_poll_error = str(error)

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            if wait_for(None, min(0.2, remaining)):
                return _native_search_result(
                    "browser_error",
                    query,
                    "Command cancelled.",
                )

        navigation_pending = bool(
            last_state
            and last_state.get("url") != baseline.get("url")
            and last_state.get("ready_state") != "complete"
        )
        navigation_error = bool(
            last_poll_error
            and re.search(
                r"execution context|frame was detached|document was unloaded|navigation",
                last_poll_error,
                re.I,
            )
        )

        if navigation_pending or navigation_error:
            outcome = _native_search_result(
                "navigation_timeout",
                query,
                "The search was submitted, but the page did not become verifiable before the timeout.",
                error=last_poll_error,
            )
            return outcome

        if last_poll_error:
            outcome = _native_search_result(
                "browser_error",
                query,
                "The browser connection failed while verifying the native search.",
                error=last_poll_error,
            )
            return outcome

        outcome = _native_search_result(
            "search_attempted_unverified",
            query,
            "The website accepted the search action, but Flow could not verify search results.",
        )
        return outcome

    except Exception as error:
        status = "search_submission_failed" if submitted else "browser_error"
        outcome = _native_search_result(
            status,
            query,
            "Native website search failed.",
            error=str(error),
        )
        return outcome

    finally:
        if connection:
            try:
                _cleanup_search_markers(
                    connection,
                    field_marker,
                    button_marker,
                )
            except Exception as error:
                if outcome is not None:
                    outcome["cleanup_warning"] = (
                        "Temporary page locators could not be removed: "
                        + str(error)
                    )

            connection.close()


def scroll_current_page(direction="down", amount=600):
    """Scroll the currently visible webpage."""

    if direction not in ("up", "down"):
        return "Error: Direction must be up or down."

    if not isinstance(amount, int) or not 100 <= amount <= 2000:
        return "Error: Scroll amount must be between 100 and 2000."

    connection = None

    try:
        connection = connect_active_page()

        distance = amount if direction == "down" else -amount

        connection.evaluate(
            f"window.scrollBy(0, {distance})"
        )

        return f"Scrolled {direction} by {amount} pixels."

    except Exception as error:
        return f"Scroll failed: {error}"

    finally:
        if connection:
            connection.close()