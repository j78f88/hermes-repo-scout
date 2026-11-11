"""Hermes plugin wiring: register(ctx), tool handlers and the /scout command.

No network and no real Hermes install is needed. A fake ``ctx`` records what
``register`` asks for, and a fake ``plugins.plugin_storage`` module stands in
for Hermes' per-plugin data folder.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

from repo_scout import plugin_tools

ROOT = Path(__file__).resolve().parents[1]
TINY_REPO = Path(__file__).parent / "fixtures" / "tiny_repo"
TOOL_NAMES = ["repo_scout_scan", "repo_scout_goal", "repo_scout_doctor"]


class FakeCtx:
    def __init__(self):
        self.tools: dict[str, dict] = {}
        self.commands: dict[str, dict] = {}

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler, **kwargs}

    def register_command(self, name, handler, description="", args_hint="", **kwargs):
        self.commands[name] = {"handler": handler, "description": description, "args_hint": args_hint}


def load_plugin_package():
    """Import the root __init__.py as a package, the way Hermes does."""
    name = "hermes_plugin_repo_scout_under_test"
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """Fake Hermes storage: plugins.plugin_storage.plugin_data_dir -> tmp_path/data."""
    root = tmp_path / "data"

    def plugin_data_dir(name):
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    pkg = types.ModuleType("plugins")
    pkg.__path__ = []
    storage = types.ModuleType("plugins.plugin_storage")
    storage.plugin_data_dir = plugin_data_dir
    monkeypatch.setitem(sys.modules, "plugins", pkg)
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", storage)
    return root / plugin_tools.PLUGIN_NAME


@pytest.fixture()
def no_hermes(monkeypatch):
    monkeypatch.setitem(sys.modules, "plugins.plugin_storage", None)


@pytest.fixture()
def boom(monkeypatch):
    import repo_scout.reporting as reporting

    def fail(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(reporting, "build_report", fail)


# --- register(ctx) ---------------------------------------------------------

def test_register_adds_three_tools_and_scout_command():
    ctx = FakeCtx()
    load_plugin_package().register(ctx)
    assert sorted(ctx.tools) == sorted(TOOL_NAMES)
    assert list(ctx.commands) == ["scout"]
    assert ctx.commands["scout"]["args_hint"]
    assert callable(ctx.commands["scout"]["handler"])
    for name, entry in ctx.tools.items():
        assert entry["toolset"] == "repo-scout"
        assert entry["schema"]["name"] == name
        assert callable(entry["handler"])
        assert entry["description"]


def test_schemas_are_well_formed():
    for name, schema, _handler, _emoji in plugin_tools.TOOLS:
        params = schema["parameters"]
        assert params["type"] == "object"
        assert set(params.get("required", [])) <= set(params["properties"])
        assert schema["name"] == name
    json.dumps([schema for _n, schema, _h, _e in plugin_tools.TOOLS])


def test_manifest_matches_registered_tools():
    manifest = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    declared = re.findall(r"^  - (repo_scout_\w+)$", manifest, flags=re.M)
    assert sorted(declared) == sorted(TOOL_NAMES)
    assert re.search(r"^name: repo-scout$", manifest, flags=re.M)
    floor = re.search(r'^requires_hermes: "?>=(\d+)\.(\d+)\.(\d+)"?$', manifest, flags=re.M)
    assert floor and tuple(map(int, floor.groups())) <= (0, 22, 6)
    assert re.search(r"^requires_env: \[\]$", manifest, flags=re.M)
    for key in ("storage", "subprocesses", "network", "credentials"):
        assert re.search(rf"^  {key}: >-$", manifest, flags=re.M), key


def test_plugin_code_has_no_sys_path_edits():
    for path in (ROOT / "__init__.py", ROOT / "src" / "repo_scout" / "plugin_tools.py"):
        text = path.read_text(encoding="utf-8")
        assert "sys.path.insert" not in text and "sys.path.append" not in text


# --- handlers: happy paths -------------------------------------------------

def test_doctor_tool_reports_safety_mode(data_dir):
    payload = json.loads(plugin_tools.doctor_tool({}))
    assert payload["ok"] is True
    assert payload["target_code_execution"] == "disabled"
    assert payload["default_runner"] == "no-exec"
    assert payload["storage"] == "hermes plugin data folder"
    assert payload["reports_dir"] == str(data_dir / "workspace" / "reports")


def test_scan_tool_writes_reports_under_plugin_data(data_dir):
    payload = json.loads(plugin_tools.scan_tool({"repo": str(TINY_REPO), "depth": "quick"}))
    assert payload["ok"] is True, payload
    assert payload["safety"].startswith("no-exec")
    assert payload["verdict"]
    for path in payload["paths"].values():
        resolved = Path(path).resolve()
        assert data_dir.resolve() in resolved.parents
        assert resolved.exists()
    assert (data_dir / "workspace" / "runs" / "scans.jsonl").exists()


def test_scan_tool_honours_relative_out_dir(data_dir):
    payload = json.loads(plugin_tools.scan_tool({"repo": str(TINY_REPO), "out_dir": "mine", "format": "json"}))
    assert payload["ok"] is True, payload
    assert set(payload["paths"]) == {"plan", "json"}
    assert Path(payload["paths"]["json"]).parent == (data_dir / "reports" / "mine").resolve()


def test_goal_tool_dry_run_writes_nothing(data_dir):
    planned = json.loads(plugin_tools.goal_tool({"goal": "assess risks", "repo": str(TINY_REPO), "dry_run": True}))
    assert planned["ok"] is True and planned["dry_run"] is True
    assert planned["plan"]["plan_id"]
    assert not (data_dir / "workspace").exists()


def test_goal_tool_scan(data_dir):
    scanned = json.loads(plugin_tools.goal_tool({"goal": "find reusable architecture patterns", "repo": str(TINY_REPO)}))
    assert scanned["ok"] is True, scanned
    assert scanned["goal"] == "find reusable architecture patterns"
    assert scanned["paths"]


def test_scan_falls_back_to_working_directory_outside_hermes(no_hermes, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert plugin_tools.plugin_data_root() is None
    payload = json.loads(plugin_tools.scan_tool({"repo": str(TINY_REPO), "format": "json"}))
    assert payload["ok"] is True, payload
    assert Path(payload["paths"]["json"]).resolve().is_relative_to(tmp_path.resolve())
    assert json.loads(plugin_tools.doctor_tool())["storage"].startswith("working directory")


# --- handlers: error paths -------------------------------------------------

def _assert_error(raw, fragment=None):
    assert isinstance(raw, str)
    payload = json.loads(raw)
    assert payload["ok"] is False
    assert payload["error"] and payload["error_type"]
    if fragment:
        assert fragment in payload["error"]
    return payload


@pytest.mark.parametrize(
    "args, fragment",
    [
        (None, "repo is required"),
        ({}, "repo is required"),
        ("not a dict", "JSON object"),
        ({"repo": "   "}, "repo is required"),
        ({"repo": 5}, "repo is required"),
        ({"repo": "x", "depth": "bottomless"}, "depth must be one of"),
        ({"repo": "x", "format": "xml"}, "format must be one of"),
        ({"repo": "x", "max_files": 0}, "max_files must be between"),
        ({"repo": "x", "max_files": "many"}, "max_files must be an integer"),
        ({"repo": "x", "max_bytes": True}, "max_bytes must be an integer"),
        ({"repo": "x", "out_dir": 7}, "out_dir must be a string"),
        ({"repo": "x", "out_dir": "../../escape"}, "inside the plugin reports folder"),
        ({"repo": "x", "out_dir": "/tmp/elsewhere-repo-scout"}, "inside the plugin data folder"),
    ],
)
def test_scan_tool_rejects_bad_arguments(data_dir, args, fragment):
    _assert_error(plugin_tools.scan_tool(args), fragment)


def test_scan_tool_catches_backend_failure(data_dir, boom):
    payload = _assert_error(plugin_tools.scan_tool({"repo": "owner/name"}), "synthetic failure")
    assert payload["tool"] == "repo_scout_scan"
    assert payload["error_type"] == "RuntimeError"


def test_scan_tool_rejects_unknown_reference(data_dir):
    # A path that exists neither locally nor as a GitHub reference.
    raw = plugin_tools.scan_tool({"repo": "definitely not a repo reference"})
    assert json.loads(raw)["ok"] is False


@pytest.mark.parametrize(
    "args, fragment",
    [
        (None, "goal is required"),
        ({"repo": "x"}, "goal is required"),
        ({"goal": "g"}, "repo is required"),
        ({"goal": "g", "repo": "x", "depth": "nope"}, "depth must be one of"),
        ({"goal": "g", "repo": "x", "max_bytes": -1}, "max_bytes must be between"),
        ([1, 2], "JSON object"),
    ],
)
def test_goal_tool_rejects_bad_arguments(data_dir, args, fragment):
    _assert_error(plugin_tools.goal_tool(args), fragment)


def test_goal_tool_catches_backend_failure(data_dir, boom):
    payload = _assert_error(plugin_tools.goal_tool({"goal": "g", "repo": "owner/name"}), "synthetic failure")
    assert payload["tool"] == "repo_scout_goal"


def test_goal_tool_dry_run_failure_is_json(data_dir, monkeypatch):
    import repo_scout.planner as planner

    def fail(*_a, **_k):
        raise ValueError("plan exploded")

    monkeypatch.setattr(planner, "compile_plan", fail)
    _assert_error(plugin_tools.goal_tool({"goal": "g", "repo": "x", "dry_run": True}), "plan exploded")


def test_doctor_tool_catches_failure(monkeypatch):
    def fail():
        raise OSError("disk gone")

    monkeypatch.setattr(plugin_tools, "doctor_report", fail)
    payload = _assert_error(plugin_tools.doctor_tool({}), "disk gone")
    assert payload["tool"] == "repo_scout_doctor"


def test_handlers_accept_extra_kwargs_from_hermes(data_dir):
    assert json.loads(plugin_tools.doctor_tool({}, task_id="t1", parent_agent=None))["ok"] is True
    _assert_error(plugin_tools.scan_tool({}, task_id="t1"))


def test_long_errors_are_truncated(data_dir, monkeypatch):
    import repo_scout.reporting as reporting

    def fail(*_a, **_k):
        raise RuntimeError("x" * 5000)

    monkeypatch.setattr(reporting, "build_report", fail)
    payload = _assert_error(plugin_tools.scan_tool({"repo": "owner/name"}))
    assert len(payload["error"]) < 600


# --- /scout command --------------------------------------------------------

def test_scout_command_usage_and_doctor(data_dir):
    assert "Usage:\n  /scout <repo>" in plugin_tools.scout_command("")
    assert "Usage:\n  /scout <repo>" in plugin_tools.scout_command("help")
    doctor = plugin_tools.scout_command("doctor")
    assert "target_code_execution: disabled" in doctor


def test_scout_command_scans_with_default_output(data_dir):
    text = plugin_tools.scout_command(f"'{TINY_REPO}' quick")
    assert text.startswith("Verdict: ")
    assert "no-exec" in text
    assert str(data_dir) in text
    assert plugin_tools.scout_command(f"{TINY_REPO} --depth quick").startswith("Verdict: ")


def test_scout_command_error_paths(data_dir, boom):
    assert plugin_tools.scout_command("owner/name").startswith("repo-scout error: synthetic failure")
    assert "could not parse" in plugin_tools.scout_command("'unterminated")
    assert "depth must be one of" in plugin_tools.scout_command("owner/name sideways")


def test_scout_command_never_raises(monkeypatch):
    def fail(_args):
        raise RuntimeError("late failure")

    monkeypatch.setattr(plugin_tools, "scan_tool", fail)
    assert plugin_tools.scout_command("owner/name") == "repo-scout error: late failure"


# --- storage confinement and strict arguments ---------------------------------

def test_out_dir_is_confined_to_the_data_folder(data_dir, tmp_path):
    outside = tmp_path / "outside"
    link = data_dir / "reports" / "link-out"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path, target_is_directory=True)
    for bad in (str(outside), str(data_dir), "link-out/x", str(link / "x")):
        payload = _assert_error(plugin_tools.scan_tool({"repo": str(TINY_REPO), "out_dir": bad}), "out_dir must stay inside")
        assert payload["tool"] == "repo_scout_scan"
    assert not outside.exists()
    assert not (tmp_path / "x").exists()


def test_absolute_out_dir_inside_the_data_folder_is_allowed(data_dir):
    target = data_dir / "reports" / "pinned"
    payload = json.loads(plugin_tools.scan_tool({"repo": str(TINY_REPO), "out_dir": str(target), "format": "json"}))
    assert payload["ok"] is True, payload
    assert Path(payload["paths"]["json"]).parent == target.resolve()


def test_out_dir_is_used_as_given_outside_hermes(no_hermes, tmp_path):
    target = tmp_path / "anywhere"
    payload = json.loads(plugin_tools.scan_tool({"repo": str(TINY_REPO), "out_dir": str(target), "format": "json"}))
    assert payload["ok"] is True, payload
    assert Path(payload["paths"]["json"]).parent == target.resolve()


@pytest.mark.parametrize("value", ["true", "false", 1, 0])
def test_dry_run_must_be_a_boolean(data_dir, value):
    _assert_error(plugin_tools.goal_tool({"goal": "g", "repo": str(TINY_REPO), "dry_run": value}), "dry_run must be a boolean")
    assert not (data_dir / "workspace").exists()


def test_schemas_are_strict_and_bounded():
    for name, schema, _handler, _emoji in plugin_tools.TOOLS:
        params = schema["parameters"]
        assert params["additionalProperties"] is False, name
        for key, prop in params["properties"].items():
            if prop["type"] == "string" and "enum" not in prop:
                assert "maxLength" in prop, (name, key)
            if prop["type"] == "integer":
                assert {"minimum", "maximum"} <= set(prop), (name, key)
    limits = plugin_tools.SCAN_SCHEMA["parameters"]["properties"]
    for key, (low, high) in plugin_tools._INT_LIMITS.items():
        assert (limits[key]["minimum"], limits[key]["maximum"]) == (low, high)


def test_register_is_inert(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("registration attempted I/O")

    monkeypatch.setattr(plugin_tools, "plugin_data_root", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    monkeypatch.setattr("socket.socket", forbidden)
    ctx = FakeCtx()
    load_plugin_package().register(ctx)
    assert sorted(ctx.tools) == sorted(TOOL_NAMES)


def test_plugin_entry_files_read_no_credentials():
    for path in (ROOT / "__init__.py", ROOT / "src" / "repo_scout" / "plugin_tools.py"):
        text = path.read_text(encoding="utf-8")
        assert "environ" not in text and "getenv" not in text, path.name
        assert ".env" not in re.sub(r"``\.env``", "", text), path.name


# --- /help text, README and visuals (docs pass) ------------------------------

import xml.etree.ElementTree as ET  # noqa: E402


def _readme() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("word", ["", "help", "HELP", "-h", "--help", "?"])
def test_scout_help_words_all_print_the_help_text(word):
    assert plugin_tools.scout_command(word) == plugin_tools.HELP_TEXT


def test_help_text_covers_every_subcommand_depth_and_tool():
    text = plugin_tools.HELP_TEXT
    for needle in ["Usage:", "Examples:", "Notes:", "/scout doctor", "/scout help",
                   *plugin_tools.DEPTHS, *TOOL_NAMES]:
        assert needle in text, needle
    assert max(len(line) for line in text.splitlines()) <= 90


def test_registered_command_line_does_not_repeat_the_usage():
    entry = {}
    ctx = FakeCtx()
    load_plugin_package().register(ctx)
    entry = ctx.commands["scout"]
    assert "/scout" not in entry["description"]
    for needle in [*plugin_tools.DEPTHS, "doctor", "help"]:
        assert needle in entry["args_hint"]


def test_parse_error_points_to_help():
    assert plugin_tools.scout_command("'unterminated").endswith("Run /scout help for usage.")


def test_readme_shows_the_exact_help_text():
    readme = _readme()
    assert "```text\n" + plugin_tools.HELP_TEXT + "\n```" in readme


def test_readme_troubleshooting_quotes_real_messages():
    source = (ROOT / "src" / "repo_scout" / "plugin_tools.py").read_text(encoding="utf-8")
    intake = (ROOT / "src" / "repo_scout" / "intake.py").read_text(encoding="utf-8")
    for message in ["absolute out_dir must stay inside the plugin data folder", "depth must be one of: quick, standard, deep"]:
        assert message in _readme(), message
    assert "absolute out_dir must stay inside the plugin data folder" in source
    assert "{key} must be one of" in source and plugin_tools.DEPTHS == ("quick", "standard", "deep")
    assert "Unsupported repo reference" in _readme() and "Unsupported repo reference" in intake


def test_readme_visuals_exist_parse_and_stay_self_contained():
    readme = _readme()
    for name in ["banner.svg", "flow.svg"]:
        assert f"docs/assets/{name})" in readme
        path = ROOT / "docs" / "assets" / name
        root = ET.parse(path).getroot()
        assert root.tag.endswith("svg")
        assert root.find("{http://www.w3.org/2000/svg}title") is not None
        body = path.read_text(encoding="utf-8")
        assert "<script" not in body and "href=" not in body and "@import" not in body
        assert body.count("http") == body.count("http://www.w3.org/2000/svg")
