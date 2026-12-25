// Builds the About/Contact/Privacy pages, the Stories section and sitemap.xml
// from the Markdown files in content/. No dependencies: Node 18+.
// Usage: node scripts/build-pages.mjs
import { readFile, writeFile, mkdir, readdir, rm } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const SITE = "https://allf1news.com";
const PUB = join(ROOT, "public");
// Google Analytics: paste this site's Measurement ID (G-...) here to turn it on.
const GA_ID = "G-DLWWJYC7NP";
const ga = GA_ID ? `<script async src="https://www.googletagmanager.com/gtag/js?id=${GA_ID}"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('js',new Date());gtag('config','${GA_ID}');</script>
` : "";

const esc = (s = "") => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const slugify = (s) => s.toLowerCase().replace(/\.md$/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

// ---------- front matter + tiny Markdown ----------
function parse(src) {
  const meta = {};
  let body = src.replace(/^﻿/, "");
  const m = body.match(/^---\s*\n([\s\S]*?)\n---\s*\n?/);
  if (m) {
    for (const line of m[1].split("\n")) {
      const kv = line.match(/^([A-Za-z_]+)\s*:\s*(.*)$/);
      if (kv) meta[kv[1].toLowerCase()] = kv[2].trim().replace(/^["']|["']$/g, "");
    }
    body = body.slice(m[0].length);
  }
  return { meta, body };
}
function inline(s) {
  return esc(s)
    .replace(/!\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)/g, '<img src="$2" alt="$1" loading="lazy">')
    .replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/|mailto:)[^)\s]+)\)/g, (_, t, u) =>
      `<a href="${u}"${/^https?:/.test(u) && !u.startsWith(SITE) ? ' target="_blank" rel="noopener"' : ""}>${t}</a>`)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
}
function youtube(line) {
  const m = line.trim().match(/^https?:\/\/(?:www\.)?(?:youtube\.com\/watch\?v=|youtu\.be\/)([\w-]{6,})\S*$/);
  return m ? `<div class="video"><iframe src="https://www.youtube-nocookie.com/embed/${m[1]}" title="YouTube video" loading="lazy" allowfullscreen allow="encrypted-media; picture-in-picture"></iframe></div>` : null;
}
export function markdown(md) {
  const out = [];
  let para = [], list = null;
  const flushPara = () => { if (para.length) out.push(`<p>${inline(para.join(" "))}</p>`); para = []; };
  const flushList = () => { if (list) out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`); list = null; };
  let table = null;
  const flushTable = () => {
    if (!table) return;
    const rows = table.filter((r) => !/^\|?\s*:?-{2,}/.test(r)).map((r) => r.replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
    const [head, ...body] = rows;
    out.push(`<table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
    table = null;
  };
  for (const raw of md.replace(/\r/g, "").split("\n")) {
    const line = raw.trimEnd();
    let m;
    if (/^\|.*\|$/.test(line.trim())) { flushPara(); flushList(); (table ||= []).push(line.trim()); continue; }
    flushTable();
    if (!line.trim()) { flushPara(); flushList(); continue; }
    if (/^<!--.*-->$/.test(line.trim())) continue; // notes to yourself, never shown
    // a photo on its own line; the caption may contain links, e.g. ![Caption. Photo: [Name](https://...), CC BY 2.0](https://...jpg)
    if ((m = line.trim().match(/^!\[((?:[^\[\]]|\[[^\[\]]*\]\([^()\s]*\))*)\]\((https?:\/\/[^)\s]+)\)$/))) { flushPara(); flushList(); out.push(`<figure><img src="${esc(m[2])}" alt="${esc(m[1].replace(/\s*Photo:.*$/i, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1"))}" loading="lazy"><figcaption>${inline(m[1])}</figcaption></figure>`); continue; }
    // "[▶ Title](https://www.youtube.com/watch?v=ID)" on its own line: a clickable video thumbnail that opens YouTube.
    // Use it for videos whose owner blocks playing them on other sites (official F1 videos do).
    if ((m = line.trim().match(/^\[▶\s*([^\]]+)\]\((https?:\/\/(?:www\.)?(?:youtube\.com\/watch\?v=|youtu\.be\/)([\w-]{6,})\S*)\)$/))) {
      flushPara(); flushList();
      out.push(`<a class="video ytlink" href="${esc(m[2])}" target="_blank" rel="noopener" style="display:block;text-decoration:none;overflow:hidden;border-radius:6px;background:#000 url('https://i.ytimg.com/vi/${m[3]}/hqdefault.jpg') center/cover no-repeat">` +
        `<span aria-hidden="true" style="position:absolute;left:50%;top:50%;width:68px;height:48px;margin:-24px 0 0 -34px;background:#FF0000;border-radius:12px"><span style="position:absolute;left:27px;top:12px;border-left:20px solid #fff;border-top:12px solid transparent;border-bottom:12px solid transparent"></span></span>` +
        `<span style="position:absolute;left:0;right:0;bottom:0;padding:34px 14px 12px;background:linear-gradient(transparent,rgba(0,0,0,.88));color:#fff;font-weight:700;line-height:1.3">${inline(m[1])}<br><span style="font-weight:400;font-size:.85em;opacity:.85">Watch on YouTube ↗</span></span></a>`);
      continue;
    }
    const yt = youtube(line);
    if (yt) { flushPara(); flushList(); out.push(yt); continue; }
    if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { flushPara(); flushList(); const n = Math.min(m[1].length + 1, 4); out.push(`<h${n}>${inline(m[2])}</h${n}>`); continue; }
    if ((m = line.match(/^>\s?(.*)$/))) { flushPara(); flushList(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
    if ((m = line.match(/^\s*[-*]\s+(.*)$/))) { flushPara(); if (!list || list.tag !== "ul") { flushList(); list = { tag: "ul", items: [] }; } list.items.push(m[1]); continue; }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { flushPara(); if (!list || list.tag !== "ol") { flushList(); list = { tag: "ol", items: [] }; } list.items.push(m[1]); continue; }
    if (/^(-{3,}|\*{3,})$/.test(line.trim())) { flushPara(); flushList(); out.push("<hr>"); continue; }
    flushList(); para.push(line.trim());
  }
  flushPara(); flushList(); flushTable();
  return out.join("\n");
}

