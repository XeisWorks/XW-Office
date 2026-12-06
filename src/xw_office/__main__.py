"""XeisWorks Office application entry point."""
import logging
import sys


def main() -> None:
    from xw_office.app import create_application
    app = create_application()
    code = app.exec()
    logging.getLogger(__name__).info("Office event loop exited (code=%s)", code)
    sys.exit(code)


if __name__ == "__main__":
    main()
