import { assertEquals, assertThrows } from "jsr:@std/assert@1";
import { isUniqueViolation, priceRowIssue, recentTradingDays, shouldFireAlert } from "./rules.ts";

Deno.test("priceRowIssue: accepts a normal row", () => {
  assertEquals(priceRowIssue({ symbol: "BKMB", close: 1.4, prevClose: 1.38, high: 1.41, low: 1.37 }), null);
});

Deno.test("priceRowIssue: drops close <= 0 or null", () => {
  assertEquals(priceRowIssue({ symbol: "X", close: 0, prevClose: 1, high: null, low: null }), "X: close=0");
  assertEquals(priceRowIssue({ symbol: "X", close: -1, prevClose: 1, high: null, low: null }), "X: close=-1");
  assertEquals(priceRowIssue({ symbol: "X", close: null, prevClose: 1, high: null, low: null }), "X: close=null");
});

Deno.test("priceRowIssue: drops high < low", () => {
  assertEquals(priceRowIssue({ symbol: "X", close: 1, prevClose: 1, high: 0.5, low: 0.9 }), "X: high<low");
});

Deno.test("priceRowIssue: drops a >25% single-day move", () => {
  assertEquals(
    priceRowIssue({ symbol: "X", close: 1.3, prevClose: 1.0, high: 1.3, low: 1.0 }),
    "X: 1->1.3 moved >25%",
  );
});

Deno.test("priceRowIssue: keeps a move at exactly 25% (boundary is inclusive)", () => {
  assertEquals(priceRowIssue({ symbol: "X", close: 1.25, prevClose: 1.0, high: 1.25, low: 1.0 }), null);
});

Deno.test("priceRowIssue: no prevClose (0 or null) skips the move check instead of dividing by zero", () => {
  assertEquals(priceRowIssue({ symbol: "X", close: 5, prevClose: 0, high: null, low: null }), null);
  assertEquals(priceRowIssue({ symbol: "X", close: 5, prevClose: null, high: null, low: null }), null);
});

Deno.test("shouldFireAlert: 'below' fires at or under the threshold", () => {
  assertEquals(shouldFireAlert("below", 1.4, 1.4), true);
  assertEquals(shouldFireAlert("below", 1.4, 1.39), true);
  assertEquals(shouldFireAlert("below", 1.4, 1.41), false);
});

Deno.test("shouldFireAlert: 'above' fires at or over the threshold", () => {
  assertEquals(shouldFireAlert("above", 1.4, 1.4), true);
  assertEquals(shouldFireAlert("above", 1.4, 1.41), true);
  assertEquals(shouldFireAlert("above", 1.4, 1.39), false);
});

Deno.test("shouldFireAlert: unknown condition does not fire", () => {
  assertEquals(shouldFireAlert("sideways", 1.4, 1.5), false);
  assertEquals(shouldFireAlert("", 1.4, 1.0), false);
});

Deno.test("recentTradingDays: skips the Fri/Sat weekend and excludes today", () => {
  // 2026-12-10 is a Thursday; the 7 days before are Thu 3 .. Wed 9, minus Fri 4 / Sat 5
  assertEquals(recentTradingDays("2026-12-10"), ["2026-12-03", "2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09"]);
});

Deno.test("recentTradingDays: crosses a month boundary, oldest first", () => {
  assertEquals(recentTradingDays("2026-12-02", 4), ["2026-11-29", "2026-11-30", "2026-12-01"]);
});

Deno.test("recentTradingDays: rejects an unparseable date instead of returning garbage", () => {
  assertThrows(() => recentTradingDays("not-a-date"));
});

Deno.test("isUniqueViolation: only a 409 carrying Postgres 23505 counts as a duplicate", () => {
  assertEquals(isUniqueViolation(409, '{"code":"23505","message":"duplicate key value"}'), true);
  assertEquals(isUniqueViolation(409, '{"code":"23503","message":"foreign key"}'), false);
  assertEquals(isUniqueViolation(400, '{"code":"23505"}'), false);
});
