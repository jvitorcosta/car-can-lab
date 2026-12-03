"""Tests for the one command line, `python -m tools.sniff` (Typer + Rich)."""
import os

from typer.testing import CliRunner

from tools.sniff import adaptercheck, cli, elm, fakeelm, sniffer

DATA = os.path.join(os.path.dirname(__file__), "data")
runner = CliRunner()


def _run(*args):
    return runner.invoke(cli.app, list(args), env={"COLUMNS": "120", "NO_COLOR": "1"})


def test_no_arguments_shows_the_commands():
    r = _run()
    for name in ("check", "sniff", "analyze", "convert"):
        assert name in r.output


def test_analyze_shows_each_mark_and_its_suspect():
    r = _run("analyze", os.path.join(DATA, "gear.log"))
    assert r.exit_code == 0, r.output
    assert "MARK 1" in r.output and "191" in r.output and "byte 2" in r.output


def test_analyze_a_missing_file_says_so():
    r = _run("analyze", "nope.log")
    assert r.exit_code != 0


def test_simulated_29_bit_session_records_and_finds_the_gear(tmp_path):
    r = _run("sniff", "--simulate", "--ext", "--virtual", "--out", str(tmp_path))
    assert r.exit_code == 0, r.output
    assert os.path.exists(tmp_path / "001.log")
    assert "18F005A0" in r.output and "byte 2" in r.output     # the analysis runs after the demo


def test_sniff_needs_one_way_to_reach_the_adapter():
    assert _run("sniff").exit_code != 0
    assert _run("sniff", "--port", "COM5", "--ble").exit_code != 0


def test_check_shows_the_verdict(monkeypatch):
    fake = fakeelm.FakeElm(virtual=True)
    monkeypatch.setattr(sniffer, "open_serial", lambda port, baud=None: (elm.Adapter(fake, now=fake.now), fake))
    r = _run("check", "--port", "COM5")
    assert r.exit_code == 0, r.output
    assert "USABLE" in r.output and "docs/adapters.md" in r.output


def test_check_needs_one_way_to_reach_the_adapter():
    assert _run("check").exit_code != 0


def test_convert_writes_a_recording(tmp_path):
    src = tmp_path / "candump.log"
    src.write_text("(1698400000.000000) vcan0 244#0000000123\n(1698400000.100000) vcan0 18DAF110#0102\n")
    out = tmp_path / "r.log"
    r = _run("convert", str(src), "--out", str(out))
    assert r.exit_code == 0, r.output
    lines = out.read_text().splitlines()
    assert lines[1] == "F 0 244 00 00 00 01 23" and lines[2] == "F 100 18DAF110 01 02"


# The adapter check on a 29-bit car (the Honda City): the PC tools take it since 29-bit support.

def test_adapter_check_takes_a_29_bit_car():
    fake = fakeelm.FakeElm(virtual=True, proto="7", ext=True)
    r = adaptercheck.check(elm.Adapter(fake, now=fake.now))
    assert r.frames > 0 and r.ids == 4
    assert adaptercheck.verdict(r).startswith("USABLE")
