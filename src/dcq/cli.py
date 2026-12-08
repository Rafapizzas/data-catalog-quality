"""Command line: ``dcq run`` and ``dcq sample``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

from .checks import CheckResult, run_checks, score
from .config import ConfigError, load
from .introspect import open_source, profile
from .report import badge_svg, render_html, results_json
from .sample import generate


def _failed(results: list[CheckResult], fail_on: str) -> bool:
    if fail_on == "none":
        return False
    return any(
        r.status != "pass" and (fail_on == "warn" or r.check.severity == "error") for r in results
    )


def cmd_run(args: argparse.Namespace) -> int:
    try:
        cfg = load(args.config)
        con, skipped = open_source(cfg)
        profiles = profile(con, cfg)
    except (ConfigError, OSError, duckdb.Error) as exc:  # FileNotFoundError is an OSError
        print(f"error: {str(exc).splitlines()[0][:300]}", file=sys.stderr)
        return 2
    results = run_checks(con, cfg, profiles)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(render_html(cfg, profiles, results, skipped), encoding="utf-8")
    (out / "results.json").write_text(results_json(profiles, results), encoding="utf-8")
    (out / "badge.svg").write_text(badge_svg(score(results)), encoding="utf-8")

    for r in results:
        if r.status != "pass":
            print(f"[{r.status.upper():5}] ({r.check.severity}) {r.label}: {r.message}")
    value = score(results)
    print(f"score: {'n/a' if value is None else f'{value:g}%'} | checks failed: "
          f"{sum(r.status != 'pass' for r in results)}/{len(results)} | report: {out / 'report.html'}")  # fmt: skip
    return 1 if _failed(results, args.fail_on) else 0


def cmd_sample(args: argparse.Namespace) -> int:
    truth = generate(Path(args.out), seed=args.seed)
    print(f"synthetic data written to {args.out} (injected defects: {truth})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dcq", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="profile, run checks and write the report")
    run.add_argument("--config", required=True)
    run.add_argument("--out", default="report")
    run.add_argument("--fail-on", choices=["error", "warn", "none"], default="error")
    run.set_defaults(func=cmd_run)
    smp = sub.add_parser("sample", help="write the synthetic Lumen Books CSVs")
    smp.add_argument("--out", default="examples/lumen/data")
    smp.add_argument("--seed", type=int, default=1)
    smp.set_defaults(func=cmd_sample)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
