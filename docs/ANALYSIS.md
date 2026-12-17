# Analysis engine

`max_analytics/quant` computes everything MAX says about a chart. No AI is involved, and the same bars always give the same result.

- **API:** `GET /api/v1/market/analysis?symbol=CRYPTO:BTCUSDT&timeframe=1d` (sign-in required)
- **In the app:** MAX tab → any instrument, below the chart
- **Input:** up to 400 stored, finished bars. At least 35 are needed; otherwise the answer is `ok: false` with the reason.

## What is computed

| Item | Method |
|---|---|
| SMA 20/50/200, EMA 12/26 | EMA starts from the SMA of its first bars |
| RSI 14, ATR 14 | Wilder's smoothing |
| MACD 12/26/9, Bollinger 20/2 | Standard definitions |
| Volatility | Standard deviation of the last 20 log returns; annualised where bars per year are known |
| Support / resistance | Swing highs and lows of the last 120 bars, grouped when within half an ATR |
| Fibonacci | Between the high and low of the last 120 bars |
| Trend | Three checks (price vs 50-bar average, 20- vs 50-bar average, swing direction). "Up" or "down" needs two in favour and none against. |
| Candlestick patterns, volume ratio | Last bars only; left out when the source has no opening prices or volume |

`points_up` and `points_down` always list both sides. `limits` says what was left out and why. `warnings` and `status` say whether the prices are out of date.

## What it is not

It describes past prices. It isn't a forecast, a probability or a trading signal, and none of these rules has been tested for profitability (backtesting is Phase 11).

## Tests

`tests/test_quant.py` compares RSI and EMA with published worked examples, and checks edge cases and that later bars can't change earlier values.
