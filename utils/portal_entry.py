"""本系統只能從入口網站進入。

放在獨立的模組：Streamlit Cloud 更新程式時不一定會重新載入已載入的 utils 模組，
新模組一定會被載入，所以入口網站的設定放在這裡。
"""
import importlib

import streamlit as st

import sso
from utils import sso_login

# 入口網站的通行證現在是 15 分鐘。雲端還留著舊版 sso（3 分鐘）時就地重新載入，
# 否則新通行證會被當成「效期異常」。重新載入是改同一個模組物件，sso_login 會看到新值。
if getattr(sso, "TOKEN_TTL", 0) < 900:
    importlib.reload(sso)

# 可以在 secrets 用 PORTAL_URL 改網址。
DEFAULT_PORTAL_URL = "https://civilianforcedashboard.streamlit.app/"


def portal_url(source=None) -> str:
    """入口網站網址。secrets 的 PORTAL_URL 要是 https 開頭才採用，否則用預設網址。"""
    if source is None:
        try:
            source = st.secrets
        except Exception:
            source = {}
    try:
        value = str(source["PORTAL_URL"] if "PORTAL_URL" in source else "").strip()
    except Exception:
        value = ""
    return value if value.startswith("https://") else DEFAULT_PORTAL_URL


def portal_only(secret=None) -> bool:
    """設好 SSO 密鑰時只能從入口網站進入。沒設好時保留密碼登入，免得大家都進不來。"""
    return bool(sso_login.read_secret() if secret is None else str(secret).strip())
