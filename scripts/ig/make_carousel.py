"""Builds one Instagram post (a single 1080x1350 image) for @allf1_news.

Picks the BIGGEST story: headlines are grouped into stories (the same news
from several outlets), and the story covered by the most outlets wins.
Stories with coverage newer than the last post come first; if nothing new
came in, the biggest story from the last 48 hours not yet posted is used.

Matches the story to a team/driver and a free Wikimedia Commons photo
(scripts/ig/photos.json) and writes 1.jpg + manifest.json to public/ig/<post_id>/,
plus public/ig/latest.json, which the Cloudflare timer reads at post time.

State (posted stories, photo rotation) lives in ig/state.json.
Prints the post id on the last line, or "SKIP" when there is nothing to post.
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


# Instagram accounts tagged on a Reel only when that driver or team is named in the post (checked on Instagram, Dec 2026).
# Williams isn't here: its official account couldn't be confirmed.
IG_ACCOUNTS = {
    "norris": "lando", "piastri": "oscarpiastri", "leclerc": "charles_leclerc", "hamilton": "lewishamilton",
    "verstappen": "maxverstappen1", "hadjar": "isackhadjar", "russell": "georgerussell63", "antonelli": "kimi.antonelli",
    "alonso": "fernandoalo_oficial", "stroll": "lance_stroll", "gasly": "pierregasly", "colapinto": "francolapinto",
    "albon": "alex_albon", "sainz": "carlossainz55", "lawson": "liamlawson30", "lindblad": "arvid.lindblad",
    "bearman": "olliebearman", "ocon": "estebanocon", "hulkenberg": "hulkhulkenberg", "bortoleto": "gabrielbortoleto_",
    "bottas": "valtteribottas", "perez": "schecoperez",
    "mclaren": "mclaren", "ferrari": "scuderiaferrari", "red bull": "redbullracing", "mercedes": "mercedesamgf1",
    "aston martin": "astonmartinf1", "alpine": "alpinef1team", "racing bulls": "visacashapprb", "haas": "haasf1team",
    "audi": "audif1", "cadillac": "cadillacf1",
}
MAX_IG_TAGS = 5
OWN_ACCOUNTS = {"allf1_news", "allreggaenews", "livereggaemusic1", "laughslive1", "mikeleecomedy1"}
EXTRA_HASHTAGS = ["#Motorsport", "#FormulaOne", "#F12026", "#Racing"]

DRIVER_HASHTAGS = {
    "norris": "#LandoNorris", "piastri": "#OscarPiastri", "leclerc": "#CharlesLeclerc", "hamilton": "#LewisHamilton",
    "verstappen": "#MaxVerstappen", "hadjar": "#IsackHadjar", "russell": "#GeorgeRussell", "antonelli": "#KimiAntonelli",
    "alonso": "#FernandoAlonso", "stroll": "#LanceStroll", "gasly": "#PierreGasly", "colapinto": "#FrancoColapinto",
    "albon": "#AlexAlbon", "sainz": "#CarlosSainz", "lawson": "#LiamLawson", "lindblad": "#ArvidLindblad",
    "bearman": "#OliverBearman", "ocon": "#EstebanOcon", "hulkenberg": "#NicoHulkenberg", "bortoleto": "#GabrielBortoleto",
    "bottas": "#ValtteriBottas", "perez": "#ChecoPerez",
}
TEAM_HASHTAGS = {"mclaren": "#McLaren", "ferrari": "#ScuderiaFerrari", "red bull": "#RedBullRacing", "mercedes": "#MercedesAMGF1",
                 "aston martin": "#AstonMartinF1", "alpine": "#AlpineF1", "williams": "#WilliamsRacing", "racing bulls": "#RacingBulls",
                 "haas": "#HaasF1", "audi": "#AudiF1", "sauber": "#AudiF1", "cadillac": "#CadillacF1"}
RACE_HASHTAGS = {"australia": "#AusGP", "melbourne": "#AusGP", "china": "#ChineseGP", "chinese": "#ChineseGP", "shanghai": "#ChineseGP",
                 "japan": "#JapaneseGP", "japanese": "#JapaneseGP", "suzuka": "#JapaneseGP", "bahrain": "#BahrainGP",
                 "saudi": "#SaudiArabianGP", "jeddah": "#SaudiArabianGP", "miami": "#MiamiGP", "canada": "#CanadianGP",
                 "canadian": "#CanadianGP", "montreal": "#CanadianGP", "monaco": "#MonacoGP", "barcelona": "#SpanishGP",
                 "spanish": "#SpanishGP", "madrid": "#SpanishGP", "austria": "#AustrianGP", "austrian": "#AustrianGP",
                 "silverstone": "#BritishGP", "british gp": "#BritishGP", "british grand prix": "#BritishGP",
                 "belgian": "#BelgianGP", "spa": "#BelgianGP", "hungary": "#HungarianGP", "hungarian": "#HungarianGP",
                 "zandvoort": "#DutchGP", "dutch": "#DutchGP", "monza": "#ItalianGP", "italian gp": "#ItalianGP",
                 "baku": "#AzerbaijanGP", "azerbaijan": "#AzerbaijanGP", "singapore": "#SingaporeGP", "austin": "#USGP",
                 "cota": "#USGP", "mexico": "#MexicoGP", "mexican": "#MexicoGP", "brazil": "#BrazilGP", "interlagos": "#BrazilGP",
                 "sao paulo": "#BrazilGP", "las vegas": "#LasVegasGP", "qatar": "#QatarGP", "abu dhabi": "#AbuDhabiGP",
                 "yas marina": "#AbuDhabiGP"}
TOPIC_HASHTAGS = [(r"\b(penalt\w*|stewards?|fia|appeal|protest|disqualif\w*)\b", "#FIA"),
                  (r"\b(qualifying|pole)\b", "#F1Qualifying"), (r"\b(sprint)\b", "#F1Sprint"),
                  (r"\b(testing|test)\b", "#F1Testing"), (r"\b(regulations?|rules?|engine|power unit)\b", "#F1Tech"),
                  (r"\b(contract|signs?|signed|seat|replace\w*|move to|joins?|leaves?)\b", "#F1SillySeason"),
                  (r"\b(champion\w*|title)\b", "#F1Champion"), (r"\b(2027)\b", "#F12027")]
GENERAL_HASHTAGS = ["#F1", "#Formula1", "#F1News", "#Motorsport"]


def relevant_hashtags(*texts):
    """Five hashtags picked for this post: the drivers, teams, race and topic it's about, then #F1 / #Formula1."""
    raw = " ".join(x or "" for x in texts)
    t = plain(raw)
    found = []
    def hit(word, tag, case=False):
        m = re.search(r"\b" + (word.title() if case else re.escape(word)) + r"\b", raw if case else t)
        if m:
            found.append((m.start(), tag))
    for d, tag in DRIVER_HASHTAGS.items():
        hit(d, tag, case=d == "stroll")
    for team, tag in TEAM_HASHTAGS.items():
        hit(team, tag, case=team == "alpine")
    for w, tag in RACE_HASHTAGS.items():
        hit(w, tag, case=w in ("spa", "dutch"))
    specific = []
    for _, tag in sorted(found):
        if tag not in specific:
            specific.append(tag)
    for pat, tag in TOPIC_HASHTAGS:  # topics only fill what drivers/teams/race leave
        if re.search(pat, t) and tag not in specific:
            specific.append(tag)
    out = specific[:3] + ["#F1"]
    for tag in specific[3:] + GENERAL_HASHTAGS:
        if len(out) >= 5:
            break
        if tag not in out:
            out.append(tag)
    return out[:5]


