import html, json, os, pathlib, re, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime
from html.parser import HTMLParser

SOURCE, TARGET = "modernwarships", "@Gylax_Army"
BASE = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/"
state = pathlib.Path("last_id.txt")
KEEP = {"b", "i", "u", "s", "a", "blockquote", "code", "pre"}
RENAME = {"strong": "b", "em": "i"}
VOID = {"br", "img", "hr", "wbr", "source"}


class ToTelegram(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "br":
            self.out.append("\n")
        elif tag in VOID:
            pass
        elif tag == "i" and "emoji" in (a.get("class") or ""):
            self.stack.append(None)  # keep the emoji text, drop the wrapper
        else:
            tag = RENAME.get(tag, tag)
            if tag in KEEP and tag not in self.stack:  # Telegram dislikes nested duplicates
                href = html.escape(a.get("href") or "", quote=True)
                self.out.append(f'<a href="{href}">' if tag == "a" else f"<{tag}>")
                self.stack.append(tag)
            else:
                self.stack.append(None)

    def handle_endtag(self, tag):
        if tag in VOID or tag == "br":
            return
        if self.stack and (t := self.stack.pop()):
            self.out.append(f"</{t}>")

    def handle_data(self, data):
        self.out.append(html.escape(data, quote=False))


def to_html(raw):
    p = ToTelegram()
    p.feed(raw)
    p.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(p.out)).strip()


def plain(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def parse_posts(page):
    posts = {}
    for chunk in re.split(r'(?=<div class="tgme_widget_message_wrap)', page)[1:]:
        m = re.search(rf'data-post="{SOURCE}/(\d+)"', chunk)
        if not m:
            continue
        photos = re.findall(r"tgme_widget_message_(?:photo_wrap|video_thumb)[^>]*?background-image:url\('([^']+)'\)", chunk)
        text = re.search(r'<div class="tgme_widget_message_text[^>]*>(.*?)</div>', chunk, re.S)
        when = re.search(r'<time datetime="([^"]+)"', chunk)
        posts[int(m.group(1))] = (photos, to_html(text.group(1)) if text else "", datetime.fromisoformat(when.group(1)).timestamp() if when else 0)
    return posts


def api(method, files=None, **params):
    params = {"chat_id": TARGET, **params}
    if not files:
        data, headers = urllib.parse.urlencode(params).encode(), {}
    else:  # upload the images ourselves (multipart/form-data)
        b = os.urandom(8).hex()
        data = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in params.items())
        for k, v in files.items():
            data += f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{k}.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + v + b"\r\n"
        data += f"--{b}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={b}"}
    urllib.request.urlopen(urllib.request.Request(BASE + method, data, headers), timeout=60)


def send(method, key=None, value=None, **extra):
    """Send as HTML; if Telegram rejects the markup (400), resend as plain text."""
    params = dict(extra, **({key: value} if key else {}))
    try:
        api(method, parse_mode="HTML", **params)
    except urllib.error.HTTPError as e:
        if e.code != 400 or not key:
            raise
        api(method, **dict(params, **{key: plain(value)}))


def send_photos(imgs, caption):
    for n in range(0, len(imgs), 10):  # Telegram albums hold at most 10 photos
        chunk, cap = imgs[n:n + 10], caption if n == 0 else None
        if len(chunk) == 1:
            send("sendPhoto", *(("caption", cap) if cap else ()), files={"photo": chunk[0]})
            continue

        def album(c, mode):
            media = [{"type": "photo", "media": f"attach://p{k}"} for k in range(len(chunk))]
            if c:
                media[0].update(caption=c, **({"parse_mode": mode} if mode else {}))
            api("sendMediaGroup", files={f"p{k}": b for k, b in enumerate(chunk)}, media=json.dumps(media))

        try:
            album(cap, "HTML")
        except urllib.error.HTTPError as e:
            if e.code != 400 or not cap:
                raise
            album(plain(cap), None)


def deliver(i, photos, text):
    link = f'<a href="https://t.me/{SOURCE}/{i}">Source</a>'
    body = f"{text}\n\n{link}" if text else link
    if len(body) > 4000:  # Telegram message limit
        body = body[:3900].rsplit("\n", 1)[0] + f'\n\n<a href="https://t.me/{SOURCE}/{i}">Read the full post</a>'
    imgs = []
    for url in photos:
        try:
            imgs.append(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
        except urllib.error.HTTPError as e:
            if e.code not in (403, 404):  # rate limits etc.: stop, retry next run
                raise
            print(f"post {i}: picture skipped, HTTP {e.code}")
    if imgs:
        try:
            if len(body) <= 1000:  # photo captions are limited to 1024 characters
                send_photos(imgs, body)
                return
            send_photos(imgs, None)
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            print(f"post {i}: pictures skipped, HTTP {e.code} {e.fp.read()[:200] if e.fp else ''}")
            # fall through and send the text alone
    send("sendMessage", "text", body, disable_web_page_preview="true")


if __name__ == "__main__":
    req = urllib.request.Request(f"https://t.me/s/{SOURCE}", headers={"User-Agent": "Mozilla/5.0"})
    page = urllib.request.urlopen(req, timeout=30).read().decode()
    posts = parse_posts(page)
    if not posts:
        raise SystemExit("No posts found")

    if not state.exists():  # first run: start from the latest post
        state.write_text(str(max(posts)))

    last = int(state.read_text())
    for i in sorted(posts):
        if i > last:
            photos, text, ts = posts[i]
            if time.time() - ts < 90:  # too fresh: an album may still be arriving, retry next run
                break
            deliver(i, photos, text)
            state.write_text(str(i))
