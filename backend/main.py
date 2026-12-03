"""Command-line entry point:  python main.py "compare electric cars in India" """

import argparse
import sys

from dotenv import load_dotenv

load_dotenv()

from agent import build_default_graph, describe_update, stream_research  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Research a question and write a cited report.")
    parser.add_argument("question", help="what you want researched")
    parser.add_argument("--out", help="also save the report to this Markdown file")
    args = parser.parse_args()

    graph = build_default_graph()
    report = ""

    for node, update in stream_research(graph, args.question):
        print(f"[{node}] {describe_update(node, update)}", file=sys.stderr)
        if node == "writer":
            report = update["report"]

    print("\n" + report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"\nSaved to {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
