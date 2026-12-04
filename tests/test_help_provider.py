"""Tests for contextual command extraction and help lookup."""

from lanimret.help_provider import HelpProvider, extract_command_at_cursor


def test_extract_simple_command():
    assert extract_command_at_cursor("ls -la /tmp", 0) == "ls"
    assert extract_command_at_cursor("ls -la /tmp", 8) == "ls"


def test_extract_in_pipeline():
    cmd = "cat access.log | grep 500 | sed 's/a/b/' | sort -n"
    assert extract_command_at_cursor(cmd, 2) == "cat"
    assert extract_command_at_cursor(cmd, cmd.index("500")) == "grep"
    assert extract_command_at_cursor(cmd, cmd.index("s/a/b")) == "sed"
    assert extract_command_at_cursor(cmd, len(cmd) - 1) == "sort"


def test_extract_multiline_pipeline_and_wrappers():
    cmd = "FOO=1 sudo -u root /usr/bin/awk '{print $1}' \\\n  | uniq -c"
    assert extract_command_at_cursor(cmd, cmd.index("awk")) == "awk"
    assert extract_command_at_cursor(cmd, cmd.index("uniq")) == "uniq"


def test_help_provider_resolves_standard_command():
    provider = HelpProvider()
    res = provider.get_help("ls")
    assert res.command == "ls"
    assert res.source in ("tldr", "man", "--help")
    assert len(res.content) > 20
