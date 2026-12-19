"""Register the 'Flipping' strategy (micro-account compounding scalp playbook)."""
import sys, os
sys.path.insert(0, os.path.expanduser("~/aytrades-mac"))
import strategy

DESC = (
    "FLIPPING — micro-account compounding scalp playbook ($10 -> $500). "
    "Fast ICT/SMC scalps on Volatility indices only (V75 / V100 / V250 / V50 / V25). "
    "One trade at a time, 5RR target, stop to breakeven at 2RR, no add-ons, no averaging. "
    "Risk is taken from the ladder: Stage 1 = 25% of balance per trade, and only the ladder "
    "moves up after a 5RR win. Two consecutive losses in a day = day over, walk away. "
    "A valid sweep is a MULTI-CANDLE run (3+ candles) through a swing level, never a 1-2 candle poke."
)

STEPS = [
    {
        "text": "KILLZONE + PAIR FILTER: instrument must be a Volatility index (V75, V100, V250, V50, V25). Chart must be inside a killzone — London 07:00-10:00 UTC or New York 12:30-15:00 UTC. Spread must be normal (not widened/news) and the last 3 M15 candles must show expansion (displacement candles), not a dead flat range.",
        "done_when": "done when killzone is live, spread is normal and the M15 chart is expanded - otherwise NO TRADE, wait",
    },
    {
        "text": "DRAW ON LIQUIDITY + BIAS: mark the nearest UNSWEPT M15 swing high/low (external liquidity) and the H1 dealing range (premium/discount). Pick ONE side to hunt — the liquidity we are running for. No clear draw = no bias = no trade.",
        "done_when": "done when the exact price level being hunted and the direction (buy/sell) are written down and the price is in the correct premium/discount half",
    },
    {
        "text": "MULTI-CANDLE LIQUIDITY SWEEP: price must RUN into the marked swing level with a multi-candle move — at least 3 consecutive M15 candles pushing into it — and sweep it with a wick beyond the level. A 1-2 candle poke does NOT count. The sweep candle must CLOSE back inside the range (reclaim) before moving on.",
        "done_when": "done when the sweep is 3+ candles deep AND the reclaim candle has CLOSED back inside the range",
    },
    {
        "text": "DISPLACEMENT + M15 FVG: after the reclaim candle closes, price displaces back in the bias direction and leaves a clean M15 Fair Value Gap. Price must then RETEST that FVG and hold it.",
        "done_when": "done when price taps the M15 FVG and holds it (no close through the gap)",
    },
    {
        "text": "M2 CONFIRMATION: on the 2-minute chart a NEW change of character (market structure shift) forms in the bias direction with a fresh Order Block or unmitigated breaker block. Stop loss goes at the high/low of that M2 market structure shift.",
        "done_when": "done when the M2 MSS is confirmed, the OB/breaker is fresh and the exact stop-loss price is defined",
    },
    {
        "text": "EXECUTE EXACTLY ONE TRADE: entry at the M2 Order Block / breaker with the defined stop loss, take profit at 5RR, and the stop is moved to BREAKEVEN at 2RR. Risk per the ladder (Stage 1 = 25% of balance), one position only, no adding, no averaging, no revenge trade.",
        "done_when": "done when ONE order is live with SL + 5RR TP and the breakeven-at-2RR modification is in place",
    },
    {
        "text": "POST-TRADE DISCIPLINE: after the trade is closed, log the result and move the ladder up only after a 5RR win. Two consecutive losses = stop for the day. No setup that satisfies steps 1-5 = NO TRADE.",
        "done_when": "done when the trade result is logged and the ladder / day-stop rule is applied",
    },
]

payload = {
    "name": "Flipping",
    "description": DESC,
    "steps": STEPS,
}

# update in place if a strategy called Flipping already exists
existing = next((s for s in strategy.list_strategies()
                 if str(s.get("name", "")).strip().lower() == "flipping"), None)
if existing:
    payload["id"] = existing["id"]

ok, res = strategy.save_strategy(payload)
print("SAVE OK:", ok)
print("RESULT:", res if not ok else f"{res['id']} | {res['name']} | {len(res['steps'])} steps")
