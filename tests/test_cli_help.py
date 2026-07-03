from __future__ import annotations

import pytest

from dealbot.app import main


@pytest.mark.parametrize(
    "command_name",
    ["start", "doctor", "test", "profile", "status", "logs", "metrics", "reset"],
)
def test_cli_help_lists_expected_top_level_commands(command_name: str, capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert command_name in output
    assert "--test-mode" in output
