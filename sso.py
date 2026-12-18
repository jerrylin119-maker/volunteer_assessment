"""義消系統之間的短期登入通行證。

其他 Streamlit 系統把這個檔案原樣複製過去就能驗證。
Google Apps Script 沒有辦法匯入 Python，請照 README 的「統一登入通行證」一節自行實作；
本檔最下方的 TEST_VECTOR 是對答案用的，兩邊算出來的字串必須相同。

通行證格式（中間恰好一個點）：

    base64url(JSON) + "." + base64url(HMAC-SHA256(密鑰, 第一段字串))

簽章的輸入是「第一段 base64url 字串」本身（ASCII），不是解開後的 JSON。
這樣驗證時先對字串算簽章，過了再解 JSON，不必先重排出一模一樣的 JSON。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

ISSUER = "portal"
TOKEN_TTL = 900  # 15 分鐘：入口網站頁面放著一陣子再點也能進
CLOCK_SKEW = 30
ROLES = ("unit", "battalion", "admin")
# JSON 鍵的順序固定。Python 與 Apps Script 都要照這個順序，不能依字母重排。
PAYLOAD_KEYS = ("acct", "unit", "role", "battalion", "exp", "nonce", "iss")


class TokenError(Exception):
    """通行證無法使用（過期、遭改動、格式不對）。"""


def b64url_encode(data: bytes) -> str:
    """base64url，不加尾端的 =。"""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)


def canonical_json(payload: dict) -> str:
    """固定鍵序、沒有空白、中文維持 UTF-8（不寫成 \\uXXXX）。"""
    ordered = {key: payload[key] for key in PAYLOAD_KEYS}
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


def _require_secret(secret: str) -> str:
    text = "" if secret is None else str(secret).strip()
    if not text:
        raise TokenError("缺少共用密鑰")
    return text


def public_claims(identity: dict, exp: int, nonce: str) -> dict:
    role = str(identity.get("role") or "")
    if role not in ROLES:
        raise TokenError("角色不正確")
    acct = str(identity.get("acct") or "")
    if not acct:
        raise TokenError("缺少帳號")
    if not str(nonce or ""):
        raise TokenError("缺少 nonce")
    if isinstance(exp, bool) or not isinstance(exp, int):
        raise TokenError("exp 必須是整數秒")
    return {
        "acct": acct,
        "unit": str(identity.get("unit") or ""),
        "role": role,
        "battalion": str(identity.get("battalion") or ""),
        "exp": exp,
        "nonce": str(nonce),
        "iss": ISSUER,
    }


def sign_token(secret: str, identity: dict, *, now: float | None = None, nonce: str | None = None,
               ttl: int = TOKEN_TTL) -> str:
    """簽一張通行證。now 是 Unix 秒；沒給就用現在。效期是 now 的整數秒 + ttl（預設 900，即 15 分鐘）。"""
    key = _require_secret(secret)
    issued = time.time() if now is None else float(now)
    exp = int(issued) + int(ttl)
    claims = public_claims(identity, exp, nonce or secrets.token_urlsafe(12))
    payload_b64 = b64url_encode(canonical_json(claims).encode("utf-8"))
    signature = hmac.new(key.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return payload_b64 + "." + b64url_encode(signature)


def verify_token(secret: str, token: str, *, now: float | None = None) -> dict:
    """驗通行證。成功回傳 claims；失敗丟 TokenError。now 是 Unix 秒。"""
    key = _require_secret(secret)
    text = "" if token is None else str(token).strip()
    parts = text.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise TokenError("格式錯誤")
    payload_b64, sig = parts
    if any(ch in payload_b64 + sig for ch in "+/="):
        raise TokenError("格式錯誤")
    expected = b64url_encode(hmac.new(key.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest())
    try:
        match = hmac.compare_digest(expected, sig)
    except Exception:
        match = False
    if not match:
        raise TokenError("簽章不符")
    try:
        raw = b64url_decode(payload_b64).decode("utf-8")
        data = json.loads(raw)
    except Exception as exc:
        raise TokenError("內容無法讀取") from exc
    if not isinstance(data, dict):
        raise TokenError("內容無法讀取")
    if list(data.keys()) != list(PAYLOAD_KEYS):
        raise TokenError("欄位不正確")
    claims = public_claims(data, data.get("exp"), data.get("nonce"))
    if data.get("iss") != ISSUER or any(data.get(k) != claims[k] for k in PAYLOAD_KEYS):
        raise TokenError("內容不正確")
    now_s = time.time() if now is None else float(now)
    if now_s > claims["exp"] + CLOCK_SKEW:
        raise TokenError("已過期")
    if claims["exp"] > now_s + TOKEN_TTL + CLOCK_SKEW:
        raise TokenError("效期異常")
    return claims


def append_sso(url: str, token: str) -> str:
    """在網址後面加上 ?sso= 或 &sso=。原本已有的 sso 參數會被換掉。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit((url or "").strip())
    if not parts.scheme or not parts.netloc:
        raise TokenError("網址不正確")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "sso"]
    query.append(("sso", token))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


# 公開的對答案範例。密鑰是假的，只用來確認 Python 與 Apps Script 演算法一致。
# 這組字串是寫死的：改了編碼或簽章方式，測試會失敗，不能跟著程式一起變。
TEST_VECTOR_SECRET = "sso-test-secret"
TEST_VECTOR_JSON = (
    '{"acct":"demo-unit","unit":"臺東分隊","role":"unit","battalion":"臺東大隊",'
    '"exp":1893456000,"nonce":"n-test-vector-1","iss":"portal"}'
)
TEST_VECTOR_TOKEN = (
    "eyJhY2N0IjoiZGVtby11bml0IiwidW5pdCI6IuiHuuadseWIhumaiiIsInJvbGUiOiJ1bml0Iiwi"
    "YmF0dGFsaW9uIjoi6Ie65p2x5aSn6ZqKIiwiZXhwIjoxODkzNDU2MDAwLCJub25jZSI6Im4tdGVz"
    "dC12ZWN0b3ItMSIsImlzcyI6InBvcnRhbCJ9.uoEucRWMk3W5iJZtnuiwzE79Yd6_dQnyiPkOg1zHyW4"
)
TEST_VECTOR = {
    "secret": TEST_VECTOR_SECRET,
    "now": 1893456000 - TOKEN_TTL,
    "claims": {
        "acct": "demo-unit",
        "unit": "臺東分隊",
        "role": "unit",
        "battalion": "臺東大隊",
        "exp": 1893456000,
        "nonce": "n-test-vector-1",
        "iss": ISSUER,
    },
    "json": TEST_VECTOR_JSON,
    "token": TEST_VECTOR_TOKEN,
}
