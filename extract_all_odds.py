"""
从已抓取的数据中提取所有 LPL/LCK 盘口类型
"""
import json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from datetime import datetime

with open('data/lpl_lck_20260601_040254.json','r',encoding='utf-8') as f:
    data = json.load(f)

LPL_TARGETS = ['LPL','lpl','中国职业联赛']
LCK_TARGETS = ['LCK','lck','韩国冠军联赛']

def is_lpl_lck(match):
    tn = match.get('tournament_short_name','') + match.get('tournament_cn_name','')
    return any(kw in tn for kw in LPL_TARGETS + LCK_TARGETS)

# Scan ALL API responses for match data
all_matches = {}

for item in data['lpl'] + data['lck']:
    api_data = item.get('data', {})
    if not isinstance(api_data, dict):
        continue

    inner = api_data.get('data', {})
    if isinstance(inner, dict) and 'd' in inner:
        inner = inner['d']

    if not isinstance(inner, list):
        # Maybe single match
        if isinstance(inner, dict) and 'id' in inner:
            inner = [inner]
        else:
            continue

    for match in inner:
        if not isinstance(match, dict): continue
        if not is_lpl_lck(match): continue

        mid = match.get('id','')
        if mid not in all_matches:
            all_matches[mid] = match

print(f"Unique LPL/LCK matches found: {len(all_matches)}")
print()

for mid, m in all_matches.items():
    print(f"=== {m.get('tournament_short_name','')} ===")
    print(f"  {m.get('match_cn_team','')} / {m.get('match_en_team','')}")
    print(f"  BO{m.get('bo','?')} | Status: {m.get('status','?')} | Start: {m.get('start_time','?')}")

    # Check default market
    dm = m.get('default_market', {})
    if dm:
        print(f"  Default Market: {dm.get('cn_name','')} (return rate: {dm.get('return_rate','?')}%)")
        odds = dm.get('odds', {})
        for oid, od in odds.items():
            print(f"    {od.get('name','?')}: {od.get('odd','?')} (org: {od.get('org_odd','?')})")

    # Check if there are additional markets
    mkt_ids = m.get('mkt_ids', {})
    if mkt_ids and isinstance(mkt_ids, dict) and len(mkt_ids) > 0:
        print(f"  Additional markets: {len(mkt_ids)}")

    champ = m.get('champ_markets', [])
    if champ:
        print(f"  Champ markets: {len(champ)}")

    # All keys in the match object
    all_keys = [k for k in m.keys() if k not in ('id','game_id','tournament_id','tournament_short_name','tournament_cn_name',
                                                   'match_team','match_cn_team','match_en_team','default_market')]
    print(f"  Other fields: {all_keys}")
    print()

# Also look for /game/view responses which have full odds detail
print("\n=== /game/view API Responses ===")
for item in data['lpl'] + data['lck']:
    api_url = item.get('api','')
    if '/game/view' in api_url:
        api_data = item.get('data', {})
        inner = api_data.get('data', [])
        if isinstance(inner, list):
            for market in inner[:30]:
                print(f"  Market: {market.get('cn_name','')} / {market.get('en_name','')}")
                print(f"    ID: {market.get('id','')} | Round: {market.get('round','')} | Status: {market.get('status','')}")
                odds = market.get('odds', {})
                for oid, od in odds.items():
                    print(f"    {od.get('name','?')}: {od.get('odd','?')}")
                print()
