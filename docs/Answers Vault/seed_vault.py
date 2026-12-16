#!/usr/bin/env python3
"""Preview or apply direct user-authorized HunterXJob /api/answers seed records.

Preview is the default. This does not create or submit applications.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8011")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually overwrite/upsert vault answers",
    )
    args = parser.parse_args()
    entries = json.loads(args.file.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise SystemExit("Expected a list of AnswerIn objects")

    if not args.apply:
        print(f"PREVIEW: {len(entries)} individual /api/answers calls, no changes made.")
        for entry in entries:
            print(f" - {entry['scope']}: {entry['key']} = {entry['value']}")
        print(
            "Use --apply only after reconciling any existing records; "
            "applying overwrites the same key/scope."
        )
        return

    key = os.environ.get("HUNTERXJOB_API_KEY", "")
    if not key:
        raise SystemExit("Set HUNTERXJOB_API_KEY in environment first")

    base = args.base_url.rstrip("/")
    trusted_local_prefixes = ("http://127.0.0.1:", "http://localhost:")
    if not (base.startswith(trusted_local_prefixes) or base.startswith("https://")):
        raise SystemExit(
            "Refusing HTTP connection to a non-local host. Use HTTPS for remote servers."
        )

    errors: list[tuple[str, str]] = []
    for entry in entries:
        data = json.dumps(entry).encode("utf-8")
        request = urllib.request.Request(  # noqa: S310  # nosec B310 - scheme checked above
            base + "/api/answers",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json", "X-API-Key": key},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310  # nosec B310 - scheme checked above
                if response.status not in (200, 201):
                    raise RuntimeError(f"HTTP {response.status}")
            print("SAVED:", entry["key"])
        except (urllib.error.URLError, RuntimeError) as exc:
            errors.append((entry["key"], str(exc)))
            print("FAILED:", entry["key"], exc, file=sys.stderr)

    print(
        f"Finished: {len(entries) - len(errors)} saved / {len(errors)} failed. "
        "No job applications submitted."
    )
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
