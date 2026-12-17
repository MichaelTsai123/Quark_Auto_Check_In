import os, sys, requests

cookie = os.environ.get("QUARK_COOKIE", "").strip()
if not cookie:
    print("缺少 QUARK_COOKIE")
    sys.exit(1)

headers = {"content-type": "application/json", "cookie": cookie, "user-agent": "Mozilla/5.0"}
url = "https://drive-m.quark.cn/1/clouddrive/capacity/growth/sign?pr=ucpro&fr=pc&uc_param_str="

try:
    resp = requests.post(url, headers=headers, json={"sign_cyclic": True}, timeout=30)
except Exception as e:
    print(f"growth/sign error: {type(e).__name__}: {e}")
    sys.exit(1)

print(f"growth/sign HTTP {resp.status_code}: {resp.text}")

try:
    result = resp.json()
except Exception:
    sys.exit(1)

data = result.get("data") or {}
message = str(result.get("message") or "")

if isinstance(data, dict) and "sign_daily_reward" in data:
    print(f"簽到成功 sign_daily_reward={data.get('sign_daily_reward')}")
elif "已簽到" in message or "已签到" in message:
    print("今日已簽到")
else:
    sys.exit(1)
