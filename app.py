import argparse
import json
import mimetypes
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from salad.service import Service
from salad.store import Busy, Store

ROOT = Path(__file__).resolve().parent


def create_server(store, port=8765, *, serve_origin=None, serve_user=None, headless_login=False):
    if serve_origin:
        origin = urlsplit(serve_origin)
        if (origin.scheme != "https" or not origin.hostname or origin.username
                or origin.path or origin.query or origin.fragment or not serve_user):
            raise ValueError("Tailscale access requires an HTTPS origin and a login name.")
    elif serve_user:
        raise ValueError("A Tailscale login name requires a Serve origin.")
    service = Service(store, headless_login=headless_login)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send(self, code, body, content_type="application/json; charset=utf-8"):
            payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(payload)

        def allowed(self, mutation=False):
            host = self.headers.get("Host", "")
            if serve_origin:
                if host != origin.netloc or self.headers.get_all("Tailscale-User-Login") != [serve_user]:
                    return False
                expected_origin = serve_origin
            elif host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
                expected_origin = f"http://{host}"
            else:
                return False
            if not mutation:
                return True
            return (self.headers.get("Origin") == expected_origin and
                    secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), token) and
                    self.headers.get("Content-Type", "").split(";")[0] == "application/json")

        def do_GET(self):
            if not self.allowed():
                return self.send(403, {"error": "이 PC의 주소로 접속해 주세요."})
            if self.path == "/api/state":
                return self.send(200, {**service.state(), "token": token})
            assets = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}
            if self.path not in assets:
                return self.send(404, {"error": "페이지를 찾지 못했어요."})
            path = ROOT / "web" / assets[self.path]
            return self.send(200, path.read_bytes(), (mimetypes.guess_type(path)[0] or "text/plain") + "; charset=utf-8")

        def do_POST(self):
            if not self.allowed(True):
                return self.send(403, {"error": "화면을 새로고침한 뒤 다시 시도해 주세요."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192:
                    raise ValueError("요청 크기가 올바르지 않아요.")
                value = json.loads(self.rfile.read(size))
                if not isinstance(value, dict):
                    raise ValueError("요청 형식이 올바르지 않아요.")
                if self.path == "/api/settings":
                    return self.send(200, {"settings": service.save_settings(value)})
                if self.path == "/api/credentials":
                    return self.send(200, {"credentials_saved": service.save_credentials(value)})
                if self.path == "/api/auth-preferences":
                    return self.send(200, {"auth_preferences": service.save_auth_preferences(value)})
                if self.path == "/api/login" and value:
                    if set(value) != {"username", "password", "remember"} or type(value["remember"]) is not bool:
                        raise ValueError("로그인 입력값을 확인해 주세요.")
                    credentials = service.validate_credentials({"username": value["username"], "password": value["password"]})
                    run_id = service.start_job("login", login_credentials=credentials, remember_login=value["remember"])
                    return self.send(202, {"run_id": run_id})
                if self.path in ("/api/login", "/api/auth-check", "/api/check", "/api/run", "/api/status", "/api/cancel"):
                    if self.path in ("/api/run", "/api/cancel") and value.get("confirm") is not True:
                        raise ValueError("실제 신청 내용을 확인해 주세요.")
                    return self.send(202, {"run_id": service.start_job(self.path.removeprefix("/api/"),
                        dates=value.get("dates"),day=value.get("date"),order_id=value.get("order_id"))})
                return self.send(404, {"error": "알 수 없는 작업이에요."})
            except Busy as exc:
                return self.send(409, {"error": str(exc)})
            except (ValueError, TypeError) as exc:
                return self.send(400, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.service = service
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--serve-origin", help="HTTPS origin for the local Tailscale Serve proxy")
    parser.add_argument("--serve-user", help="Allowed Tailscale login name")
    parser.add_argument("--headless-login", action="store_true")
    args = parser.parse_args()
    store = Store(args.data_dir / "state.sqlite3")
    # Bind before recovering jobs: a second instance must not reset a live job.
    server = create_server(store, args.port, serve_origin=args.serve_origin,
                           serve_user=args.serve_user, headless_login=args.headless_login)
    store.recover_runs()
    threading.Thread(target=server.service.scheduler, daemon=True).start()
    print(f"Local: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.service.stopping.set()
        server.server_close()


if __name__ == "__main__":
    main()
