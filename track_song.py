import csv
import os
import json
import time
import re
from base64 import b64encode
from hashlib import sha1
from datetime import datetime, timezone, timedelta
import httpx

# ================= 配置 =================
SONG_NAME = "阴天也会有烦恼吗"
CSV_FILE = "song_rank_history.csv"
TOP15_CSV_FILE = "top15_history.csv"
TOP_N = 15
BJ_TZ = timezone(timedelta(hours=8))

# ================= QQ音乐签名算法 =================
PART_1_INDEXES = [23, 14, 6, 36, 16, 7, 19]
PART_2_INDEXES = [16, 1, 32, 12, 19, 27, 8, 5]
SCRAMBLE_VALUES = [89, 39, 179, 150, 218, 82, 58, 252, 177, 52, 186, 123, 120, 64, 242, 133, 143, 161, 121, 179]

def zzc_sign(payload: str | bytes) -> str:
    payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    hash_hex = sha1(payload_bytes).hexdigest().upper()
    
    part1 = "".join(hash_hex[i] for i in PART_1_INDEXES)
    part2 = "".join(hash_hex[i] for i in PART_2_INDEXES)
    
    part3 = bytearray(20)
    for i, v in enumerate(SCRAMBLE_VALUES):
        value = v ^ int(hash_hex[i * 2: i * 2 + 2], 16)
        part3[i] = value
    b64_part = re.sub(rb"[\\/+=]", b"", b64encode(part3)).decode("utf-8")
    return f"zzc{part1}{b64_part}{part2}".lower()

# ================= 核心抓取逻辑 =================
def fetch_current_data():
    """直接调用接口获取榜单数据（前15名 + 目标歌曲 + 上一名）"""
    print("正在请求接口...")
    
    payload_dict = {
        "comm": {
            "g_tk": 5381, "uin": "", "format": "json",
            "inCharset": "utf-8", "outCharset": "utf-8",
            "notice": 0, "platform": "h5", "needNewCode": 1
        },
        "req_0": {
            "module": "music.actCenter.PopularSong2026Svr",
            "method": "GetRankList",
            "param": {"issue": 2, "type": 4, "beginPos": 0, "pageSize": 100}
        }
    }
    
    payload_str = json.dumps(payload_dict, separators=(',', ':'))
    sign = zzc_sign(payload_str)
    
    url = "https://u6.y.qq.com/cgi-bin/musics.fcg"
    params = {
        "_webcgikey": "GetRankList",
        "_": int(time.time() * 1000),
        "sign": sign
    }
    
    headers = {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
        "Referer": "https://y.qq.com/",
        "Content-Type": "application/x-www-form-urlencoded"
    }
    
    resp = httpx.post(url, params=params, data=payload_str, headers=headers, timeout=10)
    resp.raise_for_status()
    
    data = resp.json()
    
    if "req_0" not in data or data["req_0"].get("code") != 0:
        raise Exception(f"接口返回异常: {data}")
        
    song_list = data["req_0"]["data"]["list"]
    
    current_rank = None
    current_votes = None
    prev_rank_votes = None
    top_list = []

    for item in song_list:
        rank = item.get("rank")
        name = item.get("name", "")
        score = item.get("score")
        singers = item.get("singers", "")
        singer_names = singers.replace(",", " / ") if isinstance(singers, str) else ""
        
        if rank is not None and rank <= TOP_N:
            top_list.append({
                "rank": rank,
                "name": name,
                "singer": singer_names,
                "score": score
            })
        
        if SONG_NAME in name:
            current_rank = rank
            current_votes = score

    top_list.sort(key=lambda x: x["rank"])

    if current_rank is None or current_votes is None:
        raise Exception(f"在榜单中未找到《{SONG_NAME}》")

    # 查找目标歌曲的上一名票数（处理并列排名：取 rank < current_rank 中最大的 rank）
    if current_rank == 1:
        prev_rank_votes = current_votes  # 第1名，差值为0
    else:
        prev_candidates = [
            item for item in song_list
            if item.get("rank") is not None and item.get("rank") < current_rank
        ]
        if prev_candidates:
            max_prev_rank = max(item["rank"] for item in prev_candidates)
            prev_items = [item for item in prev_candidates if item["rank"] == max_prev_rank]
            prev_rank_votes = max(item.get("score", 0) for item in prev_items)
        else:
            prev_rank_votes = current_votes

    print(f"找到歌曲！排名: {current_rank}, 票数: {current_votes}")
    print(f"上一名票数: {prev_rank_votes}")
    print(f"\n===== 前 {TOP_N} 名 =====")
    for t in top_list:
        print(f"  #{t['rank']:>2}  {t['name']} - {t['singer']}  票数: {t['score']}")
    print("=" * 30)
    
    return int(current_rank), int(current_votes), int(prev_rank_votes), top_list

