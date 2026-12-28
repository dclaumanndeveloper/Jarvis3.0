"""Desktop OAuth PKCE callback and strict OS-vault storage; no plaintext fallback."""

import base64
import hashlib
import importlib
import json
import math
import re
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from .calendar_providers import AUTH_URLS, PROVIDERS, scopes


def validate_connection(value, provider):
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "provider",
            "writable",
            "expires_at",
            "access_token",
            "refresh_token",
            "client_id",
            "client_secret",
            "subject",
            "label",
        }
        or value.get("provider") != provider
        or type(value.get("writable")) is not bool
        or type(value.get("expires_at")) not in (int, float)
        or not math.isfinite(value["expires_at"])
    ):
        raise ValueError("Conexão salva inválida.")
    for key, maximum in (
        ("access_token", 8192),
        ("refresh_token", 8192),
        ("client_id", 300),
        ("client_secret", 500),
        ("subject", 256),
        ("label", 300),
    ):
        if not isinstance(value.get(key), str) or len(value[key]) > maximum:
            raise ValueError("Conexão salva inválida.")
    if not value["access_token"] or not value["subject"] or not value["label"]:
        raise ValueError("Conexão salva incompleta.")
    return value


class CalendarVault:
    def __init__(self, workspace):
        self.service = (
            "Jarvis3.Calendars." + hashlib.sha256(str(workspace.resolve()).encode()).hexdigest()
        )

    @staticmethod
    def backend():
        modules = {
            "win32": ("keyring.backends.Windows", "WinVaultKeyring"),
            "darwin": ("keyring.backends.macOS", "Keyring"),
            "linux": ("keyring.backends.SecretService", "Keyring"),
        }
        if sys.platform not in modules:
            raise ValueError("Cofre seguro indisponível nesta plataforma.")
        module, name = modules[sys.platform]
        try:
            backend = getattr(importlib.import_module(module), name)()
            if backend.priority <= 0:
                raise ValueError("Cofre bloqueado.")
            return backend
        except Exception:
            raise ValueError(
                "Cofre indisponível/bloqueado. Instale extra calendars e habilite o cofre. "
                "Sem arquivo de tokens."
            ) from None

    def load(self, provider):
        backend = self.backend()
        manifest = self._manifest(backend, provider)
        if manifest is None or manifest["active"] is None:
            raise ValueError("Conexão salva ausente; conecte a conta.")
        return validate_connection(
            json.loads(self._raw(backend, provider, manifest["active"])), provider
        )

    def _name(self, provider, suffix):
        if provider not in PROVIDERS:
            raise ValueError("Provedor inválido.")
        return self.service + "." + provider + "." + suffix

    def _manifest(self, backend, provider):
        raw = backend.get_password(self._name(provider, "manifest"), provider)
        if raw is None:
            return None
        if len(raw) > 2000:
            raise ValueError("Manifesto do cofre inválido.")
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or set(value) != {"version", "active", "retired", "pending"}
            or value["version"] != 1
            or not isinstance(value["retired"], list)
            or len(value["retired"]) > 2
        ):
            raise ValueError("Manifesto do cofre inválido.")
        for group in [value["active"], value["pending"], *value["retired"]]:
            if group is None:
                continue
            if (
                not isinstance(group, dict)
                or set(group) != {"generation", "count", "sha256"}
                or not isinstance(group["generation"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", group["generation"])
                or type(group["count"]) is not int
                or not 1 <= group["count"] <= 64
                or not isinstance(group["sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", group["sha256"])
            ):
                raise ValueError("Partes do cofre inválidas.")
        return value

    def _raw(self, backend, provider, group):
        parts = [
            backend.get_password(self._name(provider, group["generation"] + f".{i}"), provider)
            for i in range(group["count"])
        ]
        if any(not isinstance(part, str) or len(part) > 500 for part in parts):
            raise ValueError("Conexão parcialmente gravada no cofre.")
        raw = "".join(parts)
        if hashlib.sha256(raw.encode()).hexdigest() != group["sha256"]:
            raise ValueError("Integridade do cofre não confirmada.")
        return raw

    def _delete_group(self, backend, provider, group):
        for i in range(group["count"]):
            name = self._name(provider, group["generation"] + f".{i}")
            if backend.get_password(name, provider) is not None:
                backend.delete_password(name, provider)
            if backend.get_password(name, provider) is not None:
                raise ValueError("Remoção do cofre não confirmada.")

    def save(self, provider, value):
        validate_connection(value, provider)
        backend = self.backend()
        raw = json.dumps(value)
        if len(raw) > 32000:
            raise ValueError("Conexão excede limite do cofre.")
        old = self._manifest(backend, provider)
        if old:
            for retired in [old["pending"], *old["retired"]]:
                if retired is not None:
                    self._delete_group(backend, provider, retired)
        generation, chunks = (
            secrets.token_hex(16),
            [raw[i : i + 500] for i in range(0, len(raw), 500)],
        )
        group = {
            "generation": generation,
            "count": len(chunks),
            "sha256": hashlib.sha256(raw.encode()).hexdigest(),
        }
        name = self._name(provider, "manifest")
        pending = {
            "version": 1,
            "active": old["active"] if old else None,
            "pending": group,
            "retired": [],
        }
        backend.set_password(name, provider, json.dumps(pending))
        if self._manifest(backend, provider) != pending:
            raise ValueError("Reserva no cofre não confirmada.")
        for i, part in enumerate(chunks):
            backend.set_password(self._name(provider, generation + f".{i}"), provider, part)
        if self._raw(backend, provider, group) != raw:
            raise ValueError("Gravação no cofre não confirmada.")
        manifest = {
            "version": 1,
            "active": group,
            "pending": None,
            "retired": [old["active"]] if old and old["active"] is not None else [],
        }
        backend.set_password(name, provider, json.dumps(manifest))
        if self._manifest(backend, provider) != manifest:
            raise ValueError("Manifesto do cofre não confirmado.")
        for retired in manifest["retired"]:
            self._delete_group(backend, provider, retired)
        manifest["retired"] = []
        backend.set_password(name, provider, json.dumps(manifest))
        if self.load(provider) != value:
            raise ValueError("Conexão no cofre não verificada.")

    def forget(self, provider):
        backend = self.backend()
        manifest = self._manifest(backend, provider)
        if manifest:
            for group in [manifest["active"], manifest["pending"], *manifest["retired"]]:
                if group is not None:
                    self._delete_group(backend, provider, group)
            backend.delete_password(self._name(provider, "manifest"), provider)
        if self._manifest(backend, provider) is not None:
            raise ValueError("Remoção do cofre não confirmada.")


class OAuthCallback:
    def __init__(self, provider, config, *, scope=None, message=None):
        if provider not in PROVIDERS:
            raise ValueError("Provedor inválido.")
        self.state, self.verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        self.code, self.denied = None, False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *args):
                pass

            def do_GET(self):
                valid = False
                try:
                    route = urlsplit(self.path)
                    query = parse_qs(route.query, max_num_fields=12)
                    valid = (
                        len(self.path) <= 8192
                        and route.path == "/oauth/callback"
                        and self.headers.get("Host") == outer.host
                        and len(query.get("state", [])) == 1
                        and secrets.compare_digest(query["state"][0], outer.state)
                        and outer.code is None
                        and not outer.denied
                    )
                    if valid and len(query.get("error", [])) == 1:
                        outer.denied = True
                    elif (
                        valid and len(query.get("code", [])) == 1 and len(query["code"][0]) <= 4096
                    ):
                        outer.code = query["code"][0]
                    else:
                        valid = False
                except (ValueError, TypeError):
                    valid = False
                self.send_response(200 if valid else 400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'none'")
                self.end_headers()
                self.wfile.write(
                    (message or "Retorne ao Jarvis. Nenhum evento foi alterado por este login.").encode()
                )

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.2
        host = "127.0.0.1" if provider == "google" else "localhost"
        self.host = f"{host}:{self.server.server_port}"
        self.redirect_uri = f"http://{self.host}/oauth/callback"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        parameters = {
            "client_id": config["client_id"],
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": scope or scopes(provider, config["writable"]),
            "state": self.state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "consent select_account" if provider == "google" else "select_account",
        }
        if provider == "google":
            parameters["access_type"] = "offline"
        self.url = AUTH_URLS[provider] + "?" + urlencode(parameters)

    def wait(self, cancel):
        deadline = time.monotonic() + 300
        try:
            while (
                not cancel.is_set()
                and time.monotonic() < deadline
                and not self.code
                and not self.denied
            ):
                self.server.handle_request()
            if cancel.is_set() or not self.code or self.denied:
                raise ValueError("OAuth cancelado, recusado ou expirado.")
            return self.code
        finally:
            self.server.server_close()
