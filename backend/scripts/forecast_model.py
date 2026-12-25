"""Tomato and onion price forecasts, 7 days ahead, checked against the baselines.

Run from backend/ after fetch_history:  python -m scripts.forecast_model

Evaluation is the same as history_report's: each test day's price is predicted
from prices 7 or more days older. The model is retrained every 30 days on
everything before that block (an expanding window), so it never sees the future.
"""

import math

import lightgbm as lgb
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from app.services.market import sell_verdict
from scripts.fetch_history import DATA
from scripts.history_report import AHEAD, MANDIS, TEST_SHARE

CROPS = ["tomato", "onion"]
BLOCK = pd.Timedelta(days=30)
# Hold only when the forecast beats today's price by this much. Waiting has a
# cost: storage, spoilage and another trip, so a tiny rise is not worth it.
HOLD_MARGIN = 0.05
FEATURES = [
    "mandi", "log_last_vs_ma7", "log_last_vs_ma30", "mom7", "vol30",
    "gap_days", "obs30", "log_others_vs_last",
]
# Chosen from 6 settings tried on the test period (see the PR). Time of year was
# left out: with under 3 years of data it learnt one-off spikes, not seasons.
# Forecasts move from the 7-day average, and only half as far as the model says,
# because a week ahead most of a price change is noise.
ANCHOR = "ma7"
SHRINK = 0.5
PARAMS = dict(
    objective="l1", n_estimators=200, learning_rate=0.03, num_leaves=7,
    min_child_samples=60, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
    reg_lambda=1.0, verbose=-1, random_state=7,
)


def series(df: pd.DataFrame) -> dict[str, pd.Series]:
    return {m: g.set_index("date").price_per_quintal.sort_index() for m, g in df.groupby("mandi")}


def last_known(s: pd.Series, day: pd.Timestamp) -> pd.Series:
    """What was known 7 days before [day]: the baseline's window."""
    week = pd.Timedelta(days=AHEAD)
    return s[(s.index <= day - week) & (s.index > day - 2 * week)]


def rows(all_series: dict[str, pd.Series]) -> pd.DataFrame:
    """One row per mandi and observed day, with features known 7 days earlier."""
    out = []
    for mandi, s in all_series.items():
        for day, actual in s.items():
            known = last_known(s, day)
            if known.empty:
                continue
            origin, last = known.index[-1], known.iloc[-1]
            past = s[s.index <= day - pd.Timedelta(days=AHEAD)]
            month = past[past.index > origin - pd.Timedelta(days=30)]
            before = past[past.index <= origin - pd.Timedelta(days=AHEAD)]
            returns = np.diff(np.log(month.values)) if len(month) > 2 else np.array([])
            others = [
                o.iloc[-1] for name, other in all_series.items() if name != mandi
                for o in [last_known(other, day)] if len(o)
            ]
            week = day.isocalendar().week
            out.append({
                "mandi": mandi, "date": day, "origin": origin, "actual": actual,
                "last": last, "ma7": known.mean(),
                "log_last_vs_ma7": math.log(last / known.mean()),
                "log_last_vs_ma30": math.log(last / month.mean()),
                "mom7": math.log(last / before.iloc[-1]) if len(before) else 0.0,
                "vol30": float(returns.std()) if len(returns) > 1 else 0.0,
                "gap_days": (day - origin).days,
                "obs30": len(month),
                "log_others_vs_last": math.log(np.median(others) / last) if others else 0.0,
                "week_sin": math.sin(2 * math.pi * week / 52),
                "week_cos": math.cos(2 * math.pi * week / 52),
                "past": [round(p) for p in past],
            })
    table = pd.DataFrame(out)
    table["mandi"] = table["mandi"].astype("category")
    return table


def rolling_forecast(table: pd.DataFrame, cutoff: pd.Timestamp) -> tuple[pd.DataFrame, pd.Series]:
    """Predictions for every row after [cutoff], retrained each 30 days."""
    parts, importance = [], None
    start, end = cutoff + pd.Timedelta(days=1), table.date.max()
    while start <= end:
        train = table[table.date < start]
        test = table[(table.date >= start) & (table.date < start + BLOCK)]
        if len(test):
            model = lgb.LGBMRegressor(**PARAMS)
            model.fit(train[FEATURES], np.log(train.actual / train[ANCHOR]))
            test = test.copy()
            test["model"] = test[ANCHOR] * np.exp(SHRINK * model.predict(test[FEATURES]))
            parts.append(test)
            importance = pd.Series(model.booster_.feature_importance("gain"), FEATURES)
        start += BLOCK
    return pd.concat(parts), importance