def ig_tags_for(*texts):
    """Accounts for the drivers/teams actually named in the post, in the order they first appear."""
    raw = " ".join(x or "" for x in texts)
    t = plain(raw)
    hits = []
    for name, handle in IG_ACCOUNTS.items():
        if name in ("stroll", "alpine"):  # ordinary words too: only count them capitalised
            m = re.search(r"\b" + name.title() + r"\b", raw)
        else:
            m = re.search(r"\b" + re.escape(name) + r"\b", t)
        if m:
            hits.append((m.start(), handle))
    out = []
    for _, h in sorted(hits):
        if h not in out:
            out.append(h)
    if re.search(r"\b(academy|junior)\b", t):
        out.append("redbullf1academy")
    out = [h for h in out if h not in OWN_ACCOUNTS][:MAX_IG_TAGS]  # never tag our own accounts
    return out or ["f1"]  # the official F1 account only when nobody else in the post can be tagged


def five_hashtags(tags):
    """Exactly five hashtags: the given ones first, then fillers."""
    out = []
    for t in list(tags) + EXTRA_HASHTAGS:
        if t and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out[:5]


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


def parse_date(it):
    try:
        return datetime.datetime.fromisoformat(it["date"].replace("Z", "+00:00"))
    except Exception:
        return None


def same_story(a, b):
    o = len(a & b)
    return o >= 4 or (o >= 3 and o >= 0.6 * (min(len(a), len(b)) or 1))


