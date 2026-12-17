import os, sys, requests
cookie = os.environ.get("QUARK_COOKIE", "").strip()
if not cookie:
    print("缺少 QUARK_COOKIE"); sys.exit(1)
h = {"content-type": "application/json", "cookie": cookie, "user-agent": "Mozilla/5.0"}
q = {"pr": "ucpro", "fr": "pc", "uc_param_str": ""}
info = {}
for host in ("drive-m.quark.cn", "drive-pc.quark.cn"):
    try:
        resp = requests.get(f"https://{host}/1/clouddrive/capacity/growth/info", params=q, headers=h, timeout=30)
        print(f"DEBUG {host} growth/info HTTP {resp.status_code}: {resp.text[:500]}")
        parsed = resp.json()
    except Exception as e:
        print(f"DEBUG {host} growth/info error: {type(e).__name__}: {e}")
        continue
    print(f"growth/info {host}:", parsed.get("message"), parsed.get("code"))
    if parsed.get("data") and not info.get("data"):
        info = parsed
    elif not info:
        info = parsed
data = info.get("data")
if not data:
    print("Cookie 可能失效"); sys.exit(1)
cap = data.get("cap_sign", {})
if cap.get("sign_daily"):
    print(f"今日已簽到 +{int(cap.get('sign_daily_reward',0)/1024/1024)}MB 連簽 {cap.get('sign_progress')}/{cap.get('sign_target')}")
else:
    r = requests.post("https://drive-m.quark.cn/1/clouddrive/capacity/growth/sign", params=q, headers=h, json={"sign_cyclic": True}, timeout=30).json()
    print("growth/sign:", r.get("message"), r.get("code"))
    if r.get("data"):
        print(f"簽到成功 +{int(r['data'].get('sign_daily_reward',0)/1024/1024)}MB")
    else:
        sys.exit(1)