// ---------- page layout ----------
function layout({ title, description, path, body, image }) {
  const url = SITE + path;
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
${ga}<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-4663282132252896" crossorigin="anonymous"></script>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)} | All F1 News</title>
<meta name="description" content="${esc(description || "")}">
<link rel="canonical" href="${url}">
<meta property="og:title" content="${esc(title)}">
<meta property="og:description" content="${esc(description || "")}">
<meta property="og:url" content="${url}">
${image ? `<meta property="og:image" content="${esc(image)}">\n` : ""}<meta name="theme-color" content="#0B0B0D">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Saira+Condensed:ital,wght@1,800&family=Saira:wght@400;600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/site.css?v=2">
</head>
<body>
<nav class="toplinks" aria-label="Site"><div class="wrap"><a href="/">News</a><a href="/stories/">Stories</a><a href="/about">About</a><a href="/contact">Contact</a></div></nav>
<header class="mast mini"><div class="wrap"><a class="logo" href="/" aria-label="All F1 News, home"><span class="flag" aria-hidden="true"></span><span class="w1">All</span><span class="w2">F1</span><span class="w3">News</span></a></div></header>
<main class="wrap page">
${body}
</main>
<footer><div class="wrap">
<strong>All F1 News</strong>
<span><a href="/stories/">Stories</a> · <a href="/about">About</a> · <a href="/contact">Contact</a> · <a href="/privacy">Privacy policy</a></span>
<small>All F1 News is an independent news website. It is not affiliated with Formula 1, the FIA or any team. F1 and Formula 1 are trademarks of Formula One Licensing B.V.</small>
</div></footer>
</body>
</html>
`;
}
const fmtDate = (d) => new Date(d + "T12:00:00Z").toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });

async function list(dir) {
  try { return (await readdir(dir)).filter((f) => f.endsWith(".md") && !f.startsWith("_")).sort(); } catch { return []; }
}

async function main() {
  const urls = [{ loc: "/", changefreq: "hourly" }];

  // 1) simple pages: content/pages/about.md -> public/about.html
  for (const f of await list(join(ROOT, "content", "pages"))) {
    const { meta, body } = parse(await readFile(join(ROOT, "content", "pages", f), "utf8"));
    const slug = slugify(f);
    const title = meta.title || slug;
    const html = layout({ title, description: meta.description, path: "/" + slug, body: `<article class="prose"><h1>${esc(title)}</h1>\n${markdown(body)}</article>` });
    await writeFile(join(PUB, slug + ".html"), html);
    urls.push({ loc: "/" + slug, lastmod: meta.updated });
    console.log("page", slug);
  }

  // 2) stories: content/stories/2026-12-07-some-title.md -> public/stories/<slug>.html
  const storyDir = join(PUB, "stories");
  await rm(storyDir, { recursive: true, force: true });
  await mkdir(storyDir, { recursive: true });
  const stories = [];
  for (const f of await list(join(ROOT, "content", "stories"))) {
    const { meta, body } = parse(await readFile(join(ROOT, "content", "stories", f), "utf8"));
    if (!meta.title || /^(yes|true)$/i.test(meta.draft || "")) continue;
    const date = /^\d{4}-\d{2}-\d{2}$/.test(meta.date || "") ? meta.date : (f.match(/^(\d{4}-\d{2}-\d{2})/) || [])[1] || new Date().toISOString().slice(0, 10);
    const slug = slugify(f.replace(/^\d{4}-\d{2}-\d{2}-/, ""));
    const image = /^https?:\/\//.test(meta.image || "") ? meta.image : "";
    const summary = meta.summary || body.replace(/[#>*_\[\]()!-]/g, "").replace(/\s+/g, " ").trim().slice(0, 180);
    stories.push({ title: meta.title, date, slug, image, summary, author: meta.author || "" });
    const page = `<article class="prose story">
<p class="kicker"><time datetime="${date}">${fmtDate(date)}</time>${meta.author ? ` · By ${esc(meta.author)}` : ""}</p>
<h1>${esc(meta.title)}</h1>
${image ? `<img class="hero" src="${esc(image)}" alt="">` : ""}
${markdown(body)}
<p class="back"><a href="/stories/">More stories</a></p>
</article>`;
    await writeFile(join(storyDir, slug + ".html"), layout({ title: meta.title, description: summary, path: "/stories/" + slug, body: page, image }));
    urls.push({ loc: "/stories/" + slug, lastmod: date });
  }
  stories.sort((a, b) => b.date.localeCompare(a.date));

  const cards = stories.map((s) => `<li class="card">
<a href="/stories/${s.slug}">${s.image ? `<img src="${esc(s.image)}" alt="" loading="lazy">` : `<span class="noimg" aria-hidden="true">${esc(s.title[0])}</span>`}</a>
<div><p class="kicker"><time datetime="${s.date}">${fmtDate(s.date)}</time></p>
<h2><a href="/stories/${s.slug}">${esc(s.title)}</a></h2>
<p>${esc(s.summary)}</p></div></li>`).join("\n");
  await writeFile(join(storyDir, "index.html"), layout({
    title: "Stories",
    description: "Original Formula 1 news, analysis and features from All F1 News.",
    path: "/stories/",
    body: `<h1 class="pagetitle">Stories</h1>\n<p class="lede">Our own reporting, race reports and analysis.</p>\n${stories.length ? `<ul class="cards">${cards}</ul>` : `<p class="empty">The first stories are coming soon.</p>`}`,
  }));
  urls.push({ loc: "/stories/", lastmod: stories[0]?.date });
  await writeFile(join(PUB, "data", "stories.json"), JSON.stringify({ stories: stories.slice(0, 6) }, null, 1));

  // 3) sitemap
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${urls.map((u) => `  <url><loc>${SITE}${u.loc}</loc>${u.lastmod ? `<lastmod>${u.lastmod}</lastmod>` : ""}${u.changefreq ? `<changefreq>${u.changefreq}</changefreq>` : ""}</url>`).join("\n")}
</urlset>
`;
  await writeFile(join(PUB, "sitemap.xml"), xml);
  console.log(`Built ${stories.length} stories, sitemap with ${urls.length} URLs`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
