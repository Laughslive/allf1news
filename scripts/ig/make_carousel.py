"""Builds an Instagram carousel of the newest F1 headlines for @allf1_news.

Reads public/data/news.json, picks up to 5 new stories (not posted before),
matches each to a team and a free Wikimedia Commons photo (scripts/ig/photos.json),
and writes 1080x1350 JPEG slides plus manifest.json to public/ig/<post_id>/.

State (posted story ids, photo rotation) lives in ig/state.json.
Prints the post id on the last line, or "SKIP" when there is nothing new.

Usage: python3 scripts/ig/make_carousel.py [--min 3] [--max 5] [--photo-dir DIR]
"""
import argparse, datetime, hashlib, io, json, os, re, sys, time, urllib.parse, urllib.request
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SITE = "https://allf1news.com"
W, H = 1080, 1350
BLACK, RED, YELLOW, WHITE, MUTED = (11, 11, 13), (232, 17, 45), (255, 209, 0), (255, 255, 255), (200, 200, 206)
FD = "/usr/share/fonts/truetype/dejavu/"
F_BOLD, F_BOLD_OBL, F_REG = FD + "DejaVuSans-Bold.ttf", FD + "DejaVuSans-BoldOblique.ttf", FD + "DejaVuSans.ttf"
UA = "AllF1NewsBot/1.0 (https://allf1news.com; allf1news@protonmail.com)"

# Words in a headline that point to a team. Order matters only for ties.
TEAMS = {
    "mclaren": ["mclaren", "norris", "piastri", "stella", "zak brown"],
    "ferrari": ["ferrari", "leclerc", "hamilton", "vasseur"],
    "redbull": ["red bull", "verstappen", "hadjar", "mekies"],
    "mercedes": ["mercedes", "russell", "antonelli", "wolff"],
    "aston": ["aston martin", "alonso", "stroll", "newey"],
    "alpine": ["alpine", "gasly", "colapinto", "briatore"],
    "williams": ["williams", "albon", "sainz", "vowles"],
    "racingbulls": ["racing bulls", "vcarb", "lawson", "lindblad"],
    "haas": ["haas", "bearman", "ocon", "komatsu"],
    "audi": ["audi", "sauber", "hulkenberg", "hülkenberg", "bortoleto", "binotto", "wheatley"],
    "cadillac": ["cadillac", "bottas", "perez", "pérez", "lowdon"],
}
DRIVERS = {"norris": "mclaren", "piastri": "mclaren", "leclerc": "ferrari", "hamilton": "ferrari", "verstappen": "redbull",
           "hadjar": "redbull", "russell": "mercedes", "antonelli": "mercedes", "alonso": "aston", "stroll": "aston",
           "gasly": "alpine", "colapinto": "alpine", "albon": "williams", "sainz": "williams", "lawson": "racingbulls",
           "lindblad": "racingbulls", "bearman": "haas", "ocon": "haas", "hulkenberg": "audi", "bortoleto": "audi",
           "bottas": "cadillac", "perez": "cadillac"}
LICENSE_URL = {"CC BY 4.0": "creativecommons.org/licenses/by/4.0", "CC BY-SA 4.0": "creativecommons.org/licenses/by-sa/4.0", "CC0": "creativecommons.org/publicdomain/zero/1.0"}
TEAM_TAGS = {"mclaren": "#McLaren", "ferrari": "#Ferrari", "redbull": "#RedBullRacing", "mercedes": "#Mercedes", "aston": "#AstonMartin",
             "alpine": "#AlpineF1", "williams": "#Williams", "racingbulls": "#RacingBulls", "haas": "#HaasF1", "audi": "#AudiF1", "cadillac": "#CadillacF1"}


def font(p, s):
    return ImageFont.truetype(p, s)


def wrap(d, text, f, maxw):
    lines, line = [], ""
    for w in text.split():
        t = (line + " " + w).strip()
        if d.textlength(t, font=f) <= maxw:
            line = t
        else:
            if line:
                lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def fit(d, text, path, maxw, max_lines, start, smallest):
    size = start
    while True:
        f = font(path, size)
        lines = wrap(d, text, f, maxw)
        if len(lines) <= max_lines or size <= smallest:
            if len(lines) > max_lines:  # still too long: trim with an ellipsis
                lines = lines[:max_lines]
                while d.textlength(lines[-1] + "…", font=f) > maxw and " " in lines[-1]:
                    lines[-1] = lines[-1].rsplit(" ", 1)[0]
                lines[-1] += "…"
            return f, size, lines
        size -= 2


