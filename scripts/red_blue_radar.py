import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from google import genai

TST = timezone(timedelta(hours=8))
RULES_BANNER = "同一個來源轉載一百次，只算一項證據。沒查到的消息，不等於沒發生。官方零新增，也不等於零感染。"


def analyze_item(client: genai.Client, item: dict) -> dict:
    prompt = f"""你是公共衛生情報分析系統，請對以下單一去重後的事件進行「紅藍對抗」評估，並嚴格只輸出 JSON 物件（不要加 markdown 標記）。

規則：
1. 同一個來源轉載一百次，只算一項證據（目前獨立來源數：{item.get('independent_sources', 1)}）。
2. 沒查到的消息，不等於沒發生。
3. 官方零新增，也不等於零感染。
4. 不可編造原文未提及的病例數或地點。

事件資料：
- 地區：{item.get('region')}
- 來源：{", ".join(item.get('sources', []))}
- 標題：{item.get('title')}
- 摘要：{item.get('summary')}

請輸出以下 JSON 格式（繁體中文）：
{{
  "red_team": "官方可能低估的訊號（如漏診、通報延遲、檢測不足、不明原因群聚、跨區風險），50-100字。",
  "blue_team": "替代解釋或降噪說明（如季節性背景值、例行週報、舊聞、翻譯誤差、單一來源），50-100字。"
}}
"""
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    text = resp.text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(text)


def main():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("找不到環境變數 GEMINI_API_KEY")

    raw_path = Path("data/raw_candidates.json")
    if not raw_path.exists():
        raise FileNotFoundError("找不到 data/raw_candidates.json，請先執行 fetch_and_dedup.py")

    raw_data = json.loads(raw_path.read_text(encoding="utf-8"))
    latest_path = Path("data/radar_latest.json")
    prev_map = {}
    if latest_path.exists():
        prev = json.loads(latest_path.read_text(encoding="utf-8"))
        prev_map = {x["id"]: x for x in prev.get("items", []) if "id" in x}

    client = genai.Client(api_key=api_key)
    output_items = []

    for cand in raw_data.get("candidates", []):
        cid = cand["id"]
        if cid in prev_map and prev_map[cid].get("independent_sources") == cand.get("independent_sources"):
            reused = dict(prev_map[cid])
            reused["is_new_evidence"] = False
            output_items.append(reused)
            continue

        try:
            rb = analyze_item(client, cand)
            red_text = rb.get("red_team", "")
            blue_text = rb.get("blue_team", "")
        except Exception as e:
            red_text = f"AI 分析失敗：{e}"
            blue_text = "請點擊來源連結人工複核。"

        output_items.append({
            "id": cid,
            "region": cand["region"],
            "title": cand["title"],
            "independent_sources": cand.get("independent_sources", 1),
            "cadence": cand.get("cadence", "irregular"),
            "is_new_evidence": True,
            "red_team": red_text,
            "blue_team": blue_text,
            "url": cand["url"],
            "source_type": cand.get("source_type", "official"),
            "lang": cand.get("lang", "auto"),
        })

    result = {
        "updated_at": datetime.now(TST).strftime("%Y-%m-%d %H:%M TST"),
        "rules_banner": RULES_BANNER,
        "fetch_errors": raw_data.get("errors", []),
        "items": output_items,
    }
    latest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成紅藍對抗：共 {len(output_items)} 筆")


if __name__ == "__main__":
    main()
