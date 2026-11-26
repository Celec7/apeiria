"""Start Apeiria through nb-cli's conventional application entry file."""

from pathlib import Path

from apeiria.cli.main import main

if __name__ == "__main__":
    main(["--cwd", str(Path(__file__).resolve().parent), "run"])
