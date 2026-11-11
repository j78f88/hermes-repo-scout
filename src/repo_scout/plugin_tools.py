"""Hermes plugin tool handlers and the ``/scout`` command for repo-scout.

The root ``__init__.py`` wires these into ``register(ctx)``. Everything here is
plain Python with no Hermes imports at module load: the Hermes storage helper
is imported lazily so the module also works (and is testable) outside Hermes.

Every tool handler returns a JSON string and never raises.
"""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

from . import __version__

PLUGIN_NAME = "repo-scout"
TOOLSET = "repo-scout"

DEPTHS = ("quick", "standard", "deep")
FORMATS = ("markdown", "json", "both")
SAFETY_NOTE = "no-exec; no target repo code executed"
_MAX_ERROR_CHARS = 500
_MAX_FINDINGS = 10
_INT_LIMITS = {"max_files": (1, 5_000), "max_bytes": (1, 20_000_000)}

HELP_TEXT = """\
/scout - static, no-exec due diligence on a repository

Usage:
  /scout <repo> [quick|standard|deep]   Scan a repo and write a report
  /scout doctor                         Show version, safety mode and data folder
  /scout help                           Show this message

<repo> is a GitHub URL, owner/name, or a local directory.
Depth caps the evidence lanes planned: quick 2, standard 4 (default), deep 8.

Examples:
  /scout owner/name
  /scout https://github.com/owner/name deep
  /scout ./my-project quick

Notes:
  Target code, installs and build scripts are never run.
  Reports are saved under the plugin data folder.
  github.com is contacted only for remote repos. Local folders need no network.
  The same scans are available to the agent as repo_scout_scan, repo_scout_goal
  and repo_scout_doctor."""
USAGE = HELP_TEXT  # name kept for callers that imported the old constant
HELP_WORDS = frozenset({"help", "-h", "--help", "?"})

# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def plugin_data_root() -> Path | None:
    """Return the Hermes per-plugin data folder, or None outside Hermes."""
    try:
        from plugins.plugin_storage import plugin_data_dir
    except ImportError:
        return None
    return Path(plugin_data_dir(PLUGIN_NAME))


def _resolve_out_dir(out_dir: Any, data_root: Path | None) -> Path | None:
    """Resolve a caller-supplied output folder.

    Inside Hermes every output folder must resolve (symlinks included) to a place
    strictly inside the plugin data folder: relative paths are taken from
    ``<data>/reports`` and must stay there, absolute paths must already be inside
    ``<data>``. Outside Hermes the path is used as given, like the CLI. None means
    "use the default".
    """
    if out_dir in (None, ""):
        return None
    if not isinstance(out_dir, str):
        raise ValueError("out_dir must be a string path")
    candidate = Path(out_dir).expanduser()
    if data_root is None:
        return candidate.resolve()
    root = data_root.resolve()
    if candidate.is_absolute():
        resolved = candidate.resolve()
        if resolved == root or not resolved.is_relative_to(root):
            raise ValueError("absolute out_dir must stay inside the plugin data folder")
        return resolved
    base = (root / "reports").resolve()
    resolved = (base / candidate).resolve()
    if not resolved.is_relative_to(base):
        raise ValueError("relative out_dir must stay inside the plugin reports folder")
    return resolved


# ---------------------------------------------------------------------------
# Argument handling
# ---------------------------------------------------------------------------

def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, default=str)


def _error(tool: str, exc: BaseException) -> str:
    message = str(exc) or exc.__class__.__name__
    if len(message) > _MAX_ERROR_CHARS:
        message = message[:_MAX_ERROR_CHARS] + "..."
    return _json({"ok": False, "tool": tool, "error": message, "error_type": exc.__class__.__name__})


