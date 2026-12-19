"""jerrylin119 設計者標誌：在頁面右下角顯示圓形徽章與系統編號。"""
import streamlit as st

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 162" width="64" height="65" role="img" '
    'aria-label="jerrylin119 設計 系統 No.{n}">'
    '<circle cx="80" cy="75" r="70" fill="#C8102E"/>'
    '<circle cx="80" cy="75" r="60" fill="none" stroke="#FFFFFF" stroke-width="1.5"/>'
    '<text x="80" y="91" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-weight="bold" font-size="44" fill="#FFFFFF">JL</text>'
    '<text x="80" y="113" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-size="15" fill="#FFFFFF">119</text>'
    '<rect x="38" y="131" width="84" height="28" rx="14" fill="#1F3A5F" stroke="#FFFFFF" stroke-width="2"/>'
    '<text x="80" y="150" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-weight="bold" font-size="15" fill="#FFFFFF">No.{n}</text>'
    '</svg>'
)


def render_designer_badge(number: int) -> None:
    """在右下角放上設計者標誌，不會擋到任何按鈕。"""
    n = f"{int(number):02d}"
    st.markdown(
        '<div title="jerrylin119 設計 系統 No.' + n + '" '
        'style="position:fixed;right:20px;bottom:60px;z-index:999990;pointer-events:none;opacity:0.92;">'
        + _SVG.format(n=n) + "</div>",
        unsafe_allow_html=True,
    )
