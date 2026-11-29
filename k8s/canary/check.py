"""Count version responses through a local port-forward to Envoy Gateway."""
import json
import sys
from collections import Counter
from http.client import HTTPException
from urllib.request import urlopen

DEFAULT_URL = "http://127.0.0.1:18082/api/version"
TOTAL = 200


def main(url):
    counts = Counter()
    errors = Counter()
    for _ in range(TOTAL):
        try:
            with urlopen(url, timeout=5) as response:
                version = json.load(response)["version"]
            if version not in ("1.0.0", "2.0.0"):
                raise ValueError(f"Неизвестная версия {version!r}")
            counts[version] += 1
        except (OSError, HTTPException, ValueError, TypeError, KeyError) as error:
            errors[str(error)] += 1

    print(f"GET {url} — {TOTAL} запросов")
    for version in ("1.0.0", "2.0.0"):
        print(f"{version}: {counts[version]} ({counts[version] / TOTAL:.1%})")
    print(f"Ошибки: {sum(errors.values())}")
    for message, count in errors.items():
        print(f"{count} × {message}", file=sys.stderr)
    return 1 if errors or len(counts) != 2 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL))
