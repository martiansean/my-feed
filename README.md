# My Feed

A news start page. GitHub runs `system/engine/fetch.py` about every 30 minutes and publishes the page, so visitors only need the link.

## Put it online

1. Create a public GitHub repository and push this folder to its `main` branch. Include the hidden `.github` folder.
2. In the repository, open **Settings → Pages** and set **Source** to **GitHub Actions**.
3. Open **Actions → Update news → Run workflow**. When it finishes, the link is shown on the run and under Settings → Pages.

GitHub may start a scheduled run late, and pauses schedules in public repositories after 60 days without activity. To resume, open Actions → Update news and enable it.

## Run it on your own computer

It needs Python 3.9 or later and no extra packages. On a Mac, `xcode-select --install` installs Python.

```
python3 serve.py
```

Then open http://localhost:8000. Press Ctrl-C in Terminal to stop. For newer headlines, run `python3 system/engine/fetch.py` in a second Terminal window and press Refresh. On Windows, use `py` instead of `python3`. Opening `index.html` by double-clicking does not work, because browsers do not let a file load the news data.

## Good to know

- **Refresh** loads the newest published headlines. It does not start a new fetch; use Run workflow for that.
- **Loading**: the page loads one side's headlines first. The other side and most summaries load when they are needed.
- **Summaries** are the outlet's own text. Reuters, TechCrunch and ไทยรัฐ come through Google News, which gives headlines only.
- **Most covered** matches similar headlines within one side, not between Thai and English.
- **Categories** come from `SECTIONS` and `WORDS` in `system/engine/fetch.py`. Sport and culture are left out (`HIDDEN`).
- **Add an outlet**: a line in `FEEDS` in `fetch.py` (and `THAI_OUTLETS` if it is Thai), the same name in `LOGO` in `index.html` (Thai outlets are the first 11; adjust that number), and a square PNG in `system/assets/logos`.
- **Change how often it updates**: the `cron` line in `.github/workflows/update.yml`.
- **Keys**: `/` search, `J` and `K` next and previous headline, `R` refresh, `Esc` back.
