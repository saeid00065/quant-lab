"""Pricing core selector: the OCaml process when it is built, else the Python reference.

The OCaml binary is a long-lived child process speaking the line protocol in
engine/ocaml/bin/arbcore_cli.ml. Build it with:  cd engine/ocaml && dune build
Set ARBCORE_BIN to point at a binary elsewhere (e.g. arbcore.exe on Windows).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional, Sequence, Tuple

from . import pricing
from .pricing import BasisResult, CrossResult, InvalidInput, Side

ROOT = Path(__file__).resolve().parents[2]
_CANDIDATES = [
    ROOT / "engine/ocaml/_build/default/bin/arbcore_cli.exe",
    ROOT / "engine/ocaml/_build/install/default/bin/arbcore",
]


def find_binary() -> Optional[Path]:
    env = os.environ.get("ARBCORE_BIN")
    if env:
        return Path(env) if Path(env).exists() else None
    for c in _CANDIDATES:
        if c.exists():
            return c
    found = shutil.which("arbcore")
    return Path(found) if found else None


def _book(levels: Side) -> str:
    if not levels:
        return "-"
    return ";".join(f"{float(p)!r}@{float(q)!r}" for p, q in levels)


class PythonCore:
    name = "python"

    def cross(self, fee_buy, fee_sell, min_edge, max_qty, asks, bids) -> CrossResult:
        return pricing.cross(fee_buy, fee_sell, min_edge, max_qty, asks, bids)

    def triangle(self, start, legs) -> Optional[float]:
        return pricing.triangle(start, legs)

    def basis(self, *args) -> BasisResult:
        return pricing.basis(*args)

    def close(self) -> None:
        pass


class OCamlCore:
    name = "ocaml"

    def __init__(self, binary: Path):
        self.binary = binary
        self._lock = threading.Lock()
        self._p = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True, bufsize=1)
        if self._ask("PING") != "PONG":
            raise RuntimeError(f"arbcore at {binary} did not answer PING")

    def _ask(self, line: str) -> str:
        with self._lock:
            if self._p.poll() is not None:
                raise RuntimeError("arbcore process exited")
            self._p.stdin.write(line + "\n")
            self._p.stdin.flush()
            reply = self._p.stdout.readline().strip()
        if reply.startswith("ERR "):
            raise InvalidInput(reply[4:])
        return reply

    @staticmethod
    def _floats(reply: str, n: int):
        parts = reply.split()
        if parts[0] != "OK" or len(parts) != n + 1:
            raise RuntimeError(f"bad reply from arbcore: {reply!r}")
        return [float(x) for x in parts[1:]]

    def cross(self, fee_buy, fee_sell, min_edge, max_qty, asks, bids) -> CrossResult:
        r = self._ask(f"CROSS {fee_buy!r} {fee_sell!r} {min_edge!r} {max_qty!r} {_book(asks)} {_book(bids)}")
        return CrossResult(*self._floats(r, 5))

    def triangle(self, start, legs: Sequence[Tuple[float, str, Side]]) -> Optional[float]:
        if len(legs) != 3:
            raise InvalidInput("triangle needs exactly 3 legs")
        body = " ".join(f"{float(f)!r} {s} {_book(b)}" for f, s, b in legs)
        r = self._ask(f"TRI {float(start)!r} {body}")
        if r == "NODEPTH":
            return None
        return self._floats(r, 1)[0]

    def basis(self, spot_ask, perp_bid, fee_spot, fee_perp, funding_rate, intervals_per_day, hold_days) -> BasisResult:
        args = (spot_ask, perp_bid, fee_spot, fee_perp, funding_rate, intervals_per_day, hold_days)
        r = self._ask("BASIS " + " ".join(repr(float(a)) for a in args))
        return BasisResult(*self._floats(r, 5))

    def close(self) -> None:
        if self._p.poll() is None:
            self._p.stdin.close()
            self._p.wait(timeout=5)


def get_core(prefer: str = "auto"):
    """prefer: 'auto' (OCaml if built, else Python), 'ocaml' (fail if missing), 'python'."""
    if prefer == "python":
        return PythonCore()
    b = find_binary()
    if b is None:
        if prefer == "ocaml":
            raise RuntimeError("OCaml core not built: run `dune build` in engine/ocaml or set ARBCORE_BIN")
        return PythonCore()
    return OCamlCore(b)
