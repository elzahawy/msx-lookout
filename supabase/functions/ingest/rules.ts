// Pure ingest decision rules — no fetch, no env vars, so these are unit-tested
// directly (see rules_test.ts) instead of only ever being exercised by a live run.

// why one today's-market-watch row should be dropped, or null if it's fine
export function priceRowIssue(
  r: { symbol: string; close: number | null; prevClose: number | null; high: number | null; low: number | null },
): string | null {
  if (r.close == null || r.close <= 0) return `${r.symbol}: close=${r.close}`;
  if (r.high != null && r.low != null && r.high < r.low) return `${r.symbol}: high<low`;
  if (r.prevClose && Math.abs(r.close / r.prevClose - 1) > 0.25) return `${r.symbol}: ${r.prevClose}->${r.close} moved >25%`;
  return null;
}

export function shouldFireAlert(condition: string, threshold: number, close: number): boolean {
  if (condition === "below") return close <= threshold;
  if (condition === "above") return close >= threshold;
  return false;
}

// MSX trading weekdays in the `lookback` calendar days before `today` (YYYY-MM-DD),
// oldest first, `today` excluded. Used by catch-up so it checks each candidate day
// directly instead of scanning a capped page of price rows.
export function recentTradingDays(today: string, lookback = 7): string[] {
  const end = Date.parse(today + "T00:00:00Z");
  if (Number.isNaN(end)) throw new Error(`bad date: ${today}`);
  const out: string[] = [];
  for (let i = lookback; i >= 1; i--) {
    const d = new Date(end - i * 86400000);
    const dow = d.getUTCDay();
    if (dow === 5 || dow === 6) continue; // MSX weekend: Fri, Sat (same rule as isTradingDay)
    out.push(d.toISOString().slice(0, 10));
  }
  return out;
}

// PostgREST answers a unique-constraint violation with 409 and Postgres code 23505.
// Inserting a row that already exists is "already have it", not a failure.
export function isUniqueViolation(status: number, body: string): boolean {
  return status === 409 && body.includes("23505");
}
