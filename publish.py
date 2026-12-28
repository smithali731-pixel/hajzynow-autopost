"""Publish due HajzyNow posts to Instagram (@hajzynow) via the Instagram Graph API.

Instagram cross-posts to the linked HajzyNow Facebook page by itself, so this script
posts to Instagram, and reels to the Facebook page too. Media is read by Meta straight from this public repository.

Environment: IG_USER_ID, IG_TOKEN (page access token), GITHUB_REPOSITORY.
"""
import json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEDULE = ROOT / "schedule.json"
STATE = ROOT / "state.json"
GRAPH = "https://graph.facebook.com/v25.0"
FB_PAGE = "hajzynow"  # only the page with this username is ever posted to; the token can see other pages
MIN_GAP_MIN = int(os.environ.get("MIN_GAP_MIN", "40"))  # minimum minutes between two publishes, to space out a backlog
QUIET_START, QUIET_END = 9, 23  # only publish between 09:00 and 23:00 Baghdad time; late posts wait, never dropped
WAIT_AHEAD_MIN = 330  # GitHub starts runs hours apart: a run this close to the next post waits for it
RETRY_WAITS = (60, 180)  # after a failed attempt: retry in 1 minute, then again 3 minutes later


def log(level, msg):
    print(f"[{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z] {level} {msg}", flush=True)


def api(path, params, method="POST"):
    data = urllib.parse.urlencode({"access_token": os.environ["IG_TOKEN"], **params}).encode()
    url = f"{GRAPH}/{path}"
    req = urllib.request.Request(url + "?" + data.decode(), method="GET") if method == "GET" \
        else urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as ex:
        raise RuntimeError(f"{path}: HTTP {ex.code} {ex.read().decode()[:400]}") from None


def notify(text):
    """Send an alert to the owner through the HajzyNow Telegram bot. Never raises."""
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    if not token or not chat:
        log("WARN", "telegram alert skipped: TG_BOT_TOKEN/TG_CHAT_ID not set")
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30).read()
        log("INFO", "telegram alert sent")
    except urllib.error.HTTPError as ex:
        log("WARN", f"telegram alert failed: HTTP {ex.code} {ex.read().decode()[:200]}")
    except Exception as ex:
        log("WARN", f"telegram alert failed: {ex}")


def baghdad(at):
    return datetime.fromisoformat(at).strftime("%d/%m %H:%M")


def publish_with_retries(item, sleep=time.sleep, send=None, where="انستغرام"):
    """Publish, retrying after 1 and 3 minutes; alert on every failure and on success after a failure."""
    attempts = len(RETRY_WAITS) + 1
    for n in range(1, attempts + 1):
        try:
            pid = (send or publish)(item)
            if n > 1:
                notify(f"✅ تم نشر منشور حجزي ناو على {where} بعد المحاولة {n}\n{item['id']} (موعده {baghdad(item['at'])} بغداد)")
            return pid
        except Exception as ex:
            log("ERROR", f"{item['id']} {where} attempt {n}/{attempts}: {ex}")
            if n == attempts:
                notify(f"❌ فشل نشر منشور حجزي ناو على {where} بعد {attempts} محاولات\n{item['id']} (موعده {baghdad(item['at'])} بغداد)\nالسبب: {str(ex)[:300]}")
                raise
            wait = RETRY_WAITS[n - 1]
            notify(f"⚠️ منشور حجزي ناو لم ينشر على {where} في موعده\n{item['id']} (موعده {baghdad(item['at'])} بغداد)\nأعيد المحاولة بعد {wait // 60} دقيقة")
            sleep(wait)


def media_url(name):
    if not (ROOT / "media" / name).exists():
        raise RuntimeError(f"missing media/{name}")
    repo = os.environ.get("GITHUB_REPOSITORY", "smithali731-pixel/hajzynow-autopost")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/media/{urllib.parse.quote(name)}"


def wait_ready(cid, tries=60, pause=10):
    for _ in range(tries):
        st = api(cid, {"fields": "status_code,status"}, "GET")
        if st.get("status_code") == "FINISHED":
            return
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"container {cid} failed: {st}")
        time.sleep(pause)
    raise RuntimeError(f"container {cid} not ready after {tries * pause}s")


def publish(item):
    ig = os.environ["IG_USER_ID"]
    kind, files, caption = item.get("type", "feed"), item["media"], item.get("caption", "")
    if kind == "reel":
        cid = api(f"{ig}/media", {"media_type": "REELS", "video_url": media_url(files[0]),
                                  "caption": caption, "share_to_feed": "true"})["id"]
    elif kind == "story":
        key = "video_url" if files[0].endswith(".mp4") else "image_url"
        cid = api(f"{ig}/media", {"media_type": "STORIES", key: media_url(files[0])})["id"]
    elif len(files) == 1:
        cid = api(f"{ig}/media", {"image_url": media_url(files[0]), "caption": caption})["id"]
    else:
        kids = [api(f"{ig}/media", {"image_url": media_url(f), "is_carousel_item": "true"})["id"] for f in files]
        for k in kids:
            wait_ready(k)
        cid = api(f"{ig}/media", {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption})["id"]
    wait_ready(cid)
    return api(f"{ig}/media_publish", {"creation_id": cid})["id"]


def facebook_page():
    """(page id, page token) of the HajzyNow page. Raises if the token cannot reach it."""
    pages = api("me/accounts", {"fields": "username,access_token", "limit": "100"}, "GET").get("data", [])
    for pg in pages:
        if (pg.get("username") or "").lower() == FB_PAGE and pg.get("access_token"):
            return pg["id"], pg["access_token"]
    raise RuntimeError(f"facebook page {FB_PAGE} not reachable with this token")


