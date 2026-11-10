"""Hermes plugin entry point for repo-scout.

Hermes imports this file as the root package of the plugin directory, so the
code under ``src/repo_scout`` is reached with a relative import and no
``sys.path`` changes. If the ``repo-scout`` package is pip-installed instead,
the absolute import is used.
"""

from __future__ import annotations

try:
    from .src.repo_scout import plugin_tools
except ImportError:  # not loaded as a package: fall back to an installed copy
    from repo_scout import plugin_tools


def register(ctx) -> None:
    """Register the repo-scout tools and the ``/scout`` command."""
    for name, schema, handler, emoji in plugin_tools.TOOLS:
        ctx.register_tool(
            name=name,
            toolset=plugin_tools.TOOLSET,
            schema=schema,
            handler=handler,
            description=schema["description"],
            emoji=emoji,
        )
    ctx.register_command(
        "scout",
        handler=plugin_tools.scout_command,
        description="Static, no-exec due diligence on a repository",
        args_hint="<repo> [quick|standard|deep] | doctor | help",
    )
