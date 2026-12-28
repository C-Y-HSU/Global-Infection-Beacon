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

regions = sorted({item.get("region", "OTHER") for item in data.get("items", [])})
selected_region = st.sidebar.multiselect("地區篩選", regions, default=regions)
only_new = st.sidebar.checkbox("只看有新證據", value=False)

items = [
    x for x in data.get("items", [])
    if x.get("region") in selected_region and (not only_new or x.get("is_new_evidence"))
]

if not items:
    st.write("目前沒有符合條件的項目。")

for item in items:
    with st.container(border=True):
        st.subheader(f"[{item.get('region')}] {item.get('title')}")
        st.caption(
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
