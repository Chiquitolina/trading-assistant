"""Rebuild the frozen COIN cohort from the V1.3 full study, without network access."""
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rebuild():
    historical = HERE.parent / "v13" / "full_results"
    summary = json.loads((historical / "summary.json").read_text())
    with (historical / "coverage.csv").open(newline="") as source:
        coverage = list(csv.DictReader(source))
    types = {}
    months = {}
    for row in coverage:
        symbol = row["symbol"]
        if types.setdefault(symbol, row["type"]) != row["type"]:
            raise ValueError(f"Inconsistent historical type for {symbol}")
        if row["status"] == "verified":
            months.setdefault(symbol, set()).add(row["month"])
    eligible = summary["eligible_symbols"]
    coins = sorted(symbol for symbol in eligible if types[symbol] == "COIN")
    if len(coins) != 528 or len(set(coins)) != 528 or coins != sorted(summary["coin_symbols"]):
        raise ValueError("V1.3 eligible symbols and COIN inventory disagree")
    order = sorted(set(coins) - {"BTCUSDT"}, key=lambda s: hashlib.sha256(("MBP14:" + s).encode()).digest())
    panel = ["BTCUSDT"] + order[:39]
    declared = json.loads((HERE / "universe.json").read_text())
    if coins != sorted(declared["full"]) or panel != declared["panel"] or panel[:20] != declared["fallback"]:
        raise ValueError("Published V1.4 cohort differs from reconstruction")
    target = HERE / "audit_full" / "census.csv"
    target.parent.mkdir(exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["symbol", "type_v13", "verified_months_v13", "panel", "outside_panel"])
        for symbol in coins:
            writer.writerow([symbol, types[symbol], len(months[symbol]), int(symbol in panel), int(symbol not in panel)])


if __name__ == "__main__":
    rebuild()
