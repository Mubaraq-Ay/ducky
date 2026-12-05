"""Display the failure context captured by ducky's Bash integration."""

import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command")
    parser.add_argument("exit_status", type=int)
    args = parser.parse_args()
    stderr = sys.stdin.read()

    print(f"Command: {args.command}")
    print(f"Exit status: {args.exit_status}")
    print("stderr:")
    print(stderr or "(empty)", end="" if stderr.endswith("\n") else "\n")


if __name__ == "__main__":
    main()
