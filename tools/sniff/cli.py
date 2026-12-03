"""One command line for the PC tools, `python -m tools.sniff`, built on Typer (commands and --help)
and Rich (colours, tables, the spinner).

  python -m tools.sniff check --port COM5           can this adapter monitor silently?
  python -m tools.sniff sniff --ble                 sweep the bus, then record (Enter = MARK)
  python -m tools.sniff sniff --simulate --ext      no hardware: a 29-bit car like the Honda City
  python -m tools.sniff analyze recordings/001.log  which bytes changed at each MARK
  python -m tools.sniff convert candump.log         a candump log into a recording

Each command is the module of the same job underneath (adaptercheck, sniffer, analyze,
candump2rec), so the listen-only gate is the same one.
"""
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from tools.sniff import adaptercheck, analyze as analysis, candump2rec, elm, links, recording, sniffer

app = typer.Typer(no_args_is_help=True, add_completion=False, rich_markup_mode="rich",
                  help="car-can-lab on the PC: listen to a car's CAN bus over an ELM327 (Vgate iCar Pro, "
                       "Bluetooth or USB) and find which bytes carry what. Listen only.")
console = Console(highlight=False)

PORT = typer.Option(None, "--port", help="Serial port: COM5, /dev/ttyUSB0, /dev/rfcomm0.")
BLE = typer.Option(False, "--ble", help="Find a BLE adapter (the Vgate iCar Pro).")
BAUD = typer.Option(None, "--baud", help="Serial speed (default: tries the usual ones).")
ADDRESS = typer.Option(None, "--address", help="BLE address, instead of scanning.")
VERDICT_STYLE = {"USABLE": "green", "PROMISING": "yellow", "NOTHING": "yellow"}


def _say(text):
    console.print(f"[cyan]>[/] {text}")


def _one_way(port, ble, simulate=None):
    """Exactly one way to reach the adapter; simulate is None where the command has no --simulate."""
    if sum([bool(port), ble, bool(simulate)]) != 1:
        raise typer.BadParameter("pick exactly one: " + ("--simulate, " if simulate is not None else "")
                                 + "--port or --ble")


def _connect(port, ble, baud, address):
    if port:
        adapter, link = sniffer.open_serial(port, baud)
        return adapter, link, "serial"
    link = links.BleLink(address)
    return elm.Adapter(link), link, "BLE"


def _stopped(e):
    console.print(f"[red]stopped:[/] {e}")
    raise typer.Exit(1)


@app.command()
def check(port: Optional[str] = PORT, ble: bool = BLE, baud: Optional[int] = BAUD,
          address: Optional[str] = ADDRESS):
    """Says whether an adapter can be used, before anyone goes out to the car."""
    _one_way(port, ble)
    try:
        with console.status("asking the adapter..."):
            adapter, link, name = _connect(port, ble, baud, address)
            r = adaptercheck.check(adapter)
            link.close()
    except (elm.Refused, elm.LinkLost) as e:
        _stopped(e)
    except elm.Reset:
        _stopped("the adapter restarted during the check; try again")
    v = adaptercheck.verdict(r)
    t = Table.grid(padding=(0, 2))
    t.add_row("adapter", r.name or "?")
    t.add_row("silent monitoring", "yes" if r.silent else f"no (ATCSM1 answered {r.silent_answer})")
    t.add_row("car answered", f"yes, protocol {r.protocol or '?'}" if r.car else "no")
    if r.car:
        t.add_row("frames heard", f"{r.frames} from {r.ids} IDs in {r.seconds:.1f} s")
    style = VERDICT_STYLE.get(v.split(":")[0].split(" ")[0], "red")
    console.print(Panel(t, title=f"[bold {style}]{v}[/]", title_align="left", border_style=style))
    console.print("For docs/adapters.md (fill in the ? columns: the product, and your car):")
    console.print(adaptercheck.report_line(r, name), markup=False)
    raise typer.Exit(0 if r.silent else 1)


