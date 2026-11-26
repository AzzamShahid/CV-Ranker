"""Modular authentication and identity provider for TextileHR.

Supports:
- "local" (default): Zero-config single-operator mode for local development and offline benchmarking.
  All requests are mapped to a default operator identity ("local_operator", role="admin").
- "token": Bearer token / API key authentication.
- "header": Upstream reverse-proxy identity (e.g. X-User-Id, X-Forwarded-User) with trusted proxy IP validation.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from typing import Optional
from fastapi import HTTPException, Request


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    role: str = "operator"  # "admin" or "operator"
    auth_mode: str = "local"
    display_name: str = "Local Operator"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class AuthProvider:
    def __init__(self):
        self.mode = os.getenv("TEXTILEHR_AUTH_MODE", "local").strip().lower()
        self.api_tokens: dict[str, str] = {}
        raw_tokens = os.getenv("TEXTILEHR_API_TOKENS", "").strip()
        if raw_tokens:
            for pair in raw_tokens.split(","):
                if ":" in pair:
                    tok, uid = pair.split(":", 1)
                    self.api_tokens[tok.strip()] = uid.strip()

        # Trusted proxy CIDRs/IPs for reverse-proxy deployments
        self.trusted_proxies: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        raw_proxies = os.getenv("TEXTILEHR_TRUSTED_PROXIES", "").strip()
        if raw_proxies:
            for item in raw_proxies.split(","):
                item = item.strip()
                if item:
                    try:
                        self.trusted_proxies.append(ipaddress.ip_network(item, strict=False))
                    except ValueError:
                        pass

    def is_proxy_trusted(self, client_ip: str) -> bool:
        if not client_ip:
            return False
        try:
            ip = ipaddress.ip_address(client_ip)
            if ip.is_loopback:
                return True
            return any(ip in net for net in self.trusted_proxies)
        except ValueError:
            return False

    def authenticate(self, request: Request, session_user: Optional[str] = None) -> AuthUser:
        if self.mode == "local":
            return AuthUser(
                user_id="local_operator",
                role="admin",
                auth_mode="local",
                display_name="Local Operator"
            )

        if self.mode == "header":
            client_ip = request.client.host if request.client else ""
            if not self.is_proxy_trusted(client_ip):
                raise HTTPException(403, "Untrusted proxy connection")
            user_id = request.headers.get("x-user-id") or request.headers.get("x-forwarded-user")
            if not user_id:
                raise HTTPException(401, "Missing upstream identity headers")
            role = request.headers.get("x-user-role", "operator")
            name = request.headers.get("x-user-name", user_id)
            return AuthUser(user_id=user_id.strip(), role=role.strip(), auth_mode="header", display_name=name.strip())

        if self.mode == "token":
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
                if token in self.api_tokens:
                    user_id = self.api_tokens[token]
                    return AuthUser(user_id=user_id, role="operator", auth_mode="token", display_name=user_id)
            raise HTTPException(401, "Invalid or missing Bearer token")

        return AuthUser(user_id="local_operator", role="admin", auth_mode="local", display_name="Local Operator")


_provider: AuthProvider | None = None


def get_auth_provider() -> AuthProvider:
    global _provider
    if _provider is None:
        _provider = AuthProvider()
    return _provider
