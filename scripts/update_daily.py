#!/usr/bin/env python3
"""
GitHub Actions 每日全量抓单与真实 EV 计算脚本 v5
功能：
1. 抓取 500彩票网 竞彩胜平负 / 让球赔率
2. 自动抓取每场 500网 欧赔页的「平博(Pinnacle)/欧赔均值」计算真实胜率与真实 EV%
3. 若外盘暂缺，自动使用 Power 去水法修正热门/冷门偏差
4. 综合「胜率 + EV」自动筛选主推与 S/A/B/C 推荐度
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
    """Power 幂次去水：求解 sum((1/o)^k) = 1，消除热门/冷门偏差"""
    if not odds or any(o <= 1.0 for o in odds):
        return []
    inv = [1.0 / o for o in odds]
    if sum(inv) <= 1.0:
        s = sum(inv)
        return [x / s for x in inv]
    lo, hi = 1.0, 3.0
    for _ in range(30):
        mid = (lo + hi) / 2.0
        val = sum(x ** mid for x in inv)
        if val > 1.0:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2.0
    probs = [x ** k for x in inv]
    s = sum(probs)
    return [p / s for p in probs]

def fetch_external_probs(fid):
    """
    抓取 500网 欧赔页，优先提取平博(Pinnacle)即时赔率，其次提取百家欧赔均值
    返回: ([p_home, p_draw, p_away], source_label)
    """
    if not fid or not fid.isdigit():
        return None, ""
    url = URL_OUZHI.format(fid=fid)
    try:
        req = urllib.request.Request(url, headers={**HEADERS, "Referer": "https://odds.500.com/"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("gb18030", errors="ignore")

        # 1. 优先匹配平博 (Pinnacle / 293)
        pin_match = re.search(
            r'(?:Pinnacle|平博).*?<td[^>]*>(\d+\.\d{2})</td>\s*<td[^>]*>(\d+\.\d{2})</td>\s*<td[^>]*>(\d+\.\d{2})</td>',
            html, re.S | re.I
        )
        if pin_match:
            o = [safe_float(pin_match.group(i)) for i in (1, 2, 3)]
            if all(x > 1.01 for x in o):
                return power_devig(o), "平博去水"

        # 2. 其次匹配 500网 顶部「平均欧赔」汇总行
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

def estimate_ttg_from_1x2(ph, pa):
    diff = ph - pa
    lh = max(0.65, min(2.45, 1.38 + diff * 1.15))
    la = max(0.55, min(2.25, 1.18 - diff * 1.05))
    lam_total = lh + la
    res = []
    for g in range(7):
        pr = poisson_pmf(g, lam_total)
        sp_est = round(max(1.8, (1.0 / max(pr, 0.015)) * 0.88), 2)
        ev = (pr * sp_est - 1.0) * 100
        res.append({"opt": f"{g}球", "sp": sp_est, "prob": round(pr * 100, 1), "ev": round(ev, 1)})
    pr7 = max(0.01, 1.0 - sum(poisson_pmf(g, lam_total) for g in range(7)))
    sp7 = round(min(45.0, (1.0 / pr7) * 0.85), 2)
    res.append({"opt": "7+球", "sp": sp7, "prob": round(pr7 * 100, 1), "ev": round((pr7 * sp7 - 1.0) * 100, 1)})
    return res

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
    """综合胜率与EV挑选最稳妥且性价比高的主推，避开极低EV深坑"""
    if not candidates:
        return {"opt": "待开盘", "sp": 0, "prob": 0, "ev": 0}
    # 优先在胜率 >= 45% 且 EV >= -11% 的选项里选综合分最高的
    steady = [c for c in candidates if c["prob"] >= 45 and c["ev"] >= -11.0]
    pool = steady if steady else candidates
    return max(pool, key=lambda x: x["prob"] * 0.65 + (x["ev"] + 20.0) * 1.8)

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
    return "C", f"★★☆☆☆ 观望/防坑{tag}"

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