def checker(d, y, h, sq=15):
    for x in range(0, W, sq):
        for r in range(0, h, sq):
            if ((x // sq) + (r // sq)) % 2 == 0:
                d.rectangle([x, y + r, x + sq - 1, y + r + sq - 1], fill=WHITE)


def skew_bar(d, x, y, w, h, color, slant=12):
    d.polygon([(x + slant, y), (x + w + slant, y), (x + w, y + h), (x, y + h)], fill=color)


def brand(d, x, y, size=40):
    f = font(F_BOLD_OBL, size)
    for word, col in (("ALL ", WHITE), ("F1 ", RED), ("NEWS", WHITE)):
        d.text((x, y), word, font=f, fill=col)
        x += d.textlength(word, font=f)
    return x


def cover_crop(img, w, h, focus_y=0.6):
    s = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
    left = (img.width - w) // 2
    top = int((img.height - h) * focus_y)
    return img.crop((left, top, left + w, top + h))


def credit_text(p):
    lic = p["license"]
    return f"Photo: {p['author']}, {lic}" + (" (cropped)" if lic != "CC0" else "")


def draw_credit(img, p, y_bottom):
    d = ImageDraw.Draw(img)
    f = font(F_REG, 20)
    t = credit_text(p)
    tw = d.textlength(t, font=f)
    d.rectangle([W - tw - 24, y_bottom - 34, W, y_bottom], fill=(0, 0, 0))
    d.text((W - tw - 12, y_bottom - 29), t, font=f, fill=MUTED)


# ---------- photos ----------
def load_photo(p, photo_dir):
    """Downloads (and caches) a Commons photo at 1600px wide."""
    os.makedirs(photo_dir, exist_ok=True)
    key = hashlib.sha1(p["file"].encode()).hexdigest()[:16]
    path = os.path.join(photo_dir, key + ".jpg")
    if not os.path.exists(path):
        url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(p["file"].replace(" ", "_")) + "?width=1600"
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=40) as r:
                    data = r.read()
                Image.open(io.BytesIO(data)).verify()
                open(path, "wb").write(data)
                break
            except Exception as e:
                print(f"photo download failed ({attempt+1}/3): {p['file']}: {e}", file=sys.stderr)
                time.sleep(3)
        else:
            return None
    return Image.open(path).convert("RGB")


# ---------- story picking ----------
def plain(t):
    return t.lower().replace("ü", "u").replace("é", "e").replace("á", "a")


def driver_of(text):
    t = plain(text)
    best, pos = None, 10**9
    for d in DRIVERS:
        m = re.search(r"\b" + d + r"\b", t)
        if m and m.start() < pos:
            best, pos = d, m.start()
    return best


def team_of(title):
    t = plain(title)
    best, pos = None, 10**9
    for team, words in TEAMS.items():
        for w in words:
            m = re.search(r"\b" + re.escape(w) + r"\b", t)
            if m and m.start() < pos:
                best, pos = team, m.start()
    return best


STOP = set("the a an and or of to in on for at by with from as is are was be his her their after over into f1 formula 1 one new says say".split())


def words(t):
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP and len(w) > 2}


def pick_stories(items, posted, n_max):
    chosen, per_source = [], {}
    now = datetime.datetime.now(datetime.timezone.utc)
    for it in items:  # news.json is newest first
        if it.get("type") != "news" or it["id"] in posted:
            continue
        try:
            age_h = (now - datetime.datetime.fromisoformat(it["date"].replace("Z", "+00:00"))).total_seconds() / 3600
        except Exception:
            continue
        if age_h > 12:
            continue
        title = re.sub(r"\s+", " ", it["title"]).strip()
        if len(title) < 25:
            continue
        if per_source.get(it["source"], 0) >= 2:
            continue
        ws = words(title)
        def same(c):
            o = len(ws & words(c["title"]))
            return o >= 4 or (o >= 3 and o >= 0.4 * min(len(ws), len(words(c["title"])) or 1))
        if any(same(c) for c in chosen):
            continue  # same story from another outlet
        chosen.append({**it, "title": title})
        per_source[it["source"]] = per_source.get(it["source"], 0) + 1
        if len(chosen) >= n_max:
            break
    return chosen


def choose_photo(team, photos, state, used, driver=None):
    pool = []
    if driver and DRIVERS.get(driver) == team:
        pool = [p for p in photos if p["team"] == team and driver_of(p["file"]) == driver and p["file"] not in used]
    if not pool:
        pool = [p for p in photos if p["team"] == (team or "generic") and p["file"] not in used
                and (not driver or driver_of(p["file"]) in (None, driver))]
    if not pool:
        pool = [p for p in photos if p["team"] == (team or "generic") and p["file"] not in used]
    if not pool:
        pool = [p for p in photos if p["team"] == "generic" and p["file"] not in used] or photos
    rot = state.setdefault("rotation", {})
    i = rot.get(team or "generic", 0)
    p = pool[i % len(pool)]
    rot[team or "generic"] = i + 1
    used.add(p["file"])
    return p


