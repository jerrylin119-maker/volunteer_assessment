"""入口網站帶來的短期通行證。密碼登入與帳號表寫入都不走這裡。

密鑰是 secrets 的 SSO_SHARED_SECRET。沒有這項時，網址上的 sso 直接忽略。
查得到雲端帳號時，登入後的字典與密碼登入成功時相同；查不到才依通行證上的角色給範圍，
而且不會比通行證寫的更寬（分隊只看自己的分隊、大隊只看該大隊、民力科才看全部）。
"""
import threading
import time

import streamlit as st

import sso
from utils import cloud_accounts, db

EXPIRED_MSG = "入口網站的登入已過期，請重新登入"
# 本系統只能從入口網站進入。可以在 secrets 用 PORTAL_URL 改網址。
DEFAULT_PORTAL_URL = "https://civilianforcedashboard.streamlit.app/"
# 登入成功時只寫 session["user"]，與 app.py 的密碼登入相同。
_UNSPECIFIED_BATTALION = "（未指定大隊）"


class NonceStore:
    """用過的 nonce。通行證只有約 15 分鐘，過期的記項會丟掉，避免這份集合一直長大。"""

    def __init__(self, limit: int = 256, ttl: float = sso.TOKEN_TTL + sso.CLOCK_SKEW + 60):
        self.limit = limit
        self.ttl = ttl
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def consume(self, nonce: str, now: float | None = None) -> bool:
        """第一次看到回 True。同一個 nonce 再來就是重放，回 False。"""
        moment = time.time() if now is None else float(now)
        with self._lock:
            self._purge(moment)
            if nonce in self._seen:
                return False
            self._seen[nonce] = moment
            self._purge(moment)
            return True

    def _purge(self, now: float):
        expired = [key for key, seen in self._seen.items() if now - seen > self.ttl]
        for key in expired:
            del self._seen[key]
        while len(self._seen) > self.limit:
            oldest = min(self._seen, key=self._seen.get)
            del self._seen[oldest]


@st.cache_resource
def used_nonces() -> NonceStore:
    return NonceStore()


def read_secret(source=None) -> str:
    """讀 SSO_SHARED_SECRET。沒有 secrets、沒有這個鍵、或是空白，都當成沒設定。"""
    if source is None:
        try:
            source = st.secrets
        except Exception:
            return ""
    try:
        if "SSO_SHARED_SECRET" not in source:
            return ""
        value = source["SSO_SHARED_SECRET"]
    except Exception:
        return ""
    if value is None:
        return ""
    return str(value).strip()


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
    return bool(read_secret() if secret is None else str(secret).strip())


def load_accounts() -> dict | None:
    """雲端帳號表。沒設定或這次讀不到時回 None，呼叫端改依通行證決定範圍。"""
    if not cloud_accounts.enabled():
        return None
    try:
        return dict(cloud_accounts.fetch_accounts())
    except Exception:
        return None


def _fold(text) -> str:
    raw = "" if text is None else str(text)
    return raw.replace("\ufeff", "").replace(" ", "").replace("　", "").replace("台", "臺").strip()


def canonical_battalion(name: str) -> str:
    """把通行證上的大隊名稱對到本系統的大隊。對不到就留原字，不當成『全部』。"""
    raw = "" if name is None else str(name).strip()
    if not raw:
        return ""
    alias = cloud_accounts._alias().get("battalions", {})
    if raw in alias:
        return alias[raw]
    folded = _fold(raw)
    compact = folded.replace("義消", "")
    for key, val in alias.items():
        if _fold(key) == folded or _fold(val) == folded or _fold(val) == compact:
            return val
    try:
        rows = db.list_units()
    except Exception:
        rows = []
    hits = []
    for row in rows:
        if _fold(row["battalion"]) == folded and row["battalion"] not in hits:
            hits.append(row["battalion"])
    if len(hits) == 1:
        return hits[0]
    return raw


def _find_unit(raw: str) -> dict | None:
    info = db.get_unit(raw)
    if info:
        return info
    folded = _fold(raw)
    hits = [row for row in db.list_units() if _fold(row["name"]) == folded]
    if len(hits) == 1:
        return hits[0]
    return None


def resolve_unit_scope(claims: dict) -> tuple[list[str], str | None]:
    """分隊通行證只能落到自己的分隊。別名對到多個分隊時（例如知本）只留同一個大隊裡的那些。"""
    raw = str(claims.get("unit") or "").strip()
    if not raw:
        return [], None
    limit = canonical_battalion(claims.get("battalion") or "")

    def accept(names: list[str]) -> tuple[list[str], str | None]:
        kept = []
        for name in names:
            info = db.get_unit(name)
            if not info:
                continue
            if limit and info["battalion"] != limit:
                continue
            if name not in kept:
                kept.append(name)
        if not kept:
            return [], None
        home = db.get_unit(kept[0])["battalion"]
        if not limit:
            kept = [name for name in kept if db.get_unit(name)["battalion"] == home]
        return kept, home

    found = _find_unit(raw)
    if found:
        return accept([found["name"]])
    alias = cloud_accounts._alias().get("units", {})
    mapped = alias.get(raw)
    if mapped is None:
        folded = _fold(raw)
        for key, names in alias.items():
            if _fold(key) == folded:
                mapped = names
                break
    if mapped:
        return accept(list(mapped))
    return [], None


