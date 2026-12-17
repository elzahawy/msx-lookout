# Market data

How MAX gets prices, checks them and stores them. Code: `services/analytics/max_analytics/market/`.

## Sources

| Source | Covers | Needs | State |
|---|---|---|---|
| Binance public market data | 5 crypto pairs in USDT, all timeframes, bid/ask | nothing | Checked live 2026-12-17 |
| European Central Bank | 8 forex pairs, one reference rate per working day | nothing | Checked live 2026-12-17 |
| MSX announcements (RSS) | Dividends, listings, capital changes and similar | nothing | Checked live 2026-12-17 |
| Twelve Data | US shares, SPY, gold, silver, oil, 4 indices | `MAX_TWELVEDATA_API_KEY` | **Not checked live** (no key); tested with controlled responses |
| MSX prices | 107 Muscat companies, daily | `MAX_MSX_UNOFFICIAL_API=true` | **Not checked live from MAX**; off by default because the endpoint is undocumented and permission isn't confirmed |
| Simulated | Two made-up instruments | `MAX_ENABLE_SIMULATED_DATA=true` | For tests and demos; refused in production |

Things to know:
- ECB rates are reference rates, not prices you can trade at. Open, high, low and close are equal.
- Crypto is priced in Tether (USDT), not US dollars.
- Twelve Data's reference lists had no S&P 500, Nasdaq 100 or Dow index, so MAX offers SPY, labelled as a fund.
- MSX history has no opening price. It is left empty, not guessed.

## Labels

Every bar has a source, a start time (UTC), the time it was received and a `data_class`:

- `delayed`: received less than 24 hours after the bar closed
- `historical`: received later than that
- `simulated`: made up

Nothing is labelled live, because MAX polls its sources and has no streaming feed.

## What happens to each bar

1. **Unfinished bars are skipped.** Only closed bars are stored.
2. **Impossible bars are rejected**, with the reason kept: zero or negative prices, high below low, open or close outside the range, future or misaligned times.
3. **Duplicates are ignored.** If the source corrected a bar, the correction is stored, and the old and new closing prices are recorded.
4. **Sudden moves are kept and flagged `spike`.** They could be real.
5. **Gaps are reported.** On exchanges a gap may be a public holiday; holiday calendars are not modelled.

Each attempt, including a failure, is recorded in `ingestion_runs`.

## When a source fails

Temporary faults are tried 3 times. After 3 failed runs in a row, a source is paused for 5 minutes. Stored prices are still returned, with a warning and the status `stale` when they are out of date.

## Commands

Run in `services/analytics`:

```
python -m max_analytics.cli ingest CRYPTO:BTCUSDT 1d --start 2024-01-01
python -m max_analytics.cli announcements
```

Opening a chart also fetches whatever is due. For updates in the background while MAX runs, set `MAX_SCHEDULER_ENABLED=true`.

## API (`/api/v1/market`, sign-in required)

`sources`, `instruments`, `candles`, `price`, `announcements`. Admin only: `ingest` (POST), `ingestion-runs`.

## Known limits

- Weekly and monthly bars are built from daily ones where a source lacks them. Incomplete periods are left out.
- Asking for dates before an instrument existed reports those bars as missing.
- Announcements are matched to companies by name, so a match can be missed or, rarely, wrong. The feed doesn't state its timezone; Muscat time is assumed.
- News articles arrive in Phase 12.

To add a source, implement `Provider` in `market/providers/` and list it in `build_providers`.