# ---------- slides ----------
def story_slide(story, photo_img, p, n, total):
    img = Image.new("RGB", (W, H), BLACK)
    PH = 700
    img.paste(cover_crop(photo_img, W, PH, 0.62), (0, 0))
    d = ImageDraw.Draw(img)
    # counter pill top-left
    fc = font(F_BOLD, 26)
    label = f"{n}/{total}"
    lw = d.textlength(label, font=fc) + 36
    d.rounded_rectangle([30, 30, 30 + lw, 78], radius=24, fill=(0, 0, 0))
    d.text((48, 38), label, font=fc, fill=WHITE)
    draw_credit(img, p, PH)
    d.rectangle([0, PH, W, PH + 10], fill=RED)
    d.rectangle([0, PH + 10, W, PH + 16], fill=YELLOW)

    margin, maxw = 60, W - 120
    y = PH + 46
    brand(d, margin, y, 36)
    fs = font(F_BOLD, 24)
    src = story["source"].upper()
    sw = d.textlength(src, font=fs) + 40
    sx = W - margin - sw - 12
    skew_bar(d, sx, y + 2, sw, 42, YELLOW, 10)
    d.text((sx + 22, y + 10), src, font=fs, fill=BLACK)

    y += 82
    f, size, lines = fit(d, story["title"].upper(), F_BOLD_OBL, maxw, 5, 58, 38)
    for ln in lines:
        d.text((margin, y), ln, font=f, fill=WHITE)
        y += int(size * 1.14)
    y += 16
    skew_bar(d, margin - 10, y, 280, 9, RED)
    skew_bar(d, margin + 290, y, 90, 9, YELLOW)

    ff = font(F_BOLD, 26)
    d.text((margin, 1258), f"via {story['source']}", font=ff, fill=YELLOW)
    fm = font(F_REG, 25)
    more = "Full story: link in bio"
    d.text((W - margin - d.textlength(more, font=fm), 1260), more, font=fm, fill=WHITE)
    checker(d, 1320, 30)
    return img


def cover_slide(stories, photo_img, p, when_et):
    img = Image.new("RGB", (W, H), BLACK)
    bg = cover_crop(photo_img, W, H, 0.55)
    img.paste(bg, (0, 0))
    # dark gradient from the middle down so text reads
    shade = Image.new("L", (1, H))
    for yy in range(H):
        a = 0 if yy < 300 else min(235, int((yy - 300) / (H - 300) * 300))
        shade.putpixel((0, yy), a)
    img.paste(Image.new("RGB", (W, H), BLACK), (0, 0), shade.resize((W, H)))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 120], fill=BLACK)
    checker(d, 0, 30)
    brand(d, 60, 52, 46)
    fl = font(F_BOLD, 26)
    lab = "LATEST"
    lw = d.textlength(lab, font=fl) + 40
    skew_bar(d, W - 60 - lw - 12, 52, lw, 46, YELLOW, 10)
    d.text((W - 60 - lw + 10, 60), lab, font=fl, fill=BLACK)
    draw_credit(img, p, H - 0)

    margin, maxw = 60, W - 120
    y = 560
    ft = font(F_BOLD_OBL, 76)
    d.text((margin, y), "F1 NEWS NOW", font=ft, fill=WHITE)
    y += 92
    fd = font(F_BOLD, 30)
    d.text((margin, y), when_et, font=fd, fill=YELLOW)
    y += 56
    skew_bar(d, margin - 10, y, 280, 9, RED)
    skew_bar(d, margin + 290, y, 90, 9, YELLOW)
    y += 40
    fh = font(F_REG, 31)
    fn = font(F_BOLD, 31)
    for i, s in enumerate(stories, 1):
        lines = wrap(d, s["title"], fh, maxw - 56)
        if len(lines) > 2:
            lines = lines[:2]
            while d.textlength(lines[-1] + "…", font=fh) > maxw - 56 and " " in lines[-1]:
                lines[-1] = lines[-1].rsplit(" ", 1)[0]
            lines[-1] += "…"
        d.text((margin, y), f"{i}", font=fn, fill=RED)
        for ln in lines:
            d.text((margin + 50, y), ln, font=fh, fill=WHITE)
            y += 40
        y += 14
        if y > H - 120:
            break
    fs = font(F_BOLD, 28)
    sw = "Swipe for the stories  →"
    d.text((W - margin - d.textlength(sw, font=fs), H - 96), sw, font=fs, fill=YELLOW)
    return img


