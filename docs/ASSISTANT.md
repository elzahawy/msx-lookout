# AI assistant ("Ask MAX")

Answers questions in the MAX tab using data MAX has looked up, and shows what each answer was based on.

> **Not yet tested with the real AI service.** No API key has been set up, so it has only run against controlled responses.

## Switch it on

1. Create an API key at https://console.anthropic.com. Usage is billed to that account; setting a monthly spend limit there is a good idea.
2. Open `services/analytics/.env` in Notepad and add this line, with your key after the `=`:

   ```
   MAX_ANTHROPIC_API_KEY=
   ```

3. Close the MAX window and start `Start MAX.cmd` again.

Never put the key in a chat, an email or any file Git tracks. `.env` is ignored by Git.

| Setting | Default | Meaning |
|---|---|---|
| `MAX_AI_QUESTIONS_PER_DAY` | 50 | Limit per user. Deleting a conversation doesn't reset it. |
| `MAX_AI_MODEL` | `claude-opus-5-5` | Model |
| `MAX_AI_EFFORT` | `medium` | `low` is cheaper, `high` is more thorough |

One question usually takes several model calls, because each lookup is a round trip.

## How an answer is made

1. The model receives the question, the last 8 answered questions of the conversation as text, and the list of lookups it may ask for.
2. MAX runs the lookups: instruments, price, analysis, price history, MSX announcements, the user's watchlist and journal, and exact arithmetic. All are read-only.
3. Each result gets an ID (`E1`, `E2`, …) that the answer refers to.
4. MAX compares every number in the answer with those results and the question. If any are missing, the model gets one chance to correct them. Numbers still missing are shown in a warning.
5. The question, the answer and its data are stored in the local database.

Arithmetic only accepts numbers already in the data or the question, plus a few constants such as 100, so an invented price can't be turned into a "verified" one.

## What the number check can't do

- It doesn't notice a real number attached to the wrong thing, such as a support level called resistance.
- It doesn't check statements without numbers, and it ignores whole numbers below 10, dates and years.
- A number from the user's question counts as known.

Read answers as explanations to check against the chart, not as facts.

## Privacy

- **Sent to Anthropic:** the question, the conversation and the results of the lookups. This can include the user's watchlist and journal. The model is told to open them only when the question is about them, but that is an instruction, not a technical barrier.
- **Not sent by MAX:** the account's email address, password or ID.
- **Fallback:** if a safety filter declines a question, Anthropic may have another of its Claude models answer it. The model that answered is stored with the answer.
- **Logs:** question text is kept out of the logs and the audit log.

## Market briefing and reading aloud

When you open **Markets** in the MAX tab, a briefing card appears at the top.

- **The table** is worked out by MAX on this PC from daily candles: last close, change, trend and RSI. It uses no AI and costs nothing. It shows your watchlist first, then Bitcoin, Ethereum, gold and the main dollar pairs, up to 8 markets. A market is left out when MAX has no prices for it, so gold appears only after a Twelve Data key is added.
- **The AI briefing** below it is an ordinary assistant answer to a fixed question about those markets, with the same sources and number check. It is made at most once every 4 hours per user and saved as a conversation called "Market briefing …". Opening MAX again within 4 hours shows the saved one, so it doesn't use another question. A failed briefing isn't reused. Without an API key only the table is shown.
- **Reading aloud** uses the browser's built-in voice; no text is sent anywhere for it. By default the briefing is read aloud once each time the page is loaded. It can be switched off under Alerts → "How to tell you". Every answer also has **Read aloud** and **Stop** buttons. Arabic text is read with an Arabic voice if the PC has one.

## What it doesn't do

It can't trade, change settings or write to the journal. It is told not to give buy or sell advice, price predictions or probabilities. It has no news articles (Phase 12) and no trading signals (Phase 7).

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/assistant/status` | Is it available, and how many questions are left today |
| `POST /api/v1/assistant/ask` | `{question, conversation_id?}`. Can take minutes; one question at a time per user |
| `POST /api/v1/assistant/briefing` | Market briefing, reused for 4 hours: `{conversation_id, answer, cached}` |
| `GET /api/v1/market/overview` | The free briefing table (no AI) |
| `GET /api/v1/assistant/conversations`, `GET` / `DELETE …/{id}` | Conversations |
| `GET` / `POST /api/v1/journal`, `DELETE …/{id}` | Decision journal |

To use another AI vendor, implement `LlmProvider` in `max_analytics/ai/provider.py`.