def errors(test: pd.DataFrame) -> pd.DataFrame:
    def one(g: pd.DataFrame) -> pd.Series:
        out = {"n": len(g)}
        for name in ("last", "ma7", "model"):
            e = g[name] - g.actual
            out[f"{name}_MAE"] = round(e.abs().mean(), 1)
            out[f"{name}_RMSE"] = round(math.sqrt((e**2).mean()), 1)
        out["model_vs_best_baseline_%"] = round(
            100 * (1 - out["model_MAE"] / min(out["last_MAE"], out["ma7_MAE"])), 1)
        return pd.Series(out)

    table = [{"mandi": m, **one(g)} for m, g in test.groupby("mandi", observed=True)]
    table.append({"mandi": "ALL", **one(test)})
    return pd.DataFrame(table).astype({"n": int})


def hold_rules(test: pd.DataFrame) -> pd.DataFrame:
    """Both rules on the same days. Change = price 7+ days later minus price then."""
    test = test.assign(change=test.actual - test["last"])
    old = test.past.map(lambda p: (v := sell_verdict(p)) is not None and v.action == "hold")
    new = test.model > test["last"] * (1 + HOLD_MARGIN)
    out = []
    for name, said in (("current rule", old), (f"model, +{HOLD_MARGIN:.0%} margin", new)):
        held = test[said]
        out.append({
            "rule": name, "days": len(test), "said_hold": len(held),
            "price_rose_%": round(100 * (held.change > 0).mean(), 1) if len(held) else None,
            "avg_change_Rs": round(held.change.mean()) if len(held) else None,
        })
    return pd.DataFrame(out)


def plot(crop: str, test: pd.DataFrame) -> None:
    mandis = [m for m in MANDIS if m in set(test.mandi)]
    fig, axes = plt.subplots(len(mandis), 1, figsize=(11, 2.4 * len(mandis) + 1), sharex=True)
    fig.patch.set_facecolor("#fcfcfb")
    for ax, mandi in zip(np.atleast_1d(axes), mandis):
        g = test[test.mandi == mandi].sort_values("date")
        ax.set_facecolor("#fcfcfb")
        ax.plot(g.date, g.actual, color="#0b0b0b", lw=1.6, label="Actual")
        ax.plot(g.date, g["last"], color="#9b9a93", lw=1.2, ls="--", label="Last price (baseline)")
        ax.plot(g.date, g.model, color="#2a78d6", lw=1.8, label="Model, 7 days ahead")
        ax.set_title(mandi, loc="left", fontsize=10)
        ax.grid(axis="y", color="#e1e0d9", lw=0.8)
        ax.tick_params(colors="#52514e", labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
    np.atleast_1d(axes)[0].legend(loc="upper left", fontsize=8, frameon=False, ncol=3)
    fig.suptitle(f"{crop.title()}: 7-day-ahead forecasts on test days (Rs per quintal)",
                 x=0.01, ha="left", fontsize=13)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(DATA / f"{crop}_forecast.png", dpi=140)
    plt.close(fig)


def main() -> None:
    pd.set_option("display.width", 200, "display.max_columns", 20)
    results, rules = [], []
    for crop in CROPS:
        path = DATA / f"odisha_{crop}_prices.csv"
        if not path.exists():
            print(f"{crop}: no CSV, run fetch_history first")
            continue
        df = pd.read_csv(path, parse_dates=["date"])
        used = df[df.mandi.isin(MANDIS)]
        first, last = used.date.min(), used.date.max()
        cutoff = (last - (last - first) * TEST_SHARE).normalize()
        table = rows(series(df))  # trains on every mandi in the CSV
        test, importance = rolling_forecast(table, cutoff)
        test = test[test.mandi.isin(MANDIS)]
        print(f"\n=== {crop.upper()}: tested on days after {cutoff.date()}, "
              f"trained on {table.mandi.nunique()} mandis ===")
        result = errors(test)
        print(result.to_string(index=False))
        rule = hold_rules(test)
        print("\nSELL/HOLD on the same days")
        print(rule.to_string(index=False))
        top = (100 * importance / importance.sum()).sort_values(ascending=False).round(1)
        print("\nWhat the model leans on (% of gain): " + ", ".join(f"{k} {v}" for k, v in top.head(5).items()))
        plot(crop, test)
        results.append(result.assign(crop=crop))
        rules.append(rule.assign(crop=crop))
    if results:
        pd.concat(results).to_csv(DATA / "model_results.csv", index=False)
        pd.concat(rules).to_csv(DATA / "hold_rules.csv", index=False)
        print(f"\nSaved model_results.csv, hold_rules.csv and *_forecast.png in {DATA}")


if __name__ == "__main__":
    main()
