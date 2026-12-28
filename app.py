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

selected_region = st.sidebar.multiselect("地區篩選", regions, default=regions)
source_filter = st.sidebar.multiselect(
    "來源類型",
    source_types,
    default=source_types,
    format_func=lambda x: "🏛️ 官方公告" if x == "official" else "📰 媒體新聞",
)
only_new = st.sidebar.checkbox("只看有新證據", value=False)

items = [
    x for x in items_all
    if x.get("region") in selected_region
    and x.get("source_type", "official") in source_filter
    and (not only_new or x.get("is_new_evidence"))
]

st.caption(f"顯示 {len(items)} / {len(items_all)} 筆")

if not items:
    st.write("目前沒有符合條件的項目。")

for item in items:
    source_type = item.get("source_type", "official")
    badge = "🏛️ 官方" if source_type == "official" else "📰 新聞"
    lang = item.get("lang", "auto")

    with st.container(border=True):
        st.subheader(f"{badge} [{item.get('region')}] {item.get('title')}")
        st.caption(
            f"類型：{source_type}｜語系：{lang}｜"
            f"獨立來源數：{item.get('independent_sources', 1)}｜"
            f"更新頻率：{item.get('cadence', 'unknown')}｜"
            f"新證據：{'是' if item.get('is_new_evidence') else '否'}"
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