@app.command()
def sniff(simulate: bool = typer.Option(False, "--simulate", help="A scripted session on a simulated car."),
          ext: bool = typer.Option(False, "--ext", help="With --simulate: a 29-bit car (like the Honda City)."),
          port: Optional[str] = PORT, ble: bool = BLE, baud: Optional[int] = BAUD,
          address: Optional[str] = ADDRESS,
          out: Path = typer.Option(Path("recordings"), "--out", help="Folder for recordings."),
          virtual: bool = typer.Option(False, "--virtual", hidden=True, help="Demo without waiting (tests).")):
    """Sweeps the bus once to learn the IDs, then records them. Enter = MARK, q then Enter = stop."""
    _one_way(port, ble, simulate)
    try:
        if simulate:
            with console.status("simulated car: sweeping, then 40 s of shifts with a MARK at each..."):
                path = sniffer.run_demo(str(out), virtual=virtual, say=_say, ext=ext)
            console.print(f"[green]recorded[/] {path}\n")
            _render(recording.read(path))
            return
        adapter, link, _ = _connect(port, ble, baud, address)
        code = sniffer.run_live(adapter, link, str(out), say=_say)
    except (elm.Refused, elm.LinkLost) as e:
        _stopped(e)
    except elm.Reset:
        _stopped("the adapter restarted")
    raise typer.Exit(code)


@app.command()
def analyze(path: Path = typer.Argument(..., exists=True, dir_okay=False, help="A recording (.log)."),
            top: int = typer.Option(5, "--top", help="How many suspects to show for each MARK.")):
    """Shows which bytes changed at each MARK, and which track the OBD readings."""
    _render(recording.read(str(path)), top)


@app.command()
def convert(path: Path = typer.Argument(..., exists=True, dir_okay=False, help="A candump -l log."),
            out: Optional[Path] = typer.Option(None, "--out", help="Write here instead of the screen.")):
    """Turns a candump log (ICSim on a virtual CAN bus) into a recording the analyzer reads."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = candump2rec.convert(f)
    if out:
        out.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        console.print(f"[green]wrote[/] {len(lines) - 1 if lines else 0} frame lines to {out}")
    else:
        for x in lines:
            print(x)


def _hex(v):
    return "--" if v is None else f"{v:02X}"


def _render(rec, top=5):
    """The analyzer's report as Rich tables: a header, then one table for each MARK and OBD reading."""
    h = rec.header

    def ident(c):
        return elm.id_text(c, rec.ext)
    console.print(f"[bold]recording {h.get('number', '?')}[/] ({h.get('when', '?')}, adapter {h.get('adapter', '?')}): "
                  f"{len(rec.frames)} frame lines, {len({c for _, c, _ in rec.frames})} IDs, "
                  f"{len(rec.marks)} marks, {rec.skipped} lines skipped")
    noise = sorted(analysis.noisy(rec))
    console.print(f"[dim]noisy (left out): {', '.join(f'{ident(c)} byte {i}' for c, i in noise) or 'none'}[/]")
    for ms, n in rec.marks:
        t = Table(title=f"MARK {n} at {ms / 1000:.1f} s", title_justify="left", title_style="bold yellow")
        for col in ("ID", "byte", "before", "after", "score"):
            t.add_column(col, justify="right" if col == "score" else "left")
        for x in analysis.suspects(rec, n)[:top]:
            t.add_row(ident(x.id), f"byte {x.byte}", _hex(x.old), _hex(x.new), str(x.score))
        console.print(t if t.row_count else f"[bold yellow]MARK {n}[/] at {ms / 1000:.1f} s: nothing changed")
    for name in sorted(rec.obd):
        t = Table(title=f"{name} ({len(rec.obd[name])} readings) tracks best", title_justify="left",
                  title_style="bold magenta")
        for col in ("ID", "bytes", "corr"):
            t.add_column(col, justify="right" if col == "corr" else "left")
        for x in analysis.track(rec, name)[:top]:
            what = f"byte {x.start_byte}" if x.width == 1 else f"bytes {x.start_byte}-{x.start_byte + 1} {x.order}"
            t.add_row(ident(x.id), what, f"{x.corr:+.3f}")
        console.print(t)