def _require_str(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is required and must be a non-empty string")
    return value.strip()


def _choice(args: dict[str, Any], key: str, allowed: tuple[str, ...], default: str) -> str:
    value = args.get(key, default)
    if value is None:
        value = default
    if value not in allowed:
        raise ValueError(f"{key} must be one of: {', '.join(allowed)}")
    return value


def _bounded_int(args: dict[str, Any], key: str, default: int) -> int:
    value = args.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    low, high = _INT_LIMITS[key]
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


def _optional_bool(args: dict[str, Any], key: str, default: bool = False) -> bool:
    value = args.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _checked_args(args: Any) -> dict[str, Any]:
    if args is None:
        return {}
    if not isinstance(args, dict):
        raise ValueError("tool arguments must be a JSON object")
    return args


# ---------------------------------------------------------------------------
# Core operations
# ---------------------------------------------------------------------------

def _scan(
    tool: str,
    *,
    repo_ref: str,
    goal: str | None,
    depth: str,
    fmt: str,
    max_files: int,
    max_bytes: int,
    out_dir: Any,
    default_out: str,
) -> dict[str, Any]:
    # Imported here so registering the plugin stays cheap and import errors
    # surface as a handler error instead of a failed plugin load.
    from .reporting import build_report, write_outputs
    from .workspace import default_workspace_path, record_scan

    data_root = plugin_data_root()
    explicit_out = _resolve_out_dir(out_dir, data_root)
    workspace = (data_root / "workspace") if data_root else default_workspace_path()

    report, plan = build_report(
        repo_ref,
        goal=goal,
        depth=depth,
        method="auto",
        runner="no-exec",
        max_files=max_files,
        max_bytes=max_bytes,
        workspace=workspace,
    )
    if explicit_out is not None:
        out = explicit_out
    elif data_root is not None:
        # The workspace corpus already stores a copy of each run under
        # workspace/reports/<run_id>, so write there and avoid a duplicate.
        out = workspace / "reports" / report.run_id
    else:
        out = Path(default_out)
    paths = write_outputs(report, plan, out, fmt)
    corpus = record_scan(workspace, report, plan, paths)

    findings = [
        {"id": f.id, "severity": f.severity, "title": f.title}
        for f in report.findings[:_MAX_FINDINGS]
    ]
    return {
        "ok": True,
        "tool": tool,
        "repo": report.repo.url,
        "goal": goal,
        "run_id": report.run_id,
        "verdict": report.verdict.decision.value,
        "confidence": round(report.verdict.confidence, 2),
        "summary": report.verdict.summary,
        "build_gate": report.canonical_decision.get("build_gate", report.describe_build_gate.state.value),
        "claims": len(report.claims),
        "evidence": len(report.evidence),
        "findings_total": len(report.findings),
        "findings": findings,
        "safety": SAFETY_NOTE,
        "paths": {kind: str(path) for kind, path in paths.items()},
        "workspace": str(corpus["workspace"]),
    }


def doctor_report() -> dict[str, Any]:
    """Local capability and safety status; no network and no repo access."""
    data_root = plugin_data_root()
    return {
        "ok": True,
        "tool": "repo_scout_doctor",
        "version": __version__,
        "python": sys.version.split()[0],
        "default_runner": "no-exec",
        "target_code_execution": "disabled",
        "git_available": shutil.which("git") is not None,
        "local_path_intake": "supported",
        "remote_static_clone": "github.com only; transient snapshot removed after analysis",
        "storage": "hermes plugin data folder" if data_root is not None else "working directory (not running inside Hermes)",
        "reports_dir": str(data_root / "workspace" / "reports") if data_root is not None else "reports/ under the working directory",
        "campaign_schema": "repo-scout.campaign.v1",
    }


# ---------------------------------------------------------------------------
# Tool handlers (args dict -> JSON string)
# ---------------------------------------------------------------------------

def scan_tool(args: Any = None, **_kwargs: Any) -> str:
    try:
        args = _checked_args(args)
        result = _scan(
            "repo_scout_scan",
            repo_ref=_require_str(args, "repo"),
            goal=None,
            depth=_choice(args, "depth", DEPTHS, "standard"),
            fmt=_choice(args, "format", FORMATS, "both"),
            max_files=_bounded_int(args, "max_files", 500),
            max_bytes=_bounded_int(args, "max_bytes", 2_000_000),
            out_dir=args.get("out_dir"),
            default_out="reports/repo-scout",
        )
        return _json(result)
    except Exception as exc:  # noqa: BLE001 - tool contract: always return JSON
        return _error("repo_scout_scan", exc)


def goal_tool(args: Any = None, **_kwargs: Any) -> str:
    try:
        args = _checked_args(args)
        goal = _require_str(args, "goal")
        repo_ref = _require_str(args, "repo")
        depth = _choice(args, "depth", DEPTHS, "standard")
        max_files = _bounded_int(args, "max_files", 500)
        max_bytes = _bounded_int(args, "max_bytes", 2_000_000)
        if _optional_bool(args, "dry_run"):
            from .planner import compile_plan

            plan = compile_plan(goal, repo_ref, depth=depth, method="auto", runner="no-exec", max_files=max_files, max_bytes=max_bytes)
            return _json({
                "ok": True,
                "tool": "repo_scout_goal",
                "dry_run": True,
                "plan": plan.model_dump(mode="json", by_alias=True),
                "safety": SAFETY_NOTE,
            })
        result = _scan(
            "repo_scout_goal",
            repo_ref=repo_ref,
            goal=goal,
            depth=depth,
            fmt=_choice(args, "format", FORMATS, "both"),
            max_files=max_files,
            max_bytes=max_bytes,
            out_dir=args.get("out_dir"),
            default_out="reports/repo-scout-goal",
        )
        return _json(result)
    except Exception as exc:  # noqa: BLE001
        return _error("repo_scout_goal", exc)


def doctor_tool(args: Any = None, **_kwargs: Any) -> str:
    try:
        return _json(doctor_report())
    except Exception as exc:  # noqa: BLE001
        return _error("repo_scout_doctor", exc)


# ---------------------------------------------------------------------------
# /scout slash command (raw string -> text)
# ---------------------------------------------------------------------------

def scout_command(raw_args: str = "", **_kwargs: Any) -> str:
    try:
        try:
            tokens = shlex.split(raw_args or "")
        except ValueError as exc:
            return f"repo-scout: could not parse arguments ({exc}). Run /scout help for usage."
        if not tokens or tokens[0].lower() in HELP_WORDS:
            return HELP_TEXT
        if tokens[0] == "doctor":
            info = doctor_report()
            return "\n".join(f"{key}: {value}" for key, value in info.items() if key not in {"ok", "tool"})

        depth = "standard"
        rest = tokens[1:]
        if rest:
            depth = rest[1] if rest[0] == "--depth" and len(rest) > 1 else rest[0]
        payload = json.loads(scan_tool({"repo": tokens[0], "depth": depth}))
        if not payload.get("ok"):
            return f"repo-scout error: {payload.get('error')}"
        lines = [
            f"Verdict: {payload['verdict'].upper()} (confidence {payload['confidence']:.2f})",
            f"Repo: {payload['repo']}",
            f"Safety: {payload['safety']}",
        ]
        for kind, path in payload["paths"].items():
            lines.append(f"{kind}: {path}")
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001 - never crash the session
        return f"repo-scout error: {exc}"


# ---------------------------------------------------------------------------
# Schemas and registration table
# ---------------------------------------------------------------------------

_REPO_PROP = {
    "type": "string",
    "minLength": 1,
    "maxLength": 2048,
    "description": "GitHub URL, owner/name, or path to a local directory to inspect.",
}
_DEPTH_PROP = {"type": "string", "enum": list(DEPTHS), "description": "Analysis depth (default standard)."}
_FORMAT_PROP = {"type": "string", "enum": list(FORMATS), "description": "Report format to write (default both)."}
_OUT_PROP = {
    "type": "string",
    "maxLength": 4096,
    "description": (
        "Optional output folder inside the plugin data folder. Relative paths are taken from its reports "
        "folder; absolute paths must already be inside the data folder. Default is a per-run folder there."
    ),
}
_LIMIT_PROPS = {
    "max_files": {"type": "integer", "minimum": 1, "maximum": 5_000, "default": 500, "description": "Maximum files to inspect (1-5000, default 500)."},
    "max_bytes": {"type": "integer", "minimum": 1, "maximum": 20_000_000, "default": 2_000_000, "description": "Maximum bytes to read (1-20000000, default 2000000)."},
}

SCAN_SCHEMA = {
    "name": "repo_scout_scan",
    "description": (
        "Static due-diligence scan of a repository. Reads files and writes a JSON/Markdown report; "
        "never runs the target's code. Remote GitHub repos are shallow-cloned with git and the clone is removed afterwards. "
        "Returns the verdict, confidence, top findings and report paths."
    ),
    "parameters": {
        "type": "object",
        "properties": {"repo": _REPO_PROP, "depth": _DEPTH_PROP, "format": _FORMAT_PROP, "out_dir": _OUT_PROP, **_LIMIT_PROPS},
        "required": ["repo"],
        "additionalProperties": False,
    },
}

GOAL_SCHEMA = {
    "name": "repo_scout_goal",
    "description": (
        "Like repo_scout_scan, but compiles a free-text goal (for example 'find reusable architecture patterns') "
        "into the plan and verdict. Set dry_run to only return the compiled plan without reading the repo. "
        "Never runs the target's code."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "What you want to learn from the repository."},
            "repo": _REPO_PROP,
            "depth": _DEPTH_PROP,
            "format": _FORMAT_PROP,
            "out_dir": _OUT_PROP,
            "dry_run": {"type": "boolean", "description": "Return the compiled plan only; do not scan."},
            **_LIMIT_PROPS,
        },
        "required": ["goal", "repo"],
        "additionalProperties": False,
    },
}

DOCTOR_SCHEMA = {
    "name": "repo_scout_doctor",
    "description": "Report repo-scout version, safety mode, git availability and where reports are stored. Makes no network calls.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

TOOLS: tuple[tuple[str, dict[str, Any], Callable[..., str], str], ...] = (
    ("repo_scout_scan", SCAN_SCHEMA, scan_tool, "🔎"),
    ("repo_scout_goal", GOAL_SCHEMA, goal_tool, "🎯"),
    ("repo_scout_doctor", DOCTOR_SCHEMA, doctor_tool, "🩺"),
)
