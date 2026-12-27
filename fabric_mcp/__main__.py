"""Entry point: ``python -m fabric_mcp`` / the ``fabric-mcp`` script."""

from fabric_mcp.server import main

__all__ = ["main"]

if __name__ == "__main__":
    main()