import argparse

from doclens.application.sessions import issue_code
from doclens.settings import Settings
from doclens.storage.db import Database


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["login"])
    args = parser.parse_args()
    db = Database(Settings.from_env())
    if args.command == "login":
        print("Код входа на 10 минут", issue_code(db))


if __name__ == "__main__":
    main()
