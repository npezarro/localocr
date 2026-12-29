import logging
import logging.handlers
import os
import sys


def _setup_logging():
    from . import paths

    handler = logging.handlers.RotatingFileHandler(
        os.path.join(paths.data_dir(), "localocr.log"), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _setup_tls():
    """Python's OpenSSL doesn't use the macOS Keychain; it looks for a CA file at a path baked in
    at build time that doesn't exist on users' Macs, so HTTPS through urllib would fail. Use the
    CA bundle we ship (certifi) unless the user configured their own."""
    if sys.platform != "darwin" or os.environ.get("SSL_CERT_FILE"):
        return
    try:
        import certifi

        if os.path.exists(certifi.where()):
            os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass


def _is_window_exe():
    """LocalOCR.exe (no console): files dropped on its icon open in the app. The command line on
    Windows is localocr-cli.exe next to it."""
    return (sys.platform == "win32" and getattr(sys, "frozen", False)
            and "cli" not in os.path.basename(sys.executable).lower())


def main(argv=None):
    argv = [a for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("-psn_")]
    _setup_tls()
    _setup_logging()
    if argv[:1] == ["--selftest"]:
        from .selftest import run

        return run(argv[1:])
    if argv[:1] == ["--update-now"] and len(argv) == 2:
        from .update import run as update_now

        return update_now(argv[1])
    smoke = argv[1] if argv[:1] == ["--smoke-ui"] and len(argv) > 1 else None
    if argv and not smoke and not _is_window_exe():
        for stream in (sys.stdout, sys.stderr):  # a redirected Windows console defaults to a legacy code page
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        from .cli import main as cli_main

        try:
            return cli_main(argv)
        except KeyboardInterrupt:
            return 130
        except BrokenPipeError:  # piped into head
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return 0
    from .app import main as app_main

    try:
        return app_main([] if smoke else argv, smoke)
    except Exception:
        logging.getLogger("localocr").exception("fatal")
        raise


if __name__ == "__main__":
    sys.exit(main())
