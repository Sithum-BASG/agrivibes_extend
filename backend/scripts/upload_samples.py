"""Index the three sample PDFs through a running backend, then run one search to check they are found.

    python scripts/upload_samples.py --api http://127.0.0.1:8000 --dir samples
The PDFs are not part of the backend image. Run it where the samples folder is, pointing --api at the backend.
"""

import argparse
import sys
from pathlib import Path

import httpx

TIMEOUT_S = 200

CATEGORIES = {
    "paddy_cultivation_guide.pdf": "cultivation_guide",
    "fertiliser_subsidy_circular_2026.pdf": "policy",
    "minneriya_field_records_2026.pdf": "farm_record",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="Backend URL (default: %(default)s).")
    parser.add_argument("--dir", type=Path, default=Path("samples"), help="Folder with the sample PDFs.")
    args = parser.parse_args()

    missing = [name for name in CATEGORIES if not (args.dir / name).is_file()]
    if missing:
        print(f"Missing in {args.dir}: {', '.join(missing)}", file=sys.stderr)
        return 1

    try:
        with httpx.Client(base_url=args.api, timeout=TIMEOUT_S) as client:
            for name, category in CATEGORIES.items():
                response = client.post(
                    "/documents",
                    files={"file": (name, (args.dir / name).read_bytes(), "application/pdf")},
                    data={"category": category},
                )
                response.raise_for_status()
                indexed = response.json()
                print(f"{name}: {category}, {indexed['pages']} pages, {indexed['chunks']} chunks")
            response = client.post("/search", json={"query": "when do fertiliser subsidy claims close"})
            response.raise_for_status()
            print(f"search: {len(response.json()['hits'])} hits")
    except httpx.HTTPStatusError as error:
        print(f"{error.response.status_code} from {error.request.url}: {error.response.text}", file=sys.stderr)
        return 1
    except httpx.HTTPError as error:
        print(f"Could not reach {args.api}: {error!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
