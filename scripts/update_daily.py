#!/usr/bin/env python3
"""
GitHub Actions 每日自动抓单脚本（500彩票网主源 + 体彩网备用）
零外部依赖，适配海外服务器 IP
"""

import datetime
import json
import os
import re
import urllib.request

URL_500 = "https://trade.500.com/jczq/"
URL_SPORTTERY = "https://webapi.sporttery.cn/gateway/jc/football/getMatchCalculatorV1.qry?poolCode=&channel=c"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

def safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def build_market(labels, sps):
    if len(sps) != len(labels) or any(s <= 1.0 for s in sps):
        return []
    inv_sum = sum(1.0 / s for s in sps)
    res = []
    for lb, sp in zip(labels, sps):
        prob = (1.0 / sp) / inv_sum
        ev = prob * sp - 1.0
        res.append({
            "opt": lb,
            "sp": round(sp, 2),
            "prob": round(prob * 100, 1),
            "ev": round(ev * 100, 1),
        })
    return res

def get_attr(text, attr):
    m = re.search(rf'{attr}=["\']([^"\']*)["\']', text)
    return m.group(1).strip() if m else ""

def fetch_from_500():
    req = urllib.request.Request(URL_500, headers={**HEADERS, "Referer": "https://www.500.com/"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("gb18030", errors="ignore")

    rows = re.findall(r'<tr[^>]*class="[^"]*bet-tb-tr[^"]*"[^>]*>.*?</tr>', html, re.S)
    matches = []
    for row in rows:
        num = get_attr(row, "data-matchnum") or get_attr(row, "data-fixtureid")
        league = get_attr(row, "data-simpleleague")
        home = get_attr(row, "data-homesxname")
        away = get_attr(row, "data-awaysxname")
        if not home or not away:
            continue

        mdate = get_attr(row, "data-matchdate")
        mtime = get_attr(row, "data-matchtime") or get_attr(row, "pendtime")
        kickoff = f"{mdate} {mtime}".strip()
        goal_line = get_attr(row, "data-rangqiu") or "-1"
        is_single = 'data-isdg="1"' in row or "dg-icon" in row

        # 提取胜平负 (nspf) 与让球胜平负 (spf) 赔率
        nspf_vals = re.findall(r'data-type="nspf"[^>]*>(\d+\.\d+)<', row)
        if len(nspf_vals) < 3:
            nspf_vals = re.findall(r'data-value="[310]"[^>]*data-type="nspf"[^>]*>(\d+\.\d+)<', row)
        spf_vals = re.findall(r'data-type="spf"[^>]*>(\d+\.\d+)<', row)
        if len(spf_vals) < 3:
            spf_vals = re.findall(r'data-value="[310]"[^>]*data-type="spf"[^>]*>(\d+\.\d+)<', row)

        markets_had = build_market(["主胜", "平局", "客胜"], [safe_float(x) for x in nspf_vals[:3]])
        markets_hhad = build_market(
            [f"让胜({goal_line})", f"让平({goal_line})", f"让负({goal_line})"],
            [safe_float(x) for x in spf_vals[:3]],
        )

        candidates = markets_had + markets_hhad
        best_pick = max(candidates, key=lambda x: x["prob"]) if candidates else {"opt": "待开盘", "sp": 0, "prob": 0, "ev": 0}
        grade = "S" if best_pick["prob"] >= 62 else ("A" if best_pick["prob"] >= 52 else "B")

        matches.append({
            "id": num,
            "league": league,
            "time": kickoff,
            "home": home,
            "away": away,
            "single": is_single,
            "grade": grade,
            "goalLine": goal_line,
            "bestPick": best_pick,
            "had": markets_had,
            "hhad": markets_hhad,
            "ttg": [],
        })
    return matches

def main():
    os.makedirs("data", exist_ok=True)
    now_bj = datetime.datetime.utcnow() + datetime.timedelta(hours=8)
    today_str = now_bj.strftime("%Y-%m-%d")
    updated_at = now_bj.strftime("%Y-%m-%d %H:%M:%S (北京时间)")

    try:
        matches = fetch_from_500()
        payload = {
            "status": "ok",
            "source": "500.com",
            "date": today_str,
            "updatedAt": updated_at,
            "count": len(matches),
            "matches": matches,
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with open(f"data/{today_str}.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"[OK] 成功从 500彩票网 抓取 {len(matches)} 场比赛")
    except Exception as e:
        print(f"[WARN] 抓取失败: {e}")
        fallback = {
            "status": "error",
            "error": str(e),
            "date": today_str,
            "updatedAt": updated_at,
            "count": 0,
            "matches": [],
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(fallback, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
