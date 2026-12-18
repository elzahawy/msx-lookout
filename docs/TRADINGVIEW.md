# Alerts and TradingView

## Price alerts

Set one under any chart in the MAX tab. MAX checks active alerts about once a minute, but **only while it is running and the PC is awake**.

- "Above" fires when the bid is at or above your price; "below" when the ask is at or below it.
- Finished bars are checked too. A price reached between two checks, or while MAX was off, is noticed once those bars are downloaded, with the time it happened.
- Only prices from after the alert was created count. A bar that was already running then counts with its closing price only.
- An alert fires once. If prices are missing or out of date, the alert says so.
- Currencies use the ECB's daily rate, so those alerts can fire once per working day at most.
- Alerts are refused for markets without prices: MSX shares while MSX prices are off, and Twelve Data markets without a key. Lookout's own alerts for MSX shares are separate and unchanged.

**How you are told:** in the MAX tab, where the tab shows the number of new messages; as a browser pop-up while the page is open, if you turn that on; and by email, if you turn that on and email is set up (`MAX_EMAIL_BACKEND=smtp` and the `MAX_SMTP_*` settings).

| Setting | Default | Meaning |
|---|---|---|
| `MAX_ALERTS_ENABLED` | `true` | Check alerts in the background |
| `MAX_ALERTS_INTERVAL_SECONDS` | 60 | Time between checks (at least 15) |

## TradingView chart

"Show the TradingView chart" opens TradingView's free chart in a frame.

- **No raw data:** MAX can't read prices from it and never calculates with it. Its prices come from other venues, so they can differ from MAX's.
- **Not available:** MSX shares. The Muscat exchange isn't on TradingView's list of markets for widgets.
- **FTSE 100 and Nikkei 225** use a broker's version of the index.
- **Privacy:** the frame loads only when you ask for it. TradingView then sees your IP address and the symbol. It can't see MAX's page or your sign-in.
- **How it is embedded:** the frame uses the address that TradingView's own loader script builds. The script itself isn't used, because it would run next to the MAX sign-in. TradingView doesn't document that address, so the frame could need an update if they change it. Keep the TradingView link under the chart.

## Alerts sent by TradingView (webhooks)

The receiver is built and tested on this PC. **It has not received a real alert from TradingView**, because that needs a public address.

TradingView's rules (read 2026-12-17): 2-factor sign-in on the TradingView account, a public address on port 80 or 443, no IPv6, and an answer within 3 seconds. Check on their site whether your plan includes webhooks.

To use it you would need:

1. A domain and a tunnel program on this PC that gives MAX a public https address.
2. A tunnel rule that forwards **only** paths starting with `/api/v1/webhooks/tradingview/`. Forwarding everything would put your whole MAX sign-in page on the internet.
3. `MAX_WEBHOOK_PUBLIC_URL=https://your-address` in `services/analytics/.env`, then a restart.
4. MAX tab → Alerts → Create an address. Copy the address and message into the TradingView alert.

**Safety:** TradingView doesn't sign its messages, so the secret address is the only proof of the sender. Only its hash is stored, it's hidden in MAX's logs, and you can replace it at any time. Messages older than 5 minutes, repeats, oversized messages and more than 60 a minute are refused. They are shown to you as text only and never count as prices.
