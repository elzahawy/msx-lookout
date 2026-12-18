# MSX Lookout

Track Muscat Stock Exchange (MSX) prices on your machine: watchlist, charts, alerts, daily digests. No account needed.

> **Heads-up:** there is no login yet. Anyone who has the API URL can read *and change* the shared watchlist, alerts and settings (including the digest email address). User accounts arrive in MAX Phase 2 ([roadmap](docs/DEVELOPMENT_ROADMAP.md)).

Tauri (Windows) · static web client · Supabase

![Terminal view](docs/image-1.png)

## Quickstart

Grab the latest Windows build from Releases. The desktop app checks GitHub for updates and can pull a newer build when one is out, so you are not stuck on whatever version this README was written against.

Install or run it. Same UI as the static page (`web/index.html`); browse prices and charts with no login.

That's it.

Sunday through Thursday, after MSX closes, ingest runs and history piles up (nothing overwritten). Alerts and the daily summary email are optional; leave the address blank if you do not want mail.

## How it works

![How it works](docs/how-it-works.png)

One Supabase project holds prices, companies, watchlist, alerts. Scheduled Edge Functions handle ingest, digest, alerts, company refresh, weekly backup. The static site can live on GitHub Pages; email goes through Resend when you configure it.

Announcements (splits, dividends, listings) get filed against the right ticker. Roughly two years of MSX history from mid-2024 onward is already in the dataset so older positions are not blank slates.

## The app

One web page is the front door. My stocks is your watchlist. Browse is every listed name (filter, sectors, flags for quiet or liquidation names). Click a stock to log a position; it sanity-checks your buy price against history but does not block you.

![The app](docs/image.png)

Charts: candles or area, volume, drawing tools, compare two periods. Settings: theme, refresh cadence, email toggles:

```
1 - all email notifications
2 - new listings and delistings
3 - update failure alerts
```

MSX down? Last confirmed price stays visible with a timestamp. Offline mode keeps the last good pull on disk; writes queue until you are back online.

## Build from source

Until an installer is on Releases, `cargo tauri dev` opens the window. Expect rough edges; open an issue if something snaps.

Works today. Open an issue if you want something fixed and you are not sending the change yourself. Open a PR when you already have a specific fix, and say what you changed.

## Development

**MAX on your PC (Windows):** after the [one-time setup](services/analytics/README.md), double-click `Start MAX.cmd`. MSX Lookout opens at http://127.0.0.1:8100 with a working **MAX** tab: crypto and forex prices, charts, [technical analysis](docs/ANALYSIS.md) and MSX announcements, plus [price alerts and TradingView charts](docs/TRADINGVIEW.md). The MAX tab opens with a market briefing that can be read aloud. Its AI part and the "Ask MAX" assistant need [your own API key](docs/ASSISTANT.md) and haven't been tested with the real AI service yet. Markets MAX has no prices for, such as gold without a Twelve Data key, open the TradingView candle chart instead. Trading signals are not built yet. Opened from anywhere else, the MAX tab only says that MAX isn't running there.

Setup, checks, environment variables and deployment: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). The project is growing into **MAX — Market Analysis eXpert**. Read [docs/PROJECT_AUDIT.md](docs/PROJECT_AUDIT.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md). The new Python analytics service lives in [services/analytics](services/analytics/README.md).
