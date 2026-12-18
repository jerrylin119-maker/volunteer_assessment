"""義勇消防組織業務自主評核系統:各分隊隨時上傳評核資料,大隊與業務科複評並彙整成績。"""
import html
import importlib
import os
import sys

import streamlit as st


def _reload_updated_modules():
    """Streamlit Cloud 更新程式後只重跑 app.py,已載入的 utils/views 模組仍是舊版。
    這裡比對檔案修改時間,有更新的就重新載入;舊程序第一次跑到這裡時(還沒有紀錄)全部重新載入一次。"""
    names = sorted(n for n in sys.modules if n == "sso" or n.startswith(("utils.", "views.")))
    stale = []
    for name in names:
        path = getattr(sys.modules[name], "__file__", None)
        try:
            mtime = os.path.getmtime(path)
        except (TypeError, OSError):
            continue
        if getattr(sys.modules[name], "_loaded_mtime", None) != mtime:
            stale.append((name, mtime))
    # 先載入 utils 再載入 views,views 裡先載入共用的 components
    stale.sort(key=lambda x: (not x[0].startswith(("utils.", "sso")), x[0] != "views.components", x[0]))
    for name, mtime in stale:
        try:
            mod = importlib.reload(sys.modules[name])
        except Exception:
            continue
        mod._loaded_mtime = mtime


def _stamp_new_modules():
    """這次才第一次載入的模組記下修改時間,之後的重跑就不會再重新載入。"""
    for name in list(sys.modules):
        mod = sys.modules[name]
        if (name == "sso" or name.startswith(("utils.", "views."))) and not hasattr(mod, "_loaded_mtime"):
            try:
                mod._loaded_mtime = os.path.getmtime(mod.__file__)
            except (TypeError, OSError, AttributeError):
                pass


_reload_updated_modules()

from utils import auth, db, portal_entry, sso_login, style
from views import admin, battalion, results, review, submit, summary

_stamp_new_modules()

st.set_page_config(page_title="義消自主評核系統", page_icon="🚒", layout="wide")
style.inject_css()

db.init_db()
auth.seed_if_empty()


def login(sso_notice: str = ""):
    st.markdown("<div style='height:3vh'></div>", unsafe_allow_html=True)
    col = st.columns([1, 1.3, 1])[1]
    with col:
        with st.container(border=True):
            st.markdown("<div style='text-align:center;font-size:3rem'>🚒</div>"
                        "<h2 style='text-align:center;margin-top:.2rem'>義勇消防組織業務自主評核系統</h2>"
                        "<p style='text-align:center;color:#888;margin-top:-.5rem'>臺東縣消防局</p>",
                        unsafe_allow_html=True)
            st.caption("請使用核發給貴單位的帳號登入。分隊帳號只能看到與修改自己分隊的資料。")
            if sso_notice:
                st.error(sso_notice)
            with st.form("login"):
                account = st.text_input("帳號")
                password = st.text_input("密碼", type="password")
                if st.form_submit_button("登入", type="primary", width="stretch"):
                    user, msg = auth.verify(account.strip(), password)
                    if user:
                        st.session_state["user"] = user
                        st.rerun()
                    st.error(msg)


def portal_gate(sso_notice: str = ""):
    """不能直接登入：請使用者回到入口網站登入，再從那裡點進來。"""
    url = html.escape(portal_entry.portal_url(), quote=True)
    st.markdown("<div style='height:3vh'></div>", unsafe_allow_html=True)
    col = st.columns([1, 1.3, 1])[1]
    with col:
        with st.container(border=True):
            st.markdown("<div style='text-align:center;font-size:3rem'>🚒</div>"
                        "<h2 style='text-align:center;margin-top:.2rem'>義勇消防組織業務自主評核系統</h2>"
                        "<p style='text-align:center;color:#888;margin-top:-.5rem'>臺東縣消防局</p>",
                        unsafe_allow_html=True)
            if sso_notice:
                st.error(sso_notice)
            st.info("本系統要從「民力科系統入口網站」進入。請先在入口網站登入，再按「義勇消防組織業務自主評核」。")
            st.markdown(
                f"<a href='{url}' target='_top' style='display:block;text-align:center;padding:.6rem;"
                "border-radius:8px;background:#c0392b;color:#fff;font-weight:700;text-decoration:none'>"
                "前往民力科系統入口網站</a>",
                unsafe_allow_html=True)


sso_notice, _ = sso_login.handle(st.session_state, st.query_params)
user = st.session_state.get("user")
if not user:
    if portal_entry.portal_only():
        portal_gate(sso_notice)
    else:
        login(sso_notice)
    st.stop()

pages = []
if user["role"] == "unit":
    pages.append(st.Page(lambda: submit.render(user), title="資料填報", icon="📝", url_path="submit"))
else:
    # 大隊帳號登入後先看到第九項(大隊評核項目),再進行所屬分隊的評核登錄
    pages.append(st.Page(lambda: battalion.render(user), title="第九項 大隊評核", icon="🏛️", url_path="battalion"))
    pages.append(st.Page(lambda: review.render(user), title="分隊評核登錄", icon="🔎", url_path="review"))
    pages.append(st.Page(lambda: results.render(user), title="成績總表", icon="📊", url_path="results"))
    pages.append(st.Page(lambda: summary.render(user), title="分隊重點優缺失表", icon="📋", url_path="summary"))
if user["role"] == "hq":
    pages.append(st.Page(lambda: admin.render_admin(user), title="帳號管理", icon="👥", url_path="accounts"))
pages.append(st.Page(lambda: admin.render_password(user), title="修改密碼", icon="🔑", url_path="password"))

with st.sidebar:
    style.sidebar_brand()
    st.markdown(f"**{user['account']}**  \n{auth.ROLE_LABEL[user['role']]}帳號")
    if st.button("登出", width="stretch"):
        st.session_state.clear()
        st.rerun()

style.top_banner(user)
st.navigation(pages).run()
