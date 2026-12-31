"""Generate a plan, import Main observations, or compare scored acceptance batches."""

import argparse
import json
import subprocess
from pathlib import Path

from .baseline import plan, score
from .main_runs import collect


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan")
    capture = commands.add_parser(
        "collect-main", help="Execute Node checks on trusted local copies"
    )
    capture.add_argument("root", type=Path)
    capture.add_argument("--environment", required=True)
    compare = commands.add_parser("score")
    compare.add_argument("batch", type=Path)
    compare.add_argument("--previous", type=Path)
    compare.add_argument("--case", action="append", dest="cases")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            output = plan()
        elif args.command == "collect-main":
            output = collect(args.root, args.environment)
        else:
            output = score(args.batch, args.previous, args.cases)
    except (
        KeyError,
        RuntimeError,
        ValueError,
        OSError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        parser.error(str(exc))
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return int(
        args.command == "score"
        and (not output["fixed_met"] or bool(output["findings"]))
    )


if __name__ == "__main__":
    raise SystemExit(main())
