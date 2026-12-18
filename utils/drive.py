"""Google Drive 串接:找出每個分隊、每個評核項次對應的 Drive 資料夾,提供連結與唯讀檔案清單。

系統不經手檔案內容(服務帳戶沒有儲存配額,無法在個人 Google 帳號底下建立有內容的檔案),
分隊直接在 Drive 資料夾裡上傳與管理,本系統只負責找到正確的資料夾並顯示連結。

資料夾結構(沿用現有):
  縣局根資料夾 / 大隊 / 115年度義勇消防組織評核資料(分隊名稱) / 01_編組狀況 ...
資料夾以名稱比對,不需要維護 ID 對照表。啟用方式見 README「串接 Google Drive」。
"""
import json

import streamlit as st

from utils import db

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"

# 評核項次 → 資料夾名稱關鍵字(依序比對,第一個符合的即採用)與新建資料夾時的名稱
ITEM_FOLDERS = {
    "一": (["編組"], "01_編組狀況"),
    "二": (["協勤民力資訊"], "02_協勤民力資訊系統建置"),
    "三": (["訓練"], "03_專業與常年訓練"),
    "四": (["協勤情形"], "04_協勤情形"),
    "五": (["裝備器材"], "05_裝備器材操作維護"),
    "六": (["爭取經費"], "06_全年度爭取經費"),
    "七": (["監督管理"], "07_監督管理情形"),
    "八": (["重大工作", "配合本局"], "08_配合本局年度重大工作"),
}


# 縣局「115義消評核」根資料夾。secrets 沒設定 DRIVE_ROOT_FOLDER_ID 時使用這個預設值。
DEFAULT_ROOT_FOLDER_ID = "16F_S0IIr5ssYHuI8_JBYmpxbKqkaHN0l"
_ACCOUNT_KEYS = {"type", "project_id", "private_key_id", "private_key", "client_email", "client_id",
                 "auth_uri", "token_uri", "auth_provider_x509_cert_url", "client_x509_cert_url",
                 "universe_domain"}


def _as_dict(v) -> dict:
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


def _account_sources() -> list[dict]:
    """可能放服務帳戶金鑰的位置:[GOOGLE_SERVICE_ACCOUNT] 優先,
    其次是與入口網站相同寫法的 [case_registry.service_account]。"""
    try:
        registry = _as_dict(st.secrets.get("case_registry"))
        return [_as_dict(st.secrets.get("GOOGLE_SERVICE_ACCOUNT")), _as_dict(registry.get("service_account")),
                registry]
    except Exception:
        return []


def _secrets() -> tuple[dict | None, str | None]:
    sources = _account_sources()
    try:
        root = st.secrets.get("DRIVE_ROOT_FOLDER_ID")
    except Exception:
        root = None
    # TOML 裡寫在區段之後的設定會被歸進該區段,這裡也一併找回來
    for src in sources:
        root = root or src.get("DRIVE_ROOT_FOLDER_ID")
    root = root or DEFAULT_ROOT_FOLDER_ID
    for src in sources[:2]:
        info = {k: v for k, v in src.items() if k in _ACCOUNT_KEYS}
        if info.get("client_email") and info.get("private_key"):
            return info, str(root)
    return None, None


def missing_setting() -> str:
    """串接沒啟用時,說明缺了哪一項設定(給管理員看的提示)。"""
    try:
        st.secrets.get("GOOGLE_SERVICE_ACCOUNT")
    except Exception:
        return "網站沒有讀到任何 secrets 設定"
    sources = _account_sources()
    if not any(sources[:2]):
        return "secrets 缺少 [GOOGLE_SERVICE_ACCOUNT] 或 [case_registry.service_account] 服務帳戶金鑰"
    return "服務帳戶金鑰缺少 client_email 或 private_key"


def enabled() -> bool:
    return _secrets()[0] is not None


