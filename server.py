"""Loopback server for the naming workspace and its registry lookups."""
import argparse
import base64
from functools import lru_cache
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": "start.html", "/start.js": "start.js", "/start.css": "start.css",
          "/workspace": "index.html", "/app.js": "app.js", "/data.js": "data.js", "/style.css": "style.css",
          "/catalog.json": "catalog.json"}
DOWNLOAD_TYPES = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8",
                  ".json": "application/json; charset=utf-8",
                  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
BOOTSTRAP = "https://data.iana.org/rdap/dns.json"
ICANN = "https://lookup.icann.org/en"
COMPANIES_HOUSE = "https://api.company-information.service.gov.uk/search/companies"


def get_json(url, headers=None):
    request = Request(url, headers={"Accept": "application/json, application/rdap+json",
                                    "User-Agent": "BrandScreeningWorkspace/1.0", **(headers or {})})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            try:
                return error.code, json.load(error)
            except (ValueError, UnicodeError):
                return error.code, {}
    except (URLError, OSError, ValueError):
        return 0, {}


@lru_cache(maxsize=1)
def rdap_endpoints():
    status, data = get_json(BOOTSTRAP)
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("services"), list):
        raise RuntimeError("IANA lookup unavailable")
    return {
        suffix: endpoint
        for suffixes, endpoints in data["services"]
        if (endpoint := next((url for url in endpoints if url.startswith("https://")), None))
        for suffix in suffixes
    }


def domain_result(domain):
    suffix = domain.rsplit(".", 1)[1]
    try:
        endpoint = rdap_endpoints().get(suffix)
    except RuntimeError:
        endpoint = {"com": "https://rdap.verisign.com/com/v1/",
                    "net": "https://rdap.verisign.com/net/v1/"}.get(suffix)
    if not endpoint:
        if suffix == "co":
            return {"status": "Unverified", "source": "https://registry.co/list-of-registrars/",
                    "notes": "No .co RDAP endpoint in the IANA registry. Confirm availability and pricing with a .co registrar."}
        return {"status": "Unverified", "source": ICANN,
                "notes": "RDAP endpoint unavailable. Check with a registrar."}

    source = f"{endpoint.rstrip('/')}/domain/{domain}"
    code, data = get_json(source)
    if code == 429:  # one short retry; long registry blocks are reported as Unverified
        time.sleep(5)
        code, data = get_json(source)
    if not isinstance(data, dict):
        data = {}
    recorded_domain = str(data.get("ldhName", "")).lower().rstrip(".")
    if code == 200 and recorded_domain == domain and data.get("objectClassName") == "domain":
        return {"status": "Taken", "source": source, "notes": "Authoritative RDAP registration record found.",
                "record": str(data.get("handle", ""))}
    # Verisign (.com/.net) answers 404 with an empty body; others include errorCode 404.
    if code == 404 and (not data or data.get("errorCode") == 404):
        return {"status": "No registration record", "source": source,
                "notes": "RDAP returned no registration record. Confirm availability, pricing and eligibility with a registrar."}
    return {"status": "Unverified", "source": source,
            "notes": f"Lookup inconclusive ({code or 'connection failed'}). Check with a registrar."}


def company_result(name):
    key = os.environ.get("COMPANIES_HOUSE_API_KEY", "").strip()
    if not key:
        return {"configured": False, "notes": "Set COMPANIES_HOUSE_API_KEY to enable this lookup."}
    auth = base64.b64encode(f"{key}:".encode()).decode()
    query = f"{COMPANIES_HOUSE}?{urlencode({'q': name, 'items_per_page': 20})}"
    code, data = get_json(query, {"Authorization": f"Basic {auth}"})
    source = f"https://find-and-update.company-information.service.gov.uk/search/companies?q={quote(name)}"
    if code != 200 or not isinstance(data, dict) or not isinstance(data.get("items", []), list):
        return {"configured": True, "source": source,
                "notes": f"Companies House lookup inconclusive ({code or 'connection failed'})."}
    matches = []
    for item in data.get("items", []):
        number = str(item.get("company_number", ""))
        if not re.fullmatch(r"[A-Za-z0-9]+", number):
            continue
        matches.append({"name": item.get("title", ""), "number": number,
                        "status": item.get("company_status", ""),
                        "url": f"https://find-and-update.company-information.service.gov.uk/company/{number}"})
    return {"configured": True, "source": source, "matches": matches,
            "total": data.get("total_results", len(matches))}


