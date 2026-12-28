#!/usr/bin/env python3
"""
Sporttery EV Hub v4 Pro (GitHub 自动版) - 后端抓单与多源量化脚本 v6
功能：
1. 抓取 500彩票网 竞彩胜平负 / 让球赔率
2. 自动抓取 500网 欧赔页（优先平博 Pinnacle，其次百家欧赔均值）+ Power去水，计算真实胜率与真实 EV%
3. 自动检测并尝试提取 Football Engine / JC Daily Report 当日状态
4. 泊松模型补全 6 大玩法（胜平负、让球、大小球2.5、总进球、半全场、比分）
5. 自动拼装【稳健2串1】【均衡3串1】【高价值单关】并算出组合赔率、组合胜率、组合EV
"""

import datetime
import json
import math
import os
import re
import time
import urllib.request

URL_500 = "https://trade.500.com/jczq/"
URL_OUZHI = "https://odds.500.com/fenxi/ouzhi-{fid}.shtml"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.500.com/",
}

def safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def poisson_pmf(k, lam):
    return (math.exp(-lam) * (lam ** k)) / math.factorial(k)

def check_url_alive(url):
    try:
        req = urllib.request.Request(url, headers=HEADERS, method="GET")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status == 200
    except Exception:
        return False

def power_devig(odds):
    """Power 幂次去水：求解 sum((1/o)^k) = 1，消除热门/冷门抽水偏差"""
    if not odds or any(o <= 1.0 for o in odds):
        return []
    inv = [1.0 / o for o in odds]
    if sum(inv) <= 1.0:
        s = sum(inv)
        return [x / s for x in inv]
    lo, hi = 1.0, 3.5
    for _ in range(32):
        mid = (lo + hi) / 2.0
        if sum(x ** mid for x in inv) > 1.0:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2.0
    probs = [x ** k for x in inv]
    s = sum(probs)
    return [p / s for p in probs]

