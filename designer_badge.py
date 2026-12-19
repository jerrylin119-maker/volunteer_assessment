"""jerrylin119 設計者標誌：只在系統首頁的右下角顯示。"""
import streamlit as st

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 164" width="64" height="66" role="img" '
    'aria-label="jerrylin119 設計">'
    '<circle cx="80" cy="74" r="70" fill="#CBD0D6"/>'
    '<circle cx="80" cy="74" r="60" fill="none" stroke="#FFFFFF" stroke-width="2"/>'
    '<text x="80" y="90" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-weight="bold" font-size="46" fill="#FFFFFF">JL</text>'
    '<text x="80" y="114" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-size="16" fill="#FFFFFF">119</text>'
    '<rect x="28" y="129" width="104" height="32" rx="16" fill="#B6BCC4" stroke="#FFFFFF" stroke-width="3"/>'
    '<text x="80" y="151" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-weight="bold" font-size="17" fill="#FFFFFF">jerrylin119</text>'
    '</svg>'
)


def render_designer_badge(number=None) -> None:
    """在首頁右下角放上設計者標誌，不會擋到任何按鈕。只在首頁呼叫。"""
    st.markdown(
        '<div title="jerrylin119 設計" '
        'style="position:fixed;right:20px;bottom:60px;z-index:999990;pointer-events:none;opacity:0.95;">'
        + _SVG + "</div>",
        unsafe_allow_html=True,
    )