def caption(stories, photos_used, when_et):
    lines = [f"🏁 F1 news now: {when_et}", ""]
    nums = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"]
    for i, s in enumerate(stories):
        lines.append(f"{nums[i]} {s['title']} ({s['source']})")
    lines += ["", "Full stories from every outlet: link in bio 👉 allf1news.com", ""]
    seen, creds = set(), []
    for p in photos_used:
        k = (p["author"], p["license"])
        if k in seen:
            continue
        seen.add(k)
        creds.append(f"{p['author']} ({p['license']})")
    lic = sorted({LICENSE_URL.get(p["license"], "") for p in photos_used} - {""})
    lines.append("📷 Photos via Wikimedia Commons, cropped: " + ", ".join(creds) + ". Licenses: " + ", ".join(lic))
    tags = ["#F1", "#Formula1", "#F1News"]
    for s in stories:
        t = TEAM_TAGS.get(s.get("team") or "")
        if t and t not in tags:
            tags.append(t)
    lines += ["", " ".join(tags)]
    return "\n".join(lines)[:2150]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=int, default=3)
    ap.add_argument("--max", type=int, default=5)
    ap.add_argument("--photo-dir", default=os.path.join(ROOT, ".ig-photo-cache"))
    a = ap.parse_args()

    news = json.load(open(os.path.join(ROOT, "public/data/news.json")))
    photos = json.load(open(os.path.join(ROOT, "scripts/ig/photos.json")))
    state_path = os.path.join(ROOT, "ig/state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {"posted": [], "rotation": {}}
    posted = set(state.get("posted", []))

    stories = pick_stories(news["items"], posted, a.max)
    if len(stories) < a.min:
        print(f"Only {len(stories)} new stories; not posting.", file=sys.stderr)
        print("SKIP")
        return

    now_et = datetime.datetime.now(ZoneInfo("America/New_York"))
    hour = now_et.strftime("%I").lstrip("0") + ("am" if now_et.hour < 12 else "pm")
    when_et = now_et.strftime("%a %b ") + str(now_et.day) + " · " + hour + " ET"
    post_id = now_et.strftime("%Y%m%d-%H%M")
    out_dir = os.path.join(ROOT, "public/ig", post_id)
    os.makedirs(out_dir, exist_ok=True)

    used, slides, photos_used = set(), [], []
    for s in stories:
        s["team"] = team_of(s["title"])
        drv = driver_of(s["title"])
        for _ in range(4):
            p = choose_photo(s["team"], photos, state, used, drv)
            im = load_photo(p, a.photo_dir)
            if im is not None:
                break
        else:
            print("Could not download photos; not posting.", file=sys.stderr)
            print("SKIP")
            return
        s["_photo"], s["_img"] = p, im
        photos_used.append(p)

    total = len(stories)
    imgs = [cover_slide(stories, stories[0]["_img"], stories[0]["_photo"], when_et)]
    imgs += [story_slide(s, s["_img"], s["_photo"], i, total) for i, s in enumerate(stories, 1)]
    files = []
    for i, im in enumerate(imgs, 1):
        fn = f"{i}.jpg"
        im.save(os.path.join(out_dir, fn), "JPEG", quality=88, optimize=False)
        files.append(f"{SITE}/ig/{post_id}/{fn}")

    manifest = {"id": post_id, "images": files, "caption": caption(stories, photos_used, when_et),
                "stories": [{"id": s["id"], "title": s["title"], "source": s["source"], "team": s["team"], "photo": s["_photo"]["file"]} for s in stories]}
    manifest["created"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    json.dump(manifest, open(os.path.join(out_dir, "manifest.json"), "w"), ensure_ascii=False, indent=1)
    # the Cloudflare timer reads this file at the next post time and publishes the carousel
    json.dump({"id": post_id, "created": manifest["created"], "manifest": f"{SITE}/ig/{post_id}/manifest.json"},
              open(os.path.join(ROOT, "public/ig/latest.json"), "w"))

    # state is saved now; the workflow only commits it after a successful post
    state["posted"] = ([s["id"] for s in stories] + state.get("posted", []))[:600]
    state["last_post"] = post_id
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    json.dump(state, open(state_path, "w"), ensure_ascii=False, indent=1)
    print(post_id)


if __name__ == "__main__":
    main()