@st.cache_resource
def _service():
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
    info, _ = _secrets()
    creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _children(parent_id: str, folders_only: bool = True) -> list[dict]:
    """列出子項目。指向資料夾的捷徑視同資料夾,id 換成捷徑指向的資料夾 ID。"""
    q = f"'{parent_id}' in parents and trashed=false"
    if folders_only:
        q += f" and (mimeType='{FOLDER_MIME}' or mimeType='{SHORTCUT_MIME}')"
    out, token = [], None
    while True:
        r = _service().files().list(
            q=q, fields="nextPageToken, files(id,name,mimeType,webViewLink,size,createdTime,shortcutDetails)",
            pageSize=200, pageToken=token, supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        for f in r.get("files", []):
            if f.get("mimeType") == SHORTCUT_MIME:
                target = f.get("shortcutDetails") or {}
                if target.get("targetMimeType") != FOLDER_MIME:
                    if folders_only:
                        continue
                else:
                    f = {**f, "id": target["targetId"], "mimeType": FOLDER_MIME}
            out.append(f)
        token = r.get("nextPageToken")
        if not token:
            return out


def pick_item_folder(item_id: str, names_ids: list[tuple[str, str]]) -> str | None:
    """從分隊資料夾底下的子資料夾名稱,找出對應評核項次的資料夾 ID。"""
    keywords, _ = ITEM_FOLDERS[item_id]
    for kw in keywords:
        for name, fid in names_ids:
            if kw in name:
                return fid
    return None


def find_unit_folder(unit: str, battalion: str) -> str | None:
    _, root = _secrets()
    # Drive 資料夾名稱有時與系統分隊名稱不同(例如資料夾叫「海端分隊」),依序嘗試各種寫法
    candidates = [unit, unit.replace("義消分隊", "分隊")]
    for b in _children(root):
        if battalion.replace("大隊", "") in b["name"]:
            folders = _children(b["id"])
            for name in candidates:
                for u in folders:
                    if name in u["name"]:
                        return u["id"]
            # 最後手段:資料夾名稱有錯字時,用分隊核心名稱(例如「長濱」)比對,且必須只有一個符合。
            # 名稱必須含「分隊」,避免對應到別人另外建立的同名資料夾(例如「…評核資料(成功義消)」)
            core = unit
            for suffix in ("救災義消分隊", "救護義消分隊", "義消分隊"):
                core = core.replace(suffix, "")
            hits = [u for u in folders if core and core in u["name"] and "分隊" in u["name"]]
            if len(hits) == 1:
                return hits[0]["id"]
    return None


@st.cache_data(ttl=600, show_spinner=False)
def _still_under_root(folder_id: str) -> bool:
    """快取的資料夾是否仍在縣局根資料夾底下(沒被刪除、移走或變成孤立資料夾)。
    有人把資料夾拖離原位置時,資料夾會失去從根資料夾繼承的共用權限,系統與分隊就打不開了。"""
    _, root = _secrets()
    fid = folder_id
    for _ in range(6):  # 根 / 大隊 / 分隊 / 項次 / 子資料夾,最多往上找幾層
        try:
            f = _service().files().get(fileId=fid, fields="id,trashed,parents",
                                       supportsAllDrives=True).execute()
        except Exception:
            return False
        if f.get("trashed"):
            return False
        parents = f.get("parents") or []
        if not parents:
            return False
        if root in parents:
            return True
        fid = parents[0]
    return False


def _cached(unit: str, key: str) -> str | None:
    """讀取資料庫快取的資料夾 ID;資料夾已不在原位置時清掉該分隊的全部快取,改重新比對。"""
    with db.get_conn() as c:
        row = c.execute("SELECT folder_id FROM drive_map WHERE unit=? AND item=?", (unit, key)).fetchone()
    if not row:
        return None
    if _still_under_root(row["folder_id"]):
        return row["folder_id"]
    clear_map(unit)
    return None


def clear_map(unit: str | None = None) -> int:
    """清除資料夾對應快取(指定分隊或全部),下次開啟時重新依名稱比對。回傳清除筆數。"""
    with db.get_conn() as c:
        if unit:
            n = c.execute("DELETE FROM drive_map WHERE unit=?", (unit,)).rowcount
        else:
            n = c.execute("DELETE FROM drive_map").rowcount
    _still_under_root.clear()
    return n


def item_folder_id(unit: str, battalion: str, item_id: str, create: bool = False) -> str | None:
    """取得(必要時建立)分隊某評核項次的資料夾 ID,結果快取在資料庫。"""
    cached = _cached(unit, item_id)
    if cached:
        return cached
    unit_folder = find_unit_folder(unit, battalion)
    if not unit_folder:
        return None
    subs = [(f["name"], f["id"]) for f in _children(unit_folder)]
    fid = pick_item_folder(item_id, subs)
    if not fid and create:
        fid = _service().files().create(
            body={"name": ITEM_FOLDERS[item_id][1], "mimeType": FOLDER_MIME, "parents": [unit_folder]},
            fields="id", supportsAllDrives=True).execute()["id"]
    if fid:
        with db.get_conn() as c:
            c.execute("INSERT OR REPLACE INTO drive_map(unit,item,folder_id) VALUES (?,?,?)", (unit, item_id, fid))
    return fid


def subfolder_id(unit: str, battalion: str, item_id: str, sub_key: str, sub_name: str,
                 keywords: list[str], create: bool = False) -> str | None:
    """某分隊某項次資料夾底下的子資料夾 ID(必要時建立),結果快取在資料庫(key 為「項次:子資料夾」)。
    用於評核項目需要再分層的情形,例如第三項的「專業訓練」「常年訓練」。"""
    cache_key = f"{item_id}:{sub_key}"
    cached = _cached(unit, cache_key)
    if cached:
        return cached
    parent = item_folder_id(unit, battalion, item_id, create=create)
    if not parent:
        return None
    subs = [(f["name"], f["id"]) for f in _children(parent)]
    fid = None
    for kw in keywords:
        fid = next((sid for name, sid in subs if kw in name), None)
        if fid:
            break
    if not fid and create:
        fid = _service().files().create(
            body={"name": sub_name, "mimeType": FOLDER_MIME, "parents": [parent]},
            fields="id", supportsAllDrives=True).execute()["id"]
    if fid:
        with db.get_conn() as c:
            c.execute("INSERT OR REPLACE INTO drive_map(unit,item,folder_id) VALUES (?,?,?)", (unit, cache_key, fid))
    return fid


def folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"


@st.cache_data(ttl=60, show_spinner=False)
def list_files(folder_id: str) -> list[dict]:
    """列出資料夾內的檔案(不含子資料夾)。有 60 秒快取,避免每次畫面重整都呼叫 Drive API。
    系統不經手檔案內容,只用來顯示資料夾裡目前有什麼,實際上傳請在 Drive 裡直接操作。"""
    return [f for f in _children(folder_id, folders_only=False) if f.get("mimeType") != FOLDER_MIME]