def user_from_claims(claims: dict) -> tuple[dict | None, str]:
    """帳號表沒有這個人時，範圍只從通行證來，不會升等。"""
    acct = str(claims.get("acct") or "")
    role = claims.get("role")
    if role == "admin":
        return {"account": acct, "role": "hq", "unit": None, "units": [], "battalion": None}, ""
    if role == "battalion":
        battalion = canonical_battalion(claims.get("battalion") or "") or canonical_battalion(claims.get("unit") or "")
        # 空字串在 list_units 會被當成全部，所以沒寫大隊時用一個對不到任何分隊的名稱。
        if not battalion:
            battalion = _UNSPECIFIED_BATTALION
        return {"account": acct, "role": "battalion", "unit": None, "units": [], "battalion": battalion}, ""
    if role == "unit":
        units, battalion = resolve_unit_scope(claims)
        if not units:
            raw = claims.get("unit") or ""
            return None, f"帳號所屬單位「{raw}」尚未對應到評核分隊,請聯絡管理員"
        return {"account": acct, "role": "unit", "unit": units[0], "units": units, "battalion": battalion}, ""
    return None, EXPIRED_MSG


def user_for_claims(claims: dict, accounts: dict | None) -> tuple[dict | None, str]:
    """查得到就走與密碼登入相同的 to_user；停用或對不到分隊時不改用通行證加範圍。"""
    acct = str(claims.get("acct") or "")
    if accounts is not None and acct in accounts:
        rec = accounts[acct]
        if rec.get("status") != "啟用":
            return None, "帳號或密碼錯誤"
        user, msg = cloud_accounts.to_user(rec)
        if not user:
            return None, msg or "帳號或密碼錯誤"
        return user, ""
    return user_from_claims(claims)


def authenticate(token: str, secret: str, store: NonceStore, accounts: dict | None,
                 now: float | None = None) -> dict:
    """驗通行證。密鑰空白時 ignored，不消費 nonce。失敗的 error 給登入頁顯示。"""
    if secret is None or not str(secret).strip():
        return {"user": None, "error": "", "ignored": True}
    try:
        claims = sso.verify_token(str(secret).strip(), token, now=now)
    except sso.TokenError:
        return {"user": None, "error": EXPIRED_MSG, "ignored": False}
    moment = time.time() if now is None else float(now)
    if not store.consume(str(claims["nonce"]), now=moment):
        return {"user": None, "error": EXPIRED_MSG, "ignored": False}
    user, msg = user_for_claims(claims, accounts)
    if not user:
        return {"user": None, "error": msg or EXPIRED_MSG, "ignored": False}
    return {"user": user, "error": "", "ignored": False}


def _has(params, key: str) -> bool:
    try:
        return key in params
    except Exception:
        return False


def _get(params, key: str) -> str:
    try:
        raw = params[key]
    except Exception:
        try:
            raw = params.get(key, "")
        except Exception:
            return ""
    if isinstance(raw, (list, tuple)):
        raw = raw[-1] if raw else ""
    return str(raw or "").strip()


def _delete(params, key: str):
    try:
        del params[key]
        return
    except Exception:
        pass
    try:
        params.pop(key, None)
    except Exception:
        pass


def handle(session, params, *, secret=None, store=None, accounts=None, now=None) -> tuple[str, bool]:
    """處理網址上的 sso。回傳（要顯示的錯誤, 是否剛處理過 sso）。

    不管驗過沒有，只要網址上有 sso 就會刪掉。已登入時不再驗第二次。
    """
    present = _has(params, "sso")
    token = _get(params, "sso") if present else ""
    notice = ""
    try:
        if present and not session.get("user"):
            if secret is None:
                secret = read_secret()
            if store is None:
                store = used_nonces()
            if accounts is None:
                accounts = load_accounts()
            if not token:
                outcome = {"user": None, "error": EXPIRED_MSG, "ignored": False}
            else:
                outcome = authenticate(token, secret, store, accounts, now=now)
            if outcome["user"]:
                session["user"] = outcome["user"]
            elif outcome["error"]:
                notice = outcome["error"]
    finally:
        if present:
            _delete(params, "sso")
    if session.get("user"):
        return "", present
    return notice, present