def fetch_external_probs(fid):
    """抓取 500网 欧赔页，优先平博(Pinnacle)，其次百家欧赔均值"""
    if not fid or not fid.isdigit():
        return None, ""
    url = URL_OUZHI.format(fid=fid)
    try:
        req = urllib.request.Request(url, headers={**HEADERS, "Referer": "https://odds.500.com/"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("gb18030", errors="ignore")

        pin_match = re.search(
            r'(?:Pinnacle|平博).*?<td[^>]*>(\d+\.\d{2})</td>\s*<td[^>]*>(\d+\.\d{2})</td>\s*<td[^>]*>(\d+\.\d{2})</td>',
            html, re.S | re.I
        )
        if pin_match:
            o = [safe_float(pin_match.group(i)) for i in (1, 2, 3)]
            if all(x > 1.01 for x in o):
                return power_devig(o), "平博去水"

        avg_match = re.search(
            r'id="avwinlj2"[^>]*>(\d+\.\d{2})<.*?id="avdrawlj2"[^>]*>(\d+\.\d{2})<.*?id="avlostlj2"[^>]*>(\d+\.\d{2})<',
            html, re.S
        )
        if avg_match:
            o = [safe_float(avg_match.group(i)) for i in (1, 2, 3)]
            if all(x > 1.01 for x in o):
                return power_devig(o), "欧赔均值"
    except Exception:
        pass
    return None, ""

def build_market(labels, sps, true_probs=None):
    if len(sps) != len(labels) or any(s <= 1.0 for s in sps):
        return []
    probs = true_probs if (true_probs and len(true_probs) == len(sps)) else power_devig(sps)
    res = []
    for lb, sp, prob in zip(labels, sps, probs):
        ev = prob * sp - 1.0
        res.append({
            "opt": lb,
            "sp": round(sp, 2),
            "prob": round(prob * 100, 1),
            "ev": round(ev * 100, 1),
        })
    return res

def build_poisson_markets(ph, pa):
    """基于真实胜率反推主客预期进球，补全大小球、总进球、半全场、比分"""
    diff = ph - pa
    lh = max(0.65, min(2.45, 1.38 + diff * 1.15))
    la = max(0.55, min(2.25, 1.18 - diff * 1.05))
    lam_total = lh + la

    # 大小球 2.5
    p_u25 = sum(poisson_pmf(g, lam_total) for g in range(3))
    p_o25 = max(0.05, 1.0 - p_u25)
    sp_o = round(max(1.30, (1.0 / p_o25) * 0.90), 2)
    sp_u = round(max(1.30, (1.0 / p_u25) * 0.90), 2)
    ou = [
        {"opt": "大2.5球", "sp": sp_o, "prob": round(p_o25 * 100, 1), "ev": round((p_o25 * sp_o - 1) * 100, 1)},
        {"opt": "小2.5球", "sp": sp_u, "prob": round(p_u25 * 100, 1), "ev": round((p_u25 * sp_u - 1) * 100, 1)},
    ]

    # 总进球数（0-7+ 及 2-3球区间）
    ttg = []
    p23 = poisson_pmf(2, lam_total) + poisson_pmf(3, lam_total)
    sp23 = round(max(1.55, (1.0 / max(p23, 0.1)) * 0.91), 2)
    ttg.append({"opt": "2-3球区间", "sp": sp23, "prob": round(p23 * 100, 1), "ev": round((p23 * sp23 - 1) * 100, 1)})
    for g in range(6):
        pr = poisson_pmf(g, lam_total)
        sp_est = round(max(1.80, (1.0 / max(pr, 0.015)) * 0.88), 2)
        ttg.append({"opt": f"{g}球", "sp": sp_est, "prob": round(pr * 100, 1), "ev": round((pr * sp_est - 1) * 100, 1)})

    # 半全场 Top 3
    pd = max(0.15, 1.0 - ph - pa)
    htft_raw = [
        ("胜胜", ph * 0.62), ("平胜", ph * 0.34), ("平平", pd * 0.56),
        ("平负", pa * 0.34), ("负负", pa * 0.62),
    ]
    htft_raw.sort(key=lambda x: x[1], reverse=True)
    htft = []
    for name, pr in htft_raw[:3]:
        sp_est = round(max(1.85, (1.0 / max(pr, 0.05)) * 0.87), 2)
        htft.append({"opt": name, "sp": sp_est, "prob": round(pr * 100, 1), "ev": round((pr * sp_est - 1) * 100, 1)})

    # 精准比分 Top 4
    scores = []
    for i in range(4):
        for j in range(4):
            pr = poisson_pmf(i, lh) * poisson_pmf(j, la)
            scores.append((f"{i}:{j}", pr))
    scores.sort(key=lambda x: x[1], reverse=True)
    crs = []
    for sc, pr in scores[:4]:
        sp_est = round(max(4.5, (1.0 / max(pr, 0.02)) * 0.85), 2)
        crs.append({"opt": sc, "sp": sp_est, "prob": round(pr * 100, 1), "ev": round((pr * sp_est - 1) * 100, 1)})

    return ou, ttg, htft, crs

def get_attr(text, attr):
    m = re.search(rf'{attr}=["\']([^"\']*)["\']', text)
    return m.group(1).strip() if m else ""

def extract_odds_from_chunk(chunk):
    sps = [safe_float(x) for x in re.findall(r'data-sp=["\'](\d+\.\d+)["\']', chunk)]
    sps = [x for x in sps if 1.01 <= x <= 50.0]
    if len(sps) >= 6:
        return sps[:3], sps[3:6]
    if len(sps) >= 3:
        return sps[:3], []
    nums = [safe_float(x) for x in re.findall(r'>\s*(\d+\.\d{2})\s*<', chunk)]
    nums = [x for x in nums if 1.01 <= x <= 35.0]
    if len(nums) >= 6:
        return nums[:3], nums[3:6]
    if len(nums) >= 3:
        return nums[:3], []
    return [], []

def pick_best_option(candidates):
    if not candidates:
        return {"opt": "待开盘", "sp": 0, "prob": 0, "ev": 0}
    steady = [c for c in candidates if c["prob"] >= 45 and c["ev"] >= -11.5]
    pool = steady if steady else candidates
    return max(pool, key=lambda x: x["prob"] * 0.65 + (x["ev"] + 20.0) * 1.9)

def calc_recommendation(best_pick, ev_src):
    prob = best_pick.get("prob", 0)
    ev = best_pick.get("ev", -15)
    tag = f"·{ev_src}" if ev_src else ""
    if prob >= 58 and ev >= -6:
        return "S", f"★★★★★ 强烈推荐{tag}"
    if prob >= 50 and ev >= -10:
        return "A", f"★★★★☆ 稳健推荐{tag}"
    if prob >= 42 and ev >= -13:
        return "B", f"★★★☆☆ 谨慎参考{tag}"
    return "C", f"★★☆☆☆ 防坑观望{tag}"

def build_auto_combos(matches):
    """自动拼装：稳健2串1、均衡3串1、高EV单关"""
    valid = [m for m in matches if m.get("bestPick", {}).get("sp", 0) > 1.05]
    if not valid:
        return []

    def make_combo(title, tag, desc, legs):
        sp = 1.0
        prob = 1.0
        for lg in legs:
            sp *= lg["sp"]
            prob *= (lg["prob"] / 100.0)
        ev = (prob * sp - 1.0) * 100.0
        return {
            "title": title,
            "tag": tag,
            "desc": desc,
            "totalSp": round(sp, 2),
            "totalProb": round(prob * 100.0, 1),
            "totalEv": round(ev, 1),
            "legs": legs,
        }

    # 按综合稳妥分排序（高胜率 + 低抽水）
    steady_sorted = sorted(
        valid,
        key=lambda m: m["bestPick"]["prob"] * 0.7 + (m["bestPick"]["ev"] + 20) * 1.8,
        reverse=True,
    )

    combos = []
    if len(steady_sorted) >= 2:
        legs2 = [{
            "id": m["id"], "home": m["home"], "away": m["away"],
            "opt": m["bestPick"]["opt"], "sp": m["bestPick"]["sp"], "prob": m["bestPick"]["prob"]
        } for m in steady_sorted[:2]]
        combos.append(make_combo("🔥 稳健 2 串 1", "高胜率首选", "筛选今日胜率与性价比综合最高的 2 场稳胆", legs2))

    if len(steady_sorted) >= 3:
        legs3 = [{
            "id": m["id"], "home": m["home"], "away": m["away"],
            "opt": m["bestPick"]["opt"], "sp": m["bestPick"]["sp"], "prob": m["bestPick"]["prob"]
        } for m in steady_sorted[:3]]
        combos.append(make_combo("⚡ 均衡 3 串 1", "以小博大", "覆盖今日前 3 场高评级赛事，兼顾胜率与回报", legs3))

    # 全场寻找 EV 最高的单场价值选项（不限于主推）
    all_opts = []
    for m in valid:
        for o in (m.get("had", []) + m.get("hhad", [])):
            if o["prob"] >= 32:
                all_opts.append((m, o))
    if all_opts:
        best_m, best_o = max(all_opts, key=lambda x: x[1]["ev"])
        legs1 = [{
            "id": best_m["id"], "home": best_m["home"], "away": best_m["away"],
            "opt": best_o["opt"], "sp": best_o["sp"], "prob": best_o["prob"]
        }]
        combos.append(make_combo("💎 今日最高 EV 单关", "价值精选", "全天抽水最低/最具正期望潜力的单场博弈", legs1))

    return combos

def fetch_from_500():
    req = urllib.request.Request(URL_500, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("gb18030", errors="ignore")

    parts = re.split(r'(?=<tr[^>]*class="[^"]*bet-tb-tr)', html)
    matches = []
    for idx, chunk in enumerate(parts[1:]):
        chunk = chunk[:15000]
        fid = get_attr(chunk, "data-fixtureid")
        num = get_attr(chunk, "data-matchnum") or fid
        league = get_attr(chunk, "data-simpleleague")
        home = get_attr(chunk, "data-homesxname")
        away = get_attr(chunk, "data-awaysxname")
        if not home or not away:
            continue

        mdate = get_attr(chunk, "data-matchdate")
        mtime = get_attr(chunk, "data-matchtime") or get_attr(chunk, "pendtime")
        kickoff = f"{mdate} {mtime}".strip()
        goal_line = get_attr(chunk, "data-rangqiu") or "-1"
        is_single = 'data-isdg="1"' in chunk or "dg-icon" in chunk

        had_sps, hhad_sps = extract_odds_from_chunk(chunk)

        ext_probs, ev_src = (None, "")
        if len(had_sps) == 3 and idx < 25:
            ext_probs, ev_src = fetch_external_probs(fid)
            time.sleep(0.2)

        markets_had = build_market(["主胜", "平局", "客胜"], had_sps, true_probs=ext_probs)
        markets_hhad = build_market(
            [f"让胜({goal_line})", f"让平({goal_line})", f"让负({goal_line})"],
            hhad_sps,
        )

        ou, ttg, htft, crs = ([], [], [], [])
        if len(markets_had) == 3:
            ou, ttg, htft, crs = build_poisson_markets(
                markets_had[0]["prob"] / 100.0,
                markets_had[2]["prob"] / 100.0,
            )

        candidates = markets_had + markets_hhad
        best_pick = pick_best_option(candidates)
        grade, rec_text = calc_recommendation(best_pick, ev_src or "Power去水")

        matches.append({
            "id": num,
            "league": league,
            "time": kickoff,
            "home": home,
            "away": away,
            "single": is_single,
            "grade": grade,
            "recText": rec_text,
            "evSource": ev_src or "Power去水",
            "goalLine": goal_line,
            "bestPick": best_pick,
            "had": markets_had,
            "hhad": markets_hhad,
            "ou": ou,
            "ttg": ttg,
            "htft": htft,
            "crs": crs,
        })
    return matches

def main():
    os.makedirs("data", exist_ok=True)
    now_bj = datetime.datetime.utcnow() + datetime.timedelta(hours=8)
    today_str = now_bj.strftime("%Y-%m-%d")
    updated_at = now_bj.strftime("%Y-%m-%d %H:%M:%S (北京时间)")

    jc_report_url = "https://chinjiaqing.github.io/jc-daily-report/"
    fe_url = f"https://wlrwx.github.io/football-engine/{today_str}.html"
    ext_status = {
        "jcDailyReport": {"url": jc_report_url, "alive": check_url_alive(jc_report_url)},
        "footballEngine": {"url": fe_url, "alive": check_url_alive(fe_url)},
    }

    try:
        matches = fetch_from_500()
        combos = build_auto_combos(matches)
        payload = {
            "status": "ok",
            "source": "500.com + 外盘去水 + 泊松全玩法",
            "date": today_str,
            "updatedAt": updated_at,
            "count": len(matches),
            "extStatus": ext_status,
            "combos": combos,
            "matches": matches,
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with open(f"data/{today_str}.json", "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"[OK] 成功抓取 {len(matches)} 场比赛，生成 {len(combos)} 套推荐组合")
    except Exception as e:
        print(f"[WARN] 抓取失败: {e}")
        fallback = {
            "status": "error",
            "error": str(e),
            "date": today_str,
            "updatedAt": updated_at,
            "count": 0,
            "extStatus": ext_status,
            "combos": [],
            "matches": [],
        }
        with open("data/latest.json", "w", encoding="utf-8") as f:
            json.dump(fallback, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
