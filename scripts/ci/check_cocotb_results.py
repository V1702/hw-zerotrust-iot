"""Give cocotb 1.x test results an exit status that Make can use."""

import sys
from xml.etree import ElementTree


def main(path: str) -> int:
    try:
        report = ElementTree.parse(path)
    except (OSError, ElementTree.ParseError) as exc:
        print(f"FAIL {path}: {exc}", file=sys.stderr)
        return 1

    cases = report.findall(".//testcase")
    failed = [
        case.get("name", "<unnamed>")
        for case in cases
        if case.find("failure") is not None or case.find("error") is not None
    ]
    if failed:
        print(f"FAIL {path}: {', '.join(failed)}", file=sys.stderr)
        return 1
    if not any(case.find("skipped") is None for case in cases):
        print(f"FAIL {path}: no tests ran", file=sys.stderr)
        return 1

    print(f"PASS {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
