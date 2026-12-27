"""fabric-mcp: an MCP server for the Fabric framework."""

from fabric_mcp.context import FabricContext, detect_window_manager

__all__ = ["FabricContext", "detect_window_manager"]