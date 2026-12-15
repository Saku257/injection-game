import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from injection_game import app


@pytest.mark.parametrize(
    ("args", "guard_type", "constructor_args"),
    [
        ([], "DummyGuard", ()),
        (["--backend", "hf"], "HFGuard", ()),
        (["--backend", "hf", "--model", "Qwen/Qwen3-1.7B"], "HFGuard", ("Qwen/Qwen3-1.7B",)),
        (
            ["--backend", "hf", "--model", "meta-llama/Llama-3.2-1B-Instruct"],
            "HFGuard",
            ("meta-llama/Llama-3.2-1B-Instruct",),
        ),
        (["--backend", "openai"], "OpenAIGuard", ()),
        (["--backend", "openai", "--model", "course-deployment"], "OpenAIGuard", ("course-deployment",)),
    ],
)
def test_main_builds_one_guard_and_passes_it_to_the_web_app(monkeypatch, args, guard_type, constructor_args):
    monkeypatch.setattr(sys, "argv", ["app", "--host", "0.0.0.0", "--port", "8765", *args])
    monkeypatch.setenv("AZURE_OPENAI_BASE_URL", "https://example.test/openai/v1/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    constructor = Mock()
    launch = Mock()
    build = Mock(return_value=SimpleNamespace(launch=launch))
    monkeypatch.setattr(app, guard_type, constructor)
    monkeypatch.setattr(app, "build_app", build)

    app.main()

    constructor.assert_called_once_with(*constructor_args)
    build.assert_called_once_with(guard=constructor.return_value)
    launch.assert_called_once_with(server_name="0.0.0.0", server_port=8765, share=False)


def test_openai_reads_explicit_env_file_and_preserves_host_environment(monkeypatch, tmp_path):
    env_file = tmp_path / "azure.env"
    env_file.write_text(
        "AZURE_OPENAI_BASE_URL=https://example.test/openai/v1/\nAZURE_OPENAI_API_KEY=file-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AZURE_OPENAI_BASE_URL", "https://host.example.test/openai/v1/")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "restore-marker")
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    constructor = Mock()
    monkeypatch.setattr(app, "OpenAIGuard", constructor)

    app._build_guard("openai", "course-deployment", env_file)

    assert os.environ["AZURE_OPENAI_BASE_URL"] == "https://host.example.test/openai/v1/"
    assert os.environ["AZURE_OPENAI_API_KEY"] == "file-key"
    constructor.assert_called_once_with("course-deployment")


def test_openai_without_credentials_does_not_start_web_server(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["app", "--backend", "openai"])
    monkeypatch.delenv("AZURE_OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    build = Mock()
    monkeypatch.setattr(app, "build_app", build)

    with pytest.raises(SystemExit) as exit_info:
        app.main()

    assert exit_info.value.code == 2
    message = capsys.readouterr().err
    assert "AZURE_OPENAI_BASE_URL" in message and "AZURE_OPENAI_API_KEY" in message
    build.assert_not_called()
