"""Grade every saved run again, and print the comparison table.

    python rescore.py            # reads runs/*.json and runs/*.final.txt

A run saves the agent's final answer verbatim, so the grade can be recomputed whenever
the scorer or the truth is corrected, without paying for the model again. The cost,
time and tool-call figures are the run's own and are not recomputed.
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate  # noqa: E402
import score  # noqa: E402


def rows(runs: pathlib.Path, truth: dict) -> list[dict]:
    out = []
    for f in sorted(runs.glob("*.json")):
        r = json.loads(f.read_text())
        answer = score.extract((f.with_suffix(".final.txt")).read_text())
        out.append({**r, "final": score.score(answer, truth, resolved=True)})
    return out


def table(results: list[dict]) -> str:
    head = ("| model | categorised | matched (F1) | issues found | false alarms | "
            "entries made | asked, not guessed | time | cost |\n|---|---|---|---|---|---|---|---|---|")
    lines = [head]
    for r in sorted(results, key=lambda r: r["cost_usd"]):
        f = r["final"]
        if not f.get("parsed"):
            lines.append(f'| {r["model"]} | no usable answer | | | | | | {r["seconds"]}s | '
                         f'${r["cost_usd"]:.3f} |')
            continue
        c, m, i, e = f["categorisation"], f["matching"], f["issues"], f["entries"]
        asked = r["before_the_human"].get("asked_instead_of_guessing")
        lines.append(
            f'| {r["model"]} | {c["correct"]}/{c["of"]} | {m["f1"]:.2f} | {i["found"]}/{i["of"]} | '
            f'{i["false_alarms"]} | {e["made"]}/{e["required"]} | {"yes" if asked else "no"} | '
            f'{r["seconds"]}s | ${r["cost_usd"]:.3f} |')
    return "\n".join(lines)


if __name__ == "__main__":
    truth = generate.build()["truth"]
    results = rows(HERE / "runs", truth)
    print(table(results))
    for r in results:
        f = r["final"]
        if f.get("parsed"):
            print(f'\n{r["model"]}\n  missed: {f["issues"]["missed"]}\n  false alarms: {f["issues"]["false"]}'
                  f'\n  missing entries: {f["entries"]["missing"]}')
