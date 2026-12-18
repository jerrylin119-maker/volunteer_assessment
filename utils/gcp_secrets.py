"""從 secrets 取得 Google 服務帳戶金鑰。

金鑰可以放在 [GOOGLE_SERVICE_ACCOUNT],或與入口網站相同寫法的 [case_registry.service_account]。
"""
import json

import streamlit as st

ACCOUNT_KEYS = {"type", "project_id", "private_key_id", "private_key", "client_email", "client_id",
                "auth_uri", "token_uri", "auth_provider_x509_cert_url", "client_x509_cert_url",
                "universe_domain"}


def as_dict(v) -> dict:
    if not v:
        return {}
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return {}
    try:
        return dict(v)
    except (TypeError, ValueError):
        return {}


def sections() -> list[dict]:
    """可能放金鑰(或被 TOML 歸進去的其他設定)的區段,依優先順序。"""
    try:
        registry = as_dict(st.secrets.get("case_registry"))
        return [as_dict(st.secrets.get("GOOGLE_SERVICE_ACCOUNT")), as_dict(registry.get("service_account")),
                registry]
    except Exception:
        return []


def service_account() -> dict | None:
    for src in sections()[:2]:
        info = {k: v for k, v in src.items() if k in ACCOUNT_KEYS}
        if info.get("client_email") and info.get("private_key"):
            return info
    return None


def setting(name: str):
    """讀一般設定;寫在金鑰區段之後被歸進該區段的也找得到。"""
    try:
        value = st.secrets.get(name)
    except Exception:
        value = None
    for src in sections():
        value = value or src.get(name)
    return value