# Outlets whose headline we prefer to show when several cover the same story
SOURCE_RANK = ["Formula1.com", "Autosport", "The Race", "Motorsport.com", "RaceFans", "Sky Sports F1",
               "BBC Sport", "PlanetF1", "Crash.net", "RacingNews365", "GPFans", "F1i", "Motorsport Week"]


def pick_biggest(items, state, hours=48):
    now = datetime.datetime.now(datetime.timezone.utc)
    last_post = state.get("last_post_time")
    last_post = datetime.datetime.fromisoformat(last_post) if last_post else now - datetime.timedelta(hours=6)
    posted_ids = set(state.get("posted", []))
    posted_words = [set(w) for w in state.get("posted_words", [])]

    clusters = []
    for it in items:  # newest first
        if it.get("type") != "news":
            continue
        dt = parse_date(it)
        if not dt or (now - dt).total_seconds() > hours * 3600:
            continue
        title = re.sub(r"\s+", " ", it["title"]).strip()
        if len(title) < 25:
            continue
        ws = words(title)
        it = {**it, "title": title, "_w": ws, "_dt": dt}
        for c in clusters:
            if any(same_story(ws, x["_w"]) for x in c):
                c.append(it)
                break
        else:
            clusters.append([it])

    def is_posted(c):
        return any(x["id"] in posted_ids for x in c) or any(same_story(x["_w"], pw) for x in c for pw in posted_words)

    def size(c):
        return len({x["source"] for x in c})

    def newest(c):
        return max(x["_dt"] for x in c)

    fresh = [c for c in clusters if not is_posted(c) and newest(c) > last_post]
    pool = fresh or [c for c in clusters if not is_posted(c)]
    if not pool:
        return None, []
    best = max(pool, key=lambda c: (size(c), newest(c)))
    rank = {n: i for i, n in enumerate(SOURCE_RANK)}
    rep = min(best, key=lambda x: (rank.get(x["source"], 99), -x["_dt"].timestamp()))
    return rep, best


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
    if n and total and total > 1:  # counter pill top-left (carousels only)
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
    lines += ["", " ".join(relevant_hashtags(*[x["title"] for x in stories]))]
    return "\n".join(lines)[:2150]


# ---------- Reel (3 frames, 1080x1920) ----------
RW, RH = 1080, 1920
TIMER = "https://allf1news-hourly-timer.mhandleyesq.workers.dev"
PHOTO_BOX = (0, 300, 1080, 1110)  # where the zooming photo sits on frame 1 (4:3)


def get_summary(story, cluster=()):
    """Tries the story's own article, then up to two other outlets' versions of it."""
    tried = {story["link"]}
    s = get_summary_one(story)
    for x in sorted(cluster, key=lambda x: -x["_dt"].timestamp()):
        if s or len(tried) >= 3:
            break
        if x["link"] in tried:
            continue
        tried.add(x["link"])
        s = get_summary_one({"link": x["link"], "title": story["title"]})
    return s


