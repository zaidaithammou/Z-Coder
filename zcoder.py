"""PyInstaller entry point for the Z Coder desktop app."""

from agent.webui import main

if __name__ == "__main__":
    raise SystemExit(main())
