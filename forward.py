import os, pathlib, re, urllib.parse, urllib.request

SOURCE, TARGET = "modernwarships", "@Gylax_Army"
API = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/sendMessage"
state = pathlib.Path("last_id.txt")

req = urllib.request.Request(f"https://t.me/s/{SOURCE}", headers={"User-Agent": "Mozilla/5.0"})
html = urllib.request.urlopen(req, timeout=30).read().decode()
ids = sorted({int(i) for i in re.findall(rf'data-post="{SOURCE}/(\d+)"', html)})
if not ids:
    raise SystemExit("No posts found")

if not state.exists():  # first run: start from the latest post
    state.write_text(str(ids[-1]))

last = int(state.read_text())
for i in ids:
    if i > last:
        data = urllib.parse.urlencode({"chat_id": TARGET, "text": f"https://t.me/{SOURCE}/{i}"}).encode()
        urllib.request.urlopen(API, data, timeout=30)
        state.write_text(str(i))