# ================= 数据对比与保存 =================
def get_history_records():
    if not os.path.exists(CSV_FILE):
        return []
    with open(CSV_FILE, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        return list(reader)

def save_record(row_data):
    file_exists = os.path.exists(CSV_FILE)
    fieldnames = ['时间', '排名', '票数', '涨幅', '距上一名票数差']
    
    with open(CSV_FILE, 'a', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row_data)

def get_last_top15_scores():
    """读取 top15_history.csv 中每首歌最后一次的票数，用于计算涨幅"""
    if not os.path.exists(TOP15_CSV_FILE):
        return {}
    last_scores = {}
    with open(TOP15_CSV_FILE, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = (row['歌曲名'], row['歌手'])
            last_scores[key] = int(row['票数'])
    return last_scores

def save_top15_record(now_str, top_list):
    """保存前15名快照，带涨幅（与上一次快照中同一首歌比较）"""
    last_scores = get_last_top15_scores()
    file_exists = os.path.exists(TOP15_CSV_FILE)
    fieldnames = ['时间', '排名', '歌曲名', '歌手', '票数', '涨幅']
    
    with open(TOP15_CSV_FILE, 'a', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        for t in top_list:
            key = (t['name'], t['singer'])
            prev = last_scores.get(key)
            change = t['score'] - prev if prev is not None else 0
            writer.writerow({
                '时间': now_str,
                '排名': t['rank'],
                '歌曲名': t['name'],
                '歌手': t['singer'],
                '票数': t['score'],
                '涨幅': change
            })

def main():
    print(f"开始获取《{SONG_NAME}》的数据...")
    
    try:
        current_rank, current_votes, prev_rank_votes, top_list = fetch_current_data()
        
        now = datetime.now(BJ_TZ)
        now_str = now.strftime('%Y-%m-%d %H:%M:%S')
        print(f"记录时间: {now_str}")
    except Exception as e:
        print(f"获取失败: {e}")
        return

    # 距上一名票数差 = 上一名票数 - 当前票数（正数表示还差多少票才能超过上一名）
    diff_to_prev = prev_rank_votes - current_votes

    records = get_history_records()
    
    last_votes_change = 0

    if records:
        last_record = records[-1]
        last_votes = int(last_record['票数'])
        last_votes_change = current_votes - last_votes
        print(f"较上次: 票数涨幅 {last_votes_change:+d}")
    else:
        print("这是历史第一条记录，涨幅为 0。")

    row_data = {
        '时间': now_str,
        '排名': current_rank,
        '票数': current_votes,
        '涨幅': last_votes_change,
        '距上一名票数差': diff_to_prev
    }

    save_record(row_data)
    print(f"数据已保存到 {CSV_FILE}，距上一名差 {diff_to_prev} 票")

    save_top15_record(now_str, top_list)
    print(f"前 {TOP_N} 名数据已保存到 {TOP15_CSV_FILE}")

if __name__ == "__main__":
    main()