def publish_facebook(item, tries=30, pause=10):
    """Publish a reel to the Facebook page: open a session, upload the file, then publish."""
    page, token = facebook_page()
    video = (ROOT / "media" / item["media"][0]).read_bytes()
    vid = api(f"{page}/video_reels", {"upload_phase": "start", "access_token": token})["video_id"]
    url = f"{GRAPH.replace('graph.facebook.com', 'rupload.facebook.com/video-upload')}/{vid}"
    req = urllib.request.Request(url, data=video, method="POST",
                                 headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(video)),
                                          "Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            r.read()
    except urllib.error.HTTPError as ex:
        raise RuntimeError(f"facebook upload: HTTP {ex.code} {ex.read().decode()[:400]}") from None
    api(f"{page}/video_reels", {"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
                                "description": item.get("caption", ""), "access_token": token})
    for _ in range(tries):
        st = api(vid, {"fields": "status", "access_token": token}, "GET").get("status", {})
        if st.get("publishing_phase", {}).get("status") == "complete":
            return vid
        if st.get("video_status") == "error":
            raise RuntimeError(f"facebook reel {vid} failed: {st}")
        time.sleep(pause)
    # Not an error: retrying here could publish the same reel twice.
    log("WARN", f"facebook reel {vid} accepted but still processing")
    return vid


def pending(schedule, state):
    """Posts neither published nor skipped, as (time, item), oldest first."""
    handled = {**state.get("done", {}), **state.get("skipped", {})}
    return sorted(((datetime.fromisoformat(it["at"]), it) for it in schedule if it["id"] not in handled), key=lambda x: x[0])


def wait_for_next(sleep=time.sleep):
    """If the next post is due soon, wait for its exact time, then reload the repository so edits made meanwhile count."""
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    items = pending(json.loads(SCHEDULE.read_text(encoding="utf-8")), state)
    if not items:
        return
    at, it = items[0]
    secs = (at - datetime.now(timezone.utc)).total_seconds()
    if not 0 < secs <= WAIT_AHEAD_MIN * 60:
        return
    log("INFO", f"waiting {int(secs // 60)} min for {it['id']}")
    sleep(secs + 1)
    subprocess.run(["git", "pull", "--ff-only"], cwd=ROOT, check=True)


def main():
    if os.environ.get("TEST_ALERT"):
        notify("🔔 تجربة تنبيهات حجزي ناو\nإذا وصلتك هذه الرسالة فالتنبيهات تعمل. أي منشور يتأخر أو يفشل سيصلك عنه تنبيه هنا.")
        return
    wait_for_next()
    now = datetime.now(timezone.utc)
    schedule = json.loads(SCHEDULE.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"done": {}, "skipped": {}}
    state.setdefault("done", {})
    state.setdefault("skipped", {})

    # Every post whose time has arrived and that was never published. A missed post is
    # NEVER dropped: GitHub's cron can lag by hours, so a late post simply publishes on
    # the first run that reaches it (oldest first), spaced out below.
    due = [(at, it) for at, it in pending(schedule, state) if at <= now]

    if not due:
        acct = api(os.environ["IG_USER_ID"], {"fields": "username"}, "GET")
        log("INFO", f"nothing due; token OK for @{acct.get('username')}")
        try:
            facebook_page()
            log("INFO", f"facebook page {FB_PAGE} OK")
        except Exception as ex:
            log("WARN", f"facebook check: {ex}")
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        sys.exit(0)

    # Don't post in the dead of night, and never dump a backlog at once: one post per run,
    # with at least MIN_GAP_MIN minutes between posts. Missed posts wait, they are not lost.
    bag_hour = (now.hour + 3) % 24  # Baghdad = UTC+3, no daylight saving
    if not (QUIET_START <= bag_hour < QUIET_END):
        log("INFO", f"{len(due)} due but outside posting hours (Baghdad {bag_hour:02d}:00); waiting")
        sys.exit(0)
    if state["done"]:
        last = max(datetime.fromisoformat(v["at"]) for v in state["done"].values())
        gap = (now - last).total_seconds() / 60
        if gap < MIN_GAP_MIN:
            log("INFO", f"{len(due)} due but last post was {int(gap)} min ago (< {MIN_GAP_MIN}); spacing out")
            sys.exit(0)

    at, it = due[0]  # publish only the single oldest due post this run
    late = int((now - at).total_seconds() / 60)
    failed = False
    try:
        pid = publish_with_retries(it)
        state["done"][it["id"]] = {"post_id": pid, "at": now.isoformat(timespec="seconds")}
        log("INFO", f"published {it['id']} -> {pid} ({late} min after schedule)")
        if late > 90:
            notify(f"✅ تم نشر منشور حجزي ناو (تأخر {late} دقيقة بسبب جدولة GitHub)\n{it['id']} (موعده {baghdad(it['at'])} بغداد)")
    except Exception as ex:
        failed = True
        log("ERROR", f"{it['id']}: {ex}")

    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if not failed and it.get("type") == "reel":  # Instagram is saved above, so a Facebook failure never reposts it
        try:
            fid = publish_with_retries(it, send=publish_facebook, where="فيسبوك")
            state["done"][it["id"]]["facebook_id"] = fid
            log("INFO", f"published {it['id']} on facebook -> {fid}")
            STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        except Exception as ex:
            failed = True
            log("ERROR", f"{it['id']} facebook: {ex}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
