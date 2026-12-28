import json
from pathlib import Path
import streamlit as st

st.set_page_config(page_title="疫情紅藍雷達", layout="wide")
st.title("疫情紅藍雷達（MVP）")

data_path = Path("data/radar_latest.json")
if not data_path.exists():
    st.warning("尚未找到 data/radar_latest.json，請先執行抓取腳本。")
    st.stop()

data = json.loads(data_path.read_text(encoding="utf-8"))

light_meta = {
    "green": ("🟢 綠燈", "完整追蹤與充分檢測支持疫情受控", st.success),
    "yellow": ("🟡 黃燈", "感染源不明、檢測分母缺失、追蹤未完成或待驗證異常訊號", st.warning),
    "orange": ("🟠 橘燈", "確認跨境輸入、非動物暴露次級群聚或可信證據支持病例異常增加", st.warning),
    "red": ("🔴 紅燈", "可信的持續性社區傳播、多代人傳人或跨國本土傳播證據", st.error),
}

overall = data.get("overall_assessment", {})
color_key = overall.get("color", "yellow")
light_label, light_def, banner_fn = light_meta.get(color_key, light_meta["yellow"])

with st.container(border=True):
    st.subheader(f"台灣本島總評估：{light_label}")
    st.caption(f"燈號定義：{light_def}")
    banner_fn(overall.get("headline", "尚無總評估摘要"))
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**🌍 國際疫情外溢／危害簡評**")
        st.write(overall.get("spillover_risk", "—"))
    with c2:
        st.markdown("**🏥 住宿型長照機構感管提醒**")
        st.write(overall.get("facility_action", "—"))

st.info(data.get("rules_banner", ""))
st.caption(f"最後更新：{data.get('updated_at', '未知')}")

fetch_errors = data.get("fetch_errors", [])
if fetch_errors:
    with st.expander(f"抓取提醒（{len(fetch_errors)} 筆）"):
        for err in fetch_errors:
            st.write(err)

items_all = data.get("items", [])
regions = sorted({item.get("region", "OTHER") for item in items_all})
source_types = ["official", "news"]
card_lights = ["red", "yellow", "green"]
seen_options = ["new", "updated", "seen"]

selected_region = st.sidebar.multiselect("地區篩選", regions, default=regions)
source_filter = st.sidebar.multiselect(
    "來源類型",
    source_types,
    default=source_types,
    format_func=lambda x: "🏛️ 官方公告" if x == "official" else "📰 媒體新聞",
)
light_filter = st.sidebar.multiselect(
    "單卡燈號篩選",
    card_lights,
    default=card_lights,
    format_func=lambda x: {"red": "🔴 紅燈", "yellow": "🟡 黃燈", "green": "🟢 綠燈"}.get(x, x),
)
seen_filter = st.sidebar.multiselect(
    "看過狀態",
    seen_options,
    default=seen_options,
    format_func=lambda x: {
        "new": "🆕 首見未看",
        "updated": "🔄 已看過有更新",
        "seen": "👁️ 已看過無更新",
    }.get(x, x),
)
only_new = st.sidebar.checkbox("只看有新證據", value=False)

items = [
    x for x in items_all
    if x.get("region") in selected_region
    and x.get("source_type", "official") in source_filter
    and x.get("card_light", "yellow") in light_filter
    and x.get("seen_status", "seen" if not x.get("is_new_evidence") else "new") in seen_filter
    and (not only_new or x.get("is_new_evidence"))
]

new_cnt = sum(1 for x in items_all if x.get("seen_status") == "new")
upd_cnt = sum(1 for x in items_all if x.get("seen_status") == "updated")
st.caption(f"顯示 {len(items)} / {len(items_all)} 筆（🆕 首見 {new_cnt}｜🔄 更新 {upd_cnt}）")

if not items:
    st.write("目前沒有符合條件的項目。")

card_badge = {
    "red": "🔴 紅燈",
    "yellow": "🟡 黃燈",
    "green": "🟢 綠燈",
}
seen_badge = {
    "new": "🆕 首見未看",
    "updated": "🔄 已看過有更新",
    "seen": "👁️ 已看過",
}

for item in items:
    source_type = item.get("source_type", "official")
    badge = "🏛️ 官方" if source_type == "official" else "📰 新聞"
    c_light = item.get("card_light", "yellow")
    c_label = card_badge.get(c_light, "🟡 黃燈")
    s_status = item.get("seen_status", "seen" if not item.get("is_new_evidence") else "new")
    s_label = seen_badge.get(s_status, "👁️ 已看過")
    c_reason = item.get("light_reason", "")
    lang = item.get("lang", "auto")
    published = item.get("published") or "未標示"

    with st.container(border=True):
        st.subheader(f"{c_label}｜{s_label}｜{badge} [{item.get('region')}] {item.get('title')}")
        reason_part = f"｜判定：{c_reason}" if c_reason else ""
        first_seen = item.get("first_seen", "未知")
        seen_count = item.get("seen_count", 1)
        st.caption(
            f"來源時間：{published}｜首次出現：{first_seen}（累計 {seen_count} 次）｜"
            f"類型：{source_type}｜語系：{lang}｜獨立來源數：{item.get('independent_sources', 1)}｜"
            f"更新頻率：{item.get('cadence', 'unknown')}{reason_part}"
        )
        col1, col2 = st.columns(2)
        with col1:
            st.markdown("**🔴 紅隊（可能低估的訊號）**")
            st.write(item.get("red_team", ""))
        with col2:
            st.markdown("**🔵 藍隊（替代解釋／降噪）**")
            st.write(item.get("blue_team", ""))
        if item.get("url"):
            st.link_button("查看來源", item["url"])
