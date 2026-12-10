# allf1news.com

A Formula 1 news site that keeps itself up to date:

- **News sites**: every hour a GitHub Action reads their RSS feeds and saves the latest headlines to `public/data/news.json`. The site shows the headline, a short teaser and a link to the original story.
- **Video**: YouTube channel feeds work the same way (`videos` in `sources.json`).
- **Our stories**: Markdown files in `content/stories/` become pages under `/stories/`.
- **Standings**: edit `public/data/standings.json`.
- **Hosting**: Cloudflare Pages, free, using **Direct Upload**. The Action publishes the site itself, so these deploys don't count toward Cloudflare's 500 builds/month (that limit is per Cloudflare account and is shared with allreggaenews.com, which uses Git builds).

```
sources.json                        ← the list of news sites and video channels
scripts/fetch-feeds.mjs             ← reads the feeds (no installs needed)
scripts/build-pages.mjs             ← builds About/Contact/Privacy, Stories, sitemap
.github/workflows/update-news.yml   ← runs both every hour and publishes to Cloudflare
public/                             ← the website
content/stories/                    ← original stories (copy _TEMPLATE.md)
```

## One-time setup

1. **Cloudflare API token**: Cloudflare dashboard → My Profile → API Tokens → Create Token → *Create Custom Token*. Permission: **Account → Cloudflare Pages → Edit**. Create it and copy it.
2. **GitHub secrets**: in this repo, Settings → Secrets and variables → Actions → New repository secret:
   - `CLOUDFLARE_API_TOKEN` = the token
   - `CLOUDFLARE_ACCOUNT_ID` = your Cloudflare account ID (on the dashboard's Account home, or in the URL after `dash.cloudflare.com/`)
3. **Actions write access**: Settings → Actions → General → Workflow permissions → **Read and write**.
4. **Run it**: Actions tab → *Update F1 news* → Run workflow. This creates the `allf1news` Pages project and publishes it to `allf1news.pages.dev`.
5. **Domain**: Workers & Pages → allf1news → Custom domains → add `allf1news.com` and `www.allf1news.com`.

## Everyday editing (all on github.com)

- **New story**: open `content/stories`, *Add file → Create new file*, name it like `2027-03-08-australian-gp-report.md`, paste in `_TEMPLATE.md`, write, commit. Live in a couple of minutes.
- **Add a news site**: add a line to `sources.json`. Use `keywords` for sites that cover more than F1 (see Motorsport Week).
- **Add a YouTube channel**: add to `videos` with `https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID`.
- **Google Analytics**: put the site's `G-…` ID in `GA_ID` at the top of `scripts/build-pages.mjs`, and paste the tag into `public/index.html`.

If a feed stops working, the Action log shows a ✗ next to it. The rest of the site keeps updating.

## Ground rules

- Headlines and short teasers only, always linked to the publisher. Never copy whole articles.
- Don't use the official F1 logo, team logos or photos you don't have rights to.