def get_summary_one(story):
    """Asks the Cloudflare timer's AI for a short summary. Returns text or None."""
    q = urllib.parse.urlencode({"url": story["link"], "title": story["title"]})
    try:
        req = urllib.request.Request(f"{TIMER}/summarize?{q}", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            j = json.loads(r.read().decode())
    except Exception as e:
        print(f"summary request failed: {e}", file=sys.stderr)
        return None
    s = (j.get("summary") or "").strip()
    if not s:
        print(f"no summary: {j.get('error')}", file=sys.stderr)
        return None
    if not (40 <= len(s) <= 280) or "\n" in s:
        print("summary rejected (length/format)", file=sys.stderr)
        return None
    return s


def fallback_lines(story, cluster):
    """Frame-2 text when there's no AI summary: how other outlets put it."""
    seen, out = {story["source"]}, []
    for x in sorted(cluster, key=lambda x: -x["_dt"].timestamp()):
        if x["source"] in seen or same_story(x["_w"], story["_w"]) and x["title"].lower() == story["title"].lower():
            continue
        seen.add(x["source"])
        out.append((x["source"], x["title"]))
        if len(out) == 2:
            break
    return out


def frame_top(d, label):
    checker(d, 0, 30)
    brand(d, 60, 92, 52)
    fl = font(F_BOLD, 30)
    lw = d.textlength(label, font=fl) + 44
    skew_bar(d, RW - 60 - lw - 12, 94, lw, 52, YELLOW, 11)
    d.text((RW - 60 - lw + 10, 102), label, font=fl, fill=BLACK)


def reel_frame1_bg(story, p):
    """Frame 1 without the photo (the photo zoom is laid in by ffmpeg)."""
    img = Image.new("RGB", (RW, RH), BLACK)
    d = ImageDraw.Draw(img)
    frame_top(d, "F1 NEWS")
    x0, y0, x1, y1 = PHOTO_BOX
    d.rectangle([0, y1, RW, y1 + 12], fill=RED)
    d.rectangle([0, y1 + 12, RW, y1 + 20], fill=YELLOW)
    margin, maxw = 60, RW - 120
    y = y1 + 70
    f, size, lines = fit(d, story["title"].upper(), F_BOLD_OBL, maxw, 6, 76, 46)
    for ln in lines:
        d.text((margin, y), ln, font=f, fill=WHITE)
        y += int(size * 1.14)
    y += 24
    skew_bar(d, margin - 10, y, 320, 11, RED)
    skew_bar(d, margin + 330, y, 110, 11, YELLOW)
    fs = font(F_BOLD, 34)
    d.text((margin, RH - 150), f"via {story['source']}", font=fs, fill=YELLOW)
    checker(d, RH - 30, 30)
    return img


def reel_photo_still(photo_img, p):
    """The 4:3 photo (with its credit) at 2x size, for the slow zoom."""
    x0, y0, x1, y1 = PHOTO_BOX
    w, h = (x1 - x0) * 2, (y1 - y0) * 2
    ph = cover_crop(photo_img, w, h, 0.6)
    return ph


def reel_credit_overlay(p):
    """Credit strip drawn over the zooming photo (kept still)."""
    x0, y0, x1, y1 = PHOTO_BOX
    ov = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    f = font(F_REG, 24)
    t = credit_text(p)
    tw = d.textlength(t, font=f)
    d.rectangle([RW - tw - 28, y1 - 40, RW, y1], fill=(0, 0, 0, 255))
    d.text((RW - tw - 14, y1 - 34), t, font=f, fill=MUTED)
    return ov


def reel_frame2(story, photo_img, p, summary, others):
    img = Image.new("RGB", (RW, RH), BLACK)
    bg = cover_crop(photo_img, RW, RH, 0.6).filter(ImageFilter.GaussianBlur(18))
    img.paste(bg, (0, 0))
    img.paste(Image.new("RGB", (RW, RH), BLACK), (0, 0), Image.new("L", (RW, RH), 200))
    d = ImageDraw.Draw(img)
    frame_top(d, "THE STORY" if summary else "THE COVERAGE")
    margin, maxw = 70, RW - 140
    y = 420
    if summary:
        f, size, lines = fit(d, summary, F_BOLD, maxw, 9, 64, 40)
        for ln in lines:
            d.text((margin, y), ln, font=f, fill=WHITE)
            y += int(size * 1.3)
        y += 40
        fs = font(F_BOLD, 36)
        d.text((margin, y), f"Source: {story['source']}", font=fs, fill=YELLOW)
    elif others:
        fh = font(F_BOLD, 46)
        d.text((margin, y), "How others reported it:", font=fh, fill=YELLOW)
        y += 100
        for src, title in others:
            fsrc = font(F_BOLD, 40)
            d.text((margin, y), src.upper(), font=fsrc, fill=RED)
            y += 62
            f, size, lines = fit(d, "\u201c" + title + "\u201d", F_REG, maxw, 4, 58, 38)
            for ln in lines:
                d.text((margin, y), ln, font=f, fill=WHITE)
                y += int(size * 1.3)
            y += 50
    else:
        f, size, lines = fit(d, f"Reported by {story['source']}. Full details at allf1news.com", F_BOLD, maxw, 5, 60, 40)
        for ln in lines:
            d.text((margin, y), ln, font=f, fill=WHITE)
            y += int(size * 1.3)
    fc = font(F_REG, 24)
    t = credit_text(p)
    d.text((RW - d.textlength(t, font=fc) - 30, RH - 80), t, font=fc, fill=MUTED)
    checker(d, RH - 30, 30)
    return img


def reel_frame3():
    img = Image.new("RGB", (RW, RH), BLACK)
    d = ImageDraw.Draw(img)
    checker(d, 0, 30)
    checker(d, RH - 30, 30)
    f = font(F_BOLD_OBL, 120)
    x = (RW - (d.textlength("ALL ", font=f) + d.textlength("F1 ", font=f) + d.textlength("NEWS", font=f))) / 2
    for word, col in (("ALL ", WHITE), ("F1 ", RED), ("NEWS", WHITE)):
        d.text((x, 640), word, font=f, fill=col)
        x += d.textlength(word, font=f)
    skew_bar(d, 300, 800, 340, 14, RED)
    skew_bar(d, 660, 800, 120, 14, YELLOW)
    for txt, fnt, col, y in (("FULL STORY", font(F_BOLD_OBL, 84), WHITE, 900),
                             ("Link in bio", font(F_BOLD, 56), YELLOW, 1010),
                             ("allf1news.com", font(F_REG, 50), MUTED, 1100),
                             ("Follow for more F1 news", font(F_REG, 40), WHITE, 1280)):
        d.text(((RW - d.textlength(txt, font=fnt)) / 2, y), txt, font=fnt, fill=col)
    return img


def build_reel(out_dir, story, photo_img, p, summary, others):
    bg = os.path.join(out_dir, "f1_bg.png"); reel_frame1_bg(story, p).save(bg)
    ph = os.path.join(out_dir, "f1_photo.jpg"); reel_photo_still(photo_img, p).save(ph, quality=92)
    cr = os.path.join(out_dir, "f1_credit.png"); reel_credit_overlay(p).save(cr)
    f2 = os.path.join(out_dir, "f2.png"); reel_frame2(story, photo_img, p, summary, others).save(f2)
    f3 = os.path.join(out_dir, "f3.png"); reel_frame3().save(f3)
    x0, y0, x1, y1 = PHOTO_BOX
    D1, D2, D3, X = 4.0, 5.0, 2.5, 0.4
    n1 = int(D1 * 30)
    fc = (
        f"[1:v]zoompan=z='1+0.10*on/{n1}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={x1-x0}x{y1-y0}:fps=30,setsar=1[z];"
        f"[0:v][z]overlay={x0}:{y0}[a0];[a0][2:v]overlay=0:0,format=yuv420p,fps=30[v1];"
        f"[3:v]format=yuv420p,fps=30[v2];[4:v]format=yuv420p,fps=30[v3];"
        f"[v1][v2]xfade=transition=fade:duration={X}:offset={D1-X}[v12];"
        f"[v12][v3]xfade=transition=fade:duration={X}:offset={D1+D2-2*X}[v]"
    )
    mp4 = os.path.join(out_dir, "reel.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-loop", "1", "-framerate", "30", "-t", str(D1), "-i", bg,
           "-loop", "1", "-framerate", "30", "-t", str(D1), "-i", ph,
           "-loop", "1", "-framerate", "30", "-t", str(D1), "-i", cr,
           "-loop", "1", "-framerate", "30", "-t", str(D2), "-i", f2,
           "-loop", "1", "-framerate", "30", "-t", str(D3), "-i", f3,
           "-f", "lavfi", "-t", str(D1 + D2 + D3 - 2 * X), "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
           "-filter_complex", fc, "-map", "[v]", "-map", "5:a",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", mp4]
    import subprocess
    subprocess.run(cmd, check=True)
    cover = os.path.join(out_dir, "cover.jpg")
    first = Image.open(bg).convert("RGB")
    first.paste(cover_crop(photo_img, x1 - x0, y1 - y0, 0.6), (x0, y0))
    first.paste(Image.open(cr), (0, 0), Image.open(cr))
    first.save(cover, quality=90)
    for f in (bg, ph, cr):
        os.remove(f)
    return mp4, cover


def reel_caption(story, others_sources, p, summary):
    lines = [story["title"], ""]
    if summary:
        lines += [summary, ""]
    more = sorted({s for s in others_sources if s != story["source"]})
    lines.append(f"via {story['source']}" + (f", also covered by {', '.join(more[:4])}" if more else "") + ".")
    lines += ["Full story: link in bio 👉 allf1news.com", ""]
    lic = LICENSE_URL.get(p["license"], "")
    lines.append(f"📷 {p['author']} via Wikimedia Commons, {p['license']}" + (" (cropped)" if p["license"] != "CC0" else "") + (f" – {lic}" if lic else ""))
    lines += ["", " ".join(relevant_hashtags(story["title"], summary))]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo-dir", default=os.path.join(ROOT, ".ig-photo-cache"))
    ap.add_argument("--no-ai", action="store_true", help="skip the AI summary (use the fallback)")
    a = ap.parse_args()

    news = json.load(open(os.path.join(ROOT, "public/data/news.json")))
    photos = json.load(open(os.path.join(ROOT, "scripts/ig/photos.json")))
    state_path = os.path.join(ROOT, "ig/state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}

    story, cluster = pick_biggest(news["items"], state)
    if not story:
        print("No unposted story in the last 48 hours; not posting.", file=sys.stderr)
        print("SKIP")
        return
    print(f"Biggest story ({len({x['source'] for x in cluster})} outlets): {story['title']}", file=sys.stderr)

    now_et = datetime.datetime.now(ZoneInfo("America/New_York"))
    post_id = now_et.strftime("%Y%m%d-%H%M")
    out_dir = os.path.join(ROOT, "public/ig", post_id)
    os.makedirs(out_dir, exist_ok=True)

    story["team"] = team_of(story["title"])
    drv = driver_of(story["title"])
    used = set()
    for _ in range(4):
        p = choose_photo(story["team"], photos, state, used, drv)
        im = load_photo(p, a.photo_dir)
        if im is not None:
            break
    else:
        print("Could not download a photo; not posting.", file=sys.stderr)
        print("SKIP")
        return

    summary = None if a.no_ai else get_summary(story, cluster)
    others = [] if summary else fallback_lines(story, cluster)
    print("Frame 2:", ("AI summary: " + summary) if summary else ("fallback: " + json.dumps(others)), file=sys.stderr)

    build_reel(out_dir, story, im, p, summary, others)
    created = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    manifest = {"id": post_id, "created": created, "type": "reel",
                "video": f"{SITE}/ig/{post_id}/reel.mp4", "cover": f"{SITE}/ig/{post_id}/cover.jpg",
                "images": [], "caption": reel_caption(story, [x["source"] for x in cluster], p, summary),
                "user_tags": [{"username": h} for h in ig_tags_for(story["title"], summary)],
                "story": {"id": story["id"], "title": story["title"], "source": story["source"], "link": story["link"],
                          "team": story["team"], "outlets": sorted({x["source"] for x in cluster}), "photo": p["file"],
                          "summary": summary, "fallback": others}}
    json.dump(manifest, open(os.path.join(out_dir, "manifest.json"), "w"), ensure_ascii=False, indent=1)
    json.dump({"id": post_id, "created": created, "manifest": f"{SITE}/ig/{post_id}/manifest.json"},
              open(os.path.join(ROOT, "public/ig/latest.json"), "w"))

    state["posted"] = ([x["id"] for x in cluster] + state.get("posted", []))[:800]
    state["posted_words"] = ([sorted(story["_w"])] + state.get("posted_words", []))[:60]
    state["last_post"] = post_id
    state["last_post_time"] = created
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    json.dump(state, open(state_path, "w"), ensure_ascii=False, indent=1)
    print(post_id)


if __name__ == "__main__":
    main()
