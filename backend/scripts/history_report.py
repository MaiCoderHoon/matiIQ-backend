"""Coverage, charts and baseline errors for data/odisha_*_prices.csv.

Run from backend/ after fetch_history:  python -m scripts.history_report
"""

import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from app.services.market import sell_verdict
from scripts.fetch_history import COMMODITIES, DATA

MANDIS = ["Attabira", "Bargarh", "Padampur", "Sambalpur", "Jharsuguda"]
AHEAD = 7  # days
TEST_SHARE = 0.2  # the newest 20% of the calendar, never shuffled
MSP = {2183, 2300, 2369, 2441}  # common paddy, 2023-24 to 2026-27


def daily(df: pd.DataFrame, mandi: str) -> pd.Series:
    return df[df.mandi == mandi].set_index("date").price_per_quintal.sort_index()


def coverage(crop: str, df: pd.DataFrame) -> pd.DataFrame:
    out = []
    for mandi in sorted(set(df.mandi) | set(MANDIS), key=lambda m: (m not in MANDIS, m)):
        s = daily(df, mandi)
        row = {"crop": crop, "mandi": mandi, "in_app": mandi in MANDIS, "rows": len(s)}
        if len(s):
            span = (s.index[-1] - s.index[0]).days + 1
            gaps = s.index.to_series().diff().dt.days
            row |= {
                "first": s.index[0].date(), "last": s.index[-1].date(),
                "missing_days": span - len(s),
                "longest_gap": 0 if len(s) < 2 else int(gaps.max()) - 1,
                "min": s.min(), "median": s.median(), "max": s.max(),
                "different_prices": s.nunique(),
            }
            if crop == "paddy":
                row["pct_at_msp"] = round(100 * s.isin(MSP).mean(), 1)
        out.append(row)
    table = pd.DataFrame(out)
    whole = [c for c in ("missing_days", "longest_gap", "different_prices") if c in table]
    return table.astype({c: "Int64" for c in whole})


def plot(crop: str, df: pd.DataFrame) -> None:
    fig, axes = plt.subplots(len(MANDIS), 1, figsize=(11, 11), sharex=True, sharey=True)
    fig.patch.set_facecolor("#fcfcfb")
    for ax, mandi in zip(axes, MANDIS):
        s = daily(df, mandi)
        ax.set_facecolor("#fcfcfb")
        if len(s):
            # Break the line over gaps of more than 14 days: no invented prices.
            line = s.copy()
            for before, after in zip(s.index[:-1], s.index[1:]):
                if (after - before).days > 14:
                    line[before + pd.Timedelta(days=1)] = float("nan")
            line = line.sort_index()
            ax.plot(line.index, line.values, color="#2a78d6", lw=1.6, marker="o", ms=1.8)
        else:
            ax.text(0.5, 0.5, "No prices reported", transform=ax.transAxes,
                    ha="center", va="center", color="#52514e")
        ax.set_title(f"{mandi} ({len(s)} days)", loc="left", fontsize=10, color="#0b0b0b")
        ax.grid(axis="y", color="#e1e0d9", lw=0.8)
        ax.tick_params(colors="#52514e", labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c3c2b7")
    axes[2].set_ylabel("Rs per quintal (daily modal price)", color="#52514e")
    fig.suptitle(f"{crop.title()} mandi prices, Agmarknet via data.gov.in",
                 x=0.01, ha="left", fontsize=13, color="#0b0b0b")
    fig.tight_layout(rect=(0, 0, 1, 0.98))
    fig.savefig(DATA / f"{crop}_prices.png", dpi=140)
    plt.close(fig)


def backtest(crop: str, df: pd.DataFrame, cutoff: pd.Timestamp) -> tuple[list[dict], list[dict]]:
    """Errors on days after the cutoff, using only prices 7 or more days older."""
    errors, holds = [], []
    week = pd.Timedelta(days=AHEAD)
    for mandi in MANDIS:
        s = daily(df, mandi)
        for day, actual in s[s.index > cutoff].items():
            known = s[(s.index <= day - week) & (s.index > day - 2 * week)]
            if len(known):
                errors.append({"crop": crop, "mandi": mandi, "actual": actual,
                               "last": known.iloc[-1] - actual, "ma7": known.mean() - actual})
        for day, price in s[s.index > cutoff].items():
            later = s[(s.index >= day + week) & (s.index <= day + week + pd.Timedelta(days=3))]
            verdict = sell_verdict([round(p) for p in s[s.index <= day]])
            if len(later) and verdict:
                holds.append({"crop": crop, "hold": verdict.action == "hold",
                              "gain": later.iloc[0] - price})
    return errors, holds


def scores(errors: pd.DataFrame) -> pd.DataFrame:
    def one(g: pd.DataFrame) -> pd.Series:
        out = {"n": len(g)}
        for name in ("last", "ma7"):
            out[f"{name}_MAE"] = round(g[name].abs().mean(), 1)
            out[f"{name}_RMSE"] = round(math.sqrt((g[name] ** 2).mean()), 1)
            out[f"{name}_MAE_%"] = round(100 * g[name].abs().mean() / g.actual.mean(), 1)
        return pd.Series(out)

    parts = [(c, m, one(g)) for (c, m), g in errors.groupby(["crop", "mandi"])]
    parts += [(c, "ALL", one(g)) for c, g in errors.groupby("crop")]
    return pd.DataFrame([{"crop": c, "mandi": m, **s} for c, m, s in parts]).astype({"n": int})


def main() -> None:
    pd.set_option("display.width", 220, "display.max_columns", 30)
    cover, errors, holds = [], [], []
    for crop in COMMODITIES:
        if not (DATA / f"odisha_{crop}_prices.csv").exists():
            print(f"{crop}: no CSV yet, skipped")
            continue
        df = pd.read_csv(DATA / f"odisha_{crop}_prices.csv", parse_dates=["date"])
        cover.append(coverage(crop, df))
        plot(crop, df)
        used = df[df.mandi.isin(MANDIS)]
        if used.empty:
            continue
        first, last = used.date.min(), used.date.max()
        cutoff = (last - (last - first) * TEST_SHARE).normalize()
        print(f"{crop}: tested on days after {cutoff.date()}, up to {last.date()}")
        e, h = backtest(crop, df, cutoff)
        errors += e
        holds += h

    table = pd.concat(cover, ignore_index=True)
    table.to_csv(DATA / "coverage.csv", index=False)
    print("\nCOVERAGE (mandis in the app)")
    print(table[table.in_app].drop(columns="in_app").to_string(index=False))

    if errors:
        result = scores(pd.DataFrame(errors))
        result.to_csv(DATA / "baselines.csv", index=False)
        print(f"\nBASELINES, {AHEAD} days ahead, Rs per quintal")
        print(result.to_string(index=False))
    if holds:
        print(f"\nTHE APP'S CURRENT RULE, same test days (price {AHEAD} days later minus price that day)")
        for crop, g in pd.DataFrame(holds).groupby("crop"):
            said = g[g.hold]
            text = f"  {crop}: said HOLD on {len(said)} of {len(g)} mandi-days"
            if len(said):
                text += (f"; price then rose {100 * (said.gain > 0).mean():.0f}% of the time, "
                         f"average change Rs {said.gain.mean():+.0f}")
            print(text + f". All days: average change Rs {g.gain.mean():+.0f}")
    print(f"\nCharts and tables are in {DATA}")


if __name__ == "__main__":
    main()
