import json
import time
import socket
import struct
import base64
import secrets
import subprocess
import ipaddress
import urllib.request
import urllib.parse
import requests

from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse, urljoin


DEBUG_PORT = 9222
DEBUG_HOST = "127.0.0.1"
DEBUG_URL = f"http://{DEBUG_HOST}:{DEBUG_PORT}"

LOCAL_APP_DATA = Path(
    __import__("os").environ.get("LOCALAPPDATA", str(Path.home()))
)

RESEARCH_PROFILE = LOCAL_APP_DATA / "Skydive" / "ResearchChrome"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)


# --------------------------------------------------
# CHROME RESEARCH ENGINE
# --------------------------------------------------

def ensure_research_chrome():

    try:
        response = requests.get(
            f"{DEBUG_URL}/json/version",
            timeout=2
        )

        if response.status_code == 200:
            return True

    except requests.RequestException:
        pass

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

    subprocess.Popen(
        [
            str(chrome),
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={RESEARCH_PROFILE}",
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

        try:
            response = requests.get(
                f"{DEBUG_URL}/json/version",
                timeout=2
            )

            if response.status_code == 200:
                return True

        except requests.RequestException:
            pass

    raise RuntimeError("Research Chrome failed to start.")


# --------------------------------------------------
# CREATE NEW RESEARCH TAB
# --------------------------------------------------

def create_tab(url):

    encoded_url = urllib.parse.quote(url, safe="")
    endpoint = f"{DEBUG_URL}/json/new?{encoded_url}"

    request = urllib.request.Request(
        endpoint,
        method="PUT"
    )

    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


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

        ensure_research_chrome()

        search_url = (
            "https://www.google.com/search?q="
            + urllib.parse.quote_plus(query.strip())
            + "&udm=14"
        )

        target = create_tab(search_url)

        connection = CDPConnection(
            target["webSocketDebuggerUrl"]
        )

        connection.command("Page.enable")
        connection.command("Runtime.enable")

        time.sleep(4)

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

        raw = connection.evaluate(expression)

        if not isinstance(raw, str):
            return "Google did not return readable search results."

        data = json.loads(raw)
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