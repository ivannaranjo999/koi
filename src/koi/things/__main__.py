"""`python3 -m koi.things --markdown` prints the table of docs/cli.md."""
import sys

from koi.things.markdown import docs_table


def main(argv: list[str]) -> int:
    if argv != ["--markdown"]:
        print("usage: python3 -m koi.things --markdown", file=sys.stderr)
        return 2
    sys.stdout.write(docs_table())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
