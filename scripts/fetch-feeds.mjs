// Fetches every feed in sources.json and writes public/data/news.json.
// No dependencies: needs Node 18+ (built-in fetch).
// Usage: node scripts/fetch-feeds.mjs
import { readFile, writeFile, mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "public", "data", "news.json");
const MAX_ITEMS = 500;          // total stories kept on the site
const PER_SOURCE = 30;          // newest N stories taken from each feed per run
const MAX_AGE_DAYS = 60;        // drop stories older than this
const SUMMARY_LEN = 220;        // characters of excerpt shown (keep it short: headline + teaser + link)

const config = JSON.parse(await readFile(join(ROOT, "sources.json"), "utf8"));
const feeds = [
  ...(config.sources || []),
  ...(config.videos || []).filter((a) => a.url).map((a) => ({ type: "video", ...a })),
];

// ---------- tiny XML helpers ----------
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", hellip: "…", rsquo: "’", lsquo: "‘", rdquo: "”", ldquo: "“", ndash: "–", mdash: "—" };
function decode(s = "") {
  return s
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(+d))
    .replace(/&([a-z]+);/gi, (m, n) => ENTITIES[n.toLowerCase()] ?? m);
}
function stripHtml(s = "") {
  return decode(decode(s).replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/gi, "").replace(/<[^>]+>/g, " "))
    .replace(/\s+/g, " ")
    .trim();
}
function tag(block, name) {
  const m = block.match(new RegExp(`<${name}(?:\\s[^>]*)?>([\\s\\S]*?)</${name}>`, "i"));
  return m ? m[1].trim() : "";
}
function attr(block, name, attribute) {
  const m = block.match(new RegExp(`<${name}\\b[^>]*\\b${attribute}=["']([^"']+)["']`, "i"));
  return m ? decode(m[1]) : "";
}
function truncate(s, n) {
  if (s.length <= n) return s;
  const cut = s.slice(0, n);
  return cut.slice(0, cut.lastIndexOf(" ") > n * 0.6 ? cut.lastIndexOf(" ") : n).replace(/[,.;:\s]+$/, "") + "…";
}
function findImage(block) {
  const candidates = [
    attr(block, "media:thumbnail", "url"),
    attr(block, "media:content", "url"),
    /<enclosure[^>]+type=["']image/i.test(block) ? attr(block, "enclosure", "url") : "",
  ];
  const html = decode(tag(block, "content:encoded") || tag(block, "description") || tag(block, "content") || tag(block, "summary"));
  const img = html.match(/<img[^>]+src=["']([^"']+)["']/i);
  if (img) candidates.push(img[1]);
  return candidates.find((u) => /^https?:\/\//.test(u) && !/feedburner|pixel|gravatar|emoji|youtube\.com\/v\//i.test(u)) || "";
}

export function parseFeed(xml, source) {
  const isAtom = /<feed[\s>]/i.test(xml) && !/<rss[\s>]/i.test(xml);
  const blocks = xml.match(isAtom ? /<entry[\s>][\s\S]*?<\/entry>/gi : /<item[\s>][\s\S]*?<\/item>/gi) || [];
  return blocks.slice(0, source.type === "video" ? 8 : PER_SOURCE).map((b) => {
    const title = stripHtml(tag(b, "title"));
    let link = isAtom
      ? attr(b, 'link[^>]*rel=["\']alternate["\']', "href") || attr(b, "link", "href")
      : stripHtml(tag(b, "link")) || stripHtml(tag(b, "guid"));
    if (!link && isAtom) link = stripHtml(tag(b, "id"));
    const dateRaw = tag(b, "pubDate") || tag(b, "published") || tag(b, "updated") || tag(b, "dc:date");
    const date = new Date(stripHtml(dateRaw));
    const summary = truncate(stripHtml(tag(b, "description") || tag(b, "summary") || tag(b, "media:description") || tag(b, "content")), SUMMARY_LEN);
    return {
      id: link,
      title,
      link,
      summary: summary.replace(/\s*(The post .* appeared first on .*|Continue reading.*|\[…\])\s*$/i, "").trim(),
      image: findImage(b),
      date: isNaN(date) ? null : date.toISOString(),
      source: source.name,
      sourceUrl: source.site || "",
      type: source.type || "news",
    };
  }).filter((it) => it.title && /^https?:\/\//.test(it.link));
}

async function fetchFeed(source) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 20000);
  try {
    const res = await fetch(source.url, {
      signal: ctrl.signal,
      headers: { "User-Agent": "AllF1NewsBot/1.0 (+https://allf1news.com)", Accept: "application/rss+xml, application/atom+xml, application/xml, text/xml, */*" },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    let items = parseFeed(await res.text(), source);
    if (source.keywords?.length) {
      const words = source.keywords.map((k) => k.toLowerCase());
      items = items.filter((it) => {
        const text = `${it.title} ${it.summary}`.toLowerCase();
        return words.some((w) => new RegExp(`\\b${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`).test(text));
      });
    }
    console.log(`✓ ${source.name}: ${items.length} stories`);
    return { ok: true, items };
  } catch (err) {
    console.warn(`✗ ${source.name}: ${err.message}`);
    return { ok: false, items: [] };
  } finally {
    clearTimeout(timer);
  }
}

// For stories whose feed has no picture, use the article's own share picture (og:image),
// the same one that shows when the link is posted on social media.
async function findShareImage(url) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 10000);
  try {
    const res = await fetch(url, { signal: ctrl.signal, redirect: "follow", headers: { "User-Agent": "Mozilla/5.0 (compatible; AllF1NewsBot/1.0; +https://allf1news.com)", Accept: "text/html" } });
    if (!res.ok) return "";
    const html = (await res.text()).slice(0, 300000);
    for (const key of ["og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"]) {
      const re1 = new RegExp(`<meta[^>]+(?:property|name)=["']${key}["'][^>]*content=["']([^"']+)["']`, "i");
      const re2 = new RegExp(`<meta[^>]+content=["']([^"']+)["'][^>]*(?:property|name)=["']${key}["']`, "i");
      const m = html.match(re1) || html.match(re2);
      if (m) {
        const img = new URL(decode(m[1]), url).href;
        if (/^https?:\/\//.test(img) && !/logo|favicon|default|placeholder/i.test(img)) return img;
      }
    }
    return "";
  } catch { return ""; } finally { clearTimeout(timer); }
}

async function main() {
  let previous = [];
  try { previous = JSON.parse(await readFile(OUT, "utf8")).items || []; } catch {}

  const results = await Promise.all(feeds.map(fetchFeed));
  const fresh = results.flatMap((r) => r.items);
  const failed = feeds.filter((_, i) => !results[i].ok).map((f) => f.name);

  // merge: new copies win, old stories stay until they age out
  const byId = new Map(previous.map((it) => [it.id, it]));
  const nowIso = new Date().toISOString();
  for (const it of fresh) {
    const prev = byId.get(it.id);
    const future = it.date && new Date(it.date) > Date.now() + 36e5; // bogus future dates
    byId.set(it.id, { ...prev, ...it, image: it.image || prev?.image || "", date: (!future && it.date) || prev?.date || nowIso });
  }

  // fill in missing pictures (newest first, at most 60 per run, 6 at a time)
  const needImage = [...byId.values()].filter((it) => !it.image && !it.noImage && it.type !== "video")
    .sort((a, b) => new Date(b.date) - new Date(a.date)).slice(0, 60);
  for (let i = 0; i < needImage.length; i += 6) {
    await Promise.all(needImage.slice(i, i + 6).map(async (it) => {
      const img = await findShareImage(it.link);
      if (img) it.image = img; else it.noImage = true; // don't keep retrying articles without one
    }));
  }
  if (needImage.length) console.log(`Share pictures: found ${needImage.filter((it) => it.image).length} of ${needImage.length}`);

  const cutoff = Date.now() - MAX_AGE_DAYS * 864e5;
  const items = [...byId.values()]
    .filter((it) => new Date(it.date) >= cutoff)
    .sort((a, b) => new Date(b.date) - new Date(a.date))
    .slice(0, MAX_ITEMS);

  if (failed.length === feeds.length) {
    console.error("Every feed failed; keeping the old news.json.");
    process.exit(1);
  }
  if (JSON.stringify(items) === JSON.stringify(previous)) {
    console.log("No new stories; news.json left unchanged.");
    return;
  }
  await mkdir(dirname(OUT), { recursive: true });
  await writeFile(OUT, JSON.stringify({ updated: new Date().toISOString(), failed, items }, null, 1));
  console.log(`Wrote ${items.length} stories to public/data/news.json${failed.length ? ` (failed: ${failed.join(", ")})` : ""}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
