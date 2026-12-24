import argparse
import subprocess
import sys
from pathlib import Path

import pytest

from object_storage_toolkit import bucket_stats as stats
from object_storage_toolkit import cli, manager


def test_manager_project_workspace_and_forwarding(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "PROJECTS", tmp_path / "private workspaces" / "projects")
    project = manager.PROJECTS / "case_alpha"
    project.mkdir(parents=True)
    workspace = project / "cdns" / "edge"
    workspace.mkdir(parents=True)
    manager.save_json(
        workspace / manager.CONFIG_NAME, {"base_url": "https://assets.example.invalid/"}
    )
    command = manager.make_command(
        "bucket_fs", workspace, {"base_url": "https://assets.example.invalid/"}, ["--workers", "2"]
    )
    assert command[0] == sys.executable
    assert command[command.index("--workers") + 1] == "2"
    assert "--db" in command and "--out" in command
    assert "private workspaces" in command[command.index("--out") + 1]


def test_manager_create_and_missing_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "PROJECTS", tmp_path / "projects")
    manager.project_create(argparse.Namespace(project="release_case"))
    assert manager.project_dir("release_case").is_dir()
    with pytest.raises(manager.ManagerError, match="workspace not found"):
        manager.load_config("release_case", "missing")


def test_manager_run_forwards_arguments_and_working_directory(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace with spaces"
    workspace.mkdir()
    monkeypatch.setattr(
        manager, "load_config", lambda *_: {"base_url": "https://assets.example.invalid/"}
    )
    captured = {}

    class Result:
        returncode = 0

    def fake_run(command, cwd, check):
        captured.update(command=command, cwd=cwd, check=check)
        return Result()

    monkeypatch.setattr(manager.subprocess, "run", fake_run)
    args = argparse.Namespace(
        project="release_case", cdn="edge", script="bucket_fs", script_args=["--", "--workers", "7"]
    )
    monkeypatch.setattr(manager, "cdn_dir", lambda *_: workspace)
    manager.run_script(args)
    assert captured["cwd"] == workspace
    assert captured["command"][captured["command"].index("--workers") + 1] == "7"
    assert " " in str(manager.cdn_dir("case_alpha", "edge"))


@pytest.mark.parametrize(
    "script",
    [
        "bucket_inventory.py",
        "build_index.py",
        "bucket_fs.py",
        "selective_bucket_download.py",
        "cdn_mirror.py",
        "bucket_stats.py",
        "manager.py",
        "parse_manifests.py",
        "inspect_bundles.py",
    ],
)
def test_compatibility_script_help(script):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / script), "--help"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout.lower()


def test_importing_stats_does_not_request_network():
    result = subprocess.run(
        [sys.executable, "-c", "import object_storage_toolkit.bucket_stats"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert result.stdout == ""


@pytest.mark.parametrize(
    "command",
    ["inventory", "index", "fs", "web", "stats", "download", "mirror", "manifests", "bundles"],
)
def test_unified_tool_help(command, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([command, "--help"])
    assert exc.value.code == 0
    assert "usage:" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("command", ["project", "cdn", "status", "run"])
def test_unified_manager_help_has_no_duplicate_subcommand(command, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([command, "--help"])
    output = capsys.readouterr().out.lower()
    assert exc.value.code == 0
    assert f"objectrover {command} {command}" not in output
    assert "usage:" in output


def test_root_help_lists_web_once(capsys):
    assert cli.main(["--help"]) == 0
    assert capsys.readouterr().out.count("    web ") == 1


def test_unified_cli_version_and_unknown_command(capsys):
    assert cli.main(["--version"]) == 0
    version = capsys.readouterr().out
    assert "objectrover 0.2.1" in version
    with pytest.raises(SystemExit) as exc:
        cli.main(["missing"])
    assert exc.value.code == 2


def test_unified_manager_error_exit_code(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["project", "create", "bad/name"])
    assert exc.value.code == 2
    assert "usage:" in capsys.readouterr().err.lower()


def test_optional_bundle_dependency_error_is_friendly(tmp_path, monkeypatch, capsys):
    from object_storage_toolkit import inspect_bundles

    bundle = tmp_path / "sample.bundle"
    bundle.write_bytes(b"not executed")
    monkeypatch.setitem(sys.modules, "UnityPy", None)
    assert inspect_bundles.main([str(bundle)]) == 1
    error = capsys.readouterr().err
    assert "UnityPy is required" in error
    assert "Traceback" not in error


def test_stats_reports_certificate_failure_without_traceback(monkeypatch, capsys):
    import ssl
    import urllib.error
    import urllib.request

    def fail(*_args, **_kwargs):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("IP address mismatch"))

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    result = stats.main(["--list-url", "https://127.0.0.1/", "--timeout", "1"])
    output = capsys.readouterr()
    assert result == 2
    assert "IP address mismatch" in output.err
    assert "Traceback" not in output.err


def test_stats_insecure_passes_unverified_context(monkeypatch, capsys):
    import ssl
    import urllib.request

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/" />'

    def fake_open(_request, *, timeout, context):
        assert timeout == 60
        assert context.check_hostname is False
        assert context.verify_mode == ssl.CERT_NONE
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    assert stats.main(["--list-url", "https://127.0.0.1/", "--insecure"]) == 0
    assert "BUCKET SUMMARY" in capsys.readouterr().out