class WorkspaceHandler(BaseHTTPRequestHandler):
    def respond(self, status, body, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        self.respond(status, json.dumps(data).encode(), "application/json; charset=utf-8")

    def loopback(self):
        """Local mode: only loopback Host headers. Public mode: require the APP_PASSWORD."""
        if getattr(self.server, "public", False) and not getattr(self.server, "require_password", True):
            return True  # hosted without a password: any Host is allowed
        if getattr(self.server, "public", False) and getattr(self.server, "require_password", True):
            password = os.environ.get("APP_PASSWORD", "")
            try:
                scheme, _, token = self.headers.get("Authorization", "").partition(" ")
                supplied = base64.b64decode(token).decode().partition(":")[2] if scheme == "Basic" else ""
            except (ValueError, UnicodeError):
                supplied = ""
            if password and hmac.compare_digest(supplied.encode(), password.encode()):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Brand Research", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.headers.get("Host") not in hosts:
            self.send_json(403, {"error": "Use the loopback URL printed by the server."})
            return False
        return True

    def do_POST(self):
        if not self.loopback():
            return
        # Only this page may start a paid run: same-origin JSON requests.
        origin = self.headers.get("Origin", "")
        hosts = {self.headers.get("Host"), self.headers.get("X-Forwarded-Host")} - {None}
        if urlsplit(origin).netloc not in hosts or \
                not self.headers.get("Content-Type", "").startswith("application/json"):
            self.send_json(403, {"error": "Start runs from the local form."})
            return
        if urlsplit(self.path).path != "/api/run":
            self.send_json(404, {"error": "Not found."})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= 20000:
            self.send_json(400, {"error": "Invalid form."})
            return
        import runner
        try:
            run_id = runner.start(json.loads(self.rfile.read(length)))
        except (ValueError, OSError) as error:
            self.send_json(400, {"error": str(error)})
            return
        self.send_json(200, {"id": run_id})

    def do_GET(self):
        if not self.loopback():
            return
        url = urlsplit(self.path)
        if url.path in ASSETS:
            filename = ASSETS[url.path]
            kind = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
                    ".json": "application/json"}[Path(filename).suffix]
            self.respond(200, (ROOT / filename).read_bytes(), f"{kind}; charset=utf-8")
            return

        query = parse_qs(url.query)
        if url.path == "/api/domain":
            domain = query.get("name", [""])[0].lower()
            if not re.fullmatch(r"[a-z]{3,11}(?:\.[a-z0-9-]{2,63}){1,2}", domain):
                self.send_json(400, {"error": "Enter a valid brand domain."})
                return
            self.send_json(200, domain_result(domain))
        elif url.path == "/api/companies-house":
            name = query.get("name", [""])[0]
            if not re.fullmatch(r"[a-zA-Z]{3,8}", name):
                self.send_json(400, {"error": "Enter a 3–8 letter brand name."})
                return
            self.send_json(200, company_result(name))
        elif url.path in {"/api/config", "/api/run", "/api/download"}:
            import runner
            try:
                if url.path == "/api/config":
                    self.send_json(200, runner.config())
                elif url.path == "/api/run":
                    self.send_json(200, runner.status(query.get("id", [""])[0]))
                else:
                    path = runner.download_path(query.get("id", [""])[0], query.get("file", [""])[0])
                    self.respond(200, path.read_bytes(), DOWNLOAD_TYPES[path.suffix],
                                 None if query.get("inline") else path.name)
            except ValueError as error:
                self.send_json(404, {"error": str(error)})
        else:
            self.send_json(404, {"error": "Not found."})


if __name__ == "__main__":
    from providers import load_environment

    load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                        help="Use 0.0.0.0 only for hosting, together with APP_PASSWORD")
    args = parser.parse_args()
    public = args.host not in {"127.0.0.1", "localhost"}
    # REQUIRE_PASSWORD=false opens the hosted app to anyone with the link.
    require_password = os.environ.get("REQUIRE_PASSWORD", "true").lower() != "false"
    if public and require_password and len(os.environ.get("APP_PASSWORD", "")) < 8:
        raise SystemExit("Set APP_PASSWORD (at least 8 characters) before serving on a public address.")
    with ThreadingHTTPServer((args.host, args.port), WorkspaceHandler) as server:
        server.public = public
        server.require_password = require_password
        print(f"Open http://{'127.0.0.1' if not public else args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
