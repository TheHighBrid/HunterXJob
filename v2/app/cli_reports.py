"""CLI command for generating period reports."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import Settings
from app.db import SessionLocal
from app.reporting_engine import ReportGenerator

DEFAULT_REPORT_DIR = Path(__file__).resolve().parent.parent / "reports"


def register(subparsers: argparse._SubParsersAction) -> None:
    """Register the report subcommand."""
    parser = subparsers.add_parser("report", help="Generate daily/weekly/monthly reports")
    parser.add_argument(
        "--period",
        choices=["daily", "weekly", "monthly"],
        default="daily",
        help="Report period (default: daily)",
    )
    parser.add_argument(
        "--format",
        choices=["json", "md", "html", "all"],
        default="all",
        help="Output format (default: all)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help=f"Output directory (default: {DEFAULT_REPORT_DIR})",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Print report to stdout instead of saving to file",
    )
    parser.set_defaults(handler=run_report)


def run_report(args: argparse.Namespace, settings: Settings | None = None) -> int:
    """Execute the report command."""
    if settings is None:
        settings = Settings(_env_file=None)

    db: Session = SessionLocal()
    try:
        generator = ReportGenerator(db, settings)
        report = generator.generate(period=args.period)

        if args.stdout:
            # Print to stdout
            if args.format == "json":
                print(generator.to_json(report))
            elif args.format == "md":
                print(generator.to_markdown(report))
            elif args.format == "html":
                print(generator.to_html(report))
            else:
                # all - default to markdown for stdout
                print(generator.to_markdown(report))
            return 0

        # Save to files
        formats = ["json", "md", "html"] if args.format == "all" else [args.format]
        saved = generator.save_report(report, args.out, formats=formats)

        print(f"Generated {args.period} report ({args.format}):")
        for fmt, path in saved.items():
            print(f"  {fmt}: {path}")

        return 0
    except (RuntimeError, ValueError, OSError) as e:
        print(f"Error generating report: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    # For direct testing
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    register(subparsers)
    args = parser.parse_args()
    if hasattr(args, "func"):
        sys.exit(args.func(args))
    else:
        parser.print_help()
        sys.exit(1)
