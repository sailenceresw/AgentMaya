"""Offline self-check: is this machine ready to run Maya?

    python -m maya.selfcheck            # everything, about a minute
    python -m maya.selfcheck --quick    # skip the test suite

Runs on Windows, macOS and Linux with nothing but the Python that will run
Maya. It never places an order, never needs keys and never touches the
network:

- the sim run and the scripted demo run in a throwaway folder, so their
  trades never land in this folder's ``maya_journal.db`` (the journal
  restores risk state on the next start, so sim trades there would leak into
  a real run), and so a local ``.env`` cannot switch them to a live mode;
- every ``MAYA_*`` / key variable inherited from the shell is dropped for the
  same reason, and the safe defaults are set explicitly;
- the local ``.env`` is only read to *report* the mode and venue it would
  start in. Secret values are never printed, only whether they are set.

Exit code 0 means every required check passed.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# (import name, pip name, required). Optional ones only matter for the
# feature named in requirements.txt next to them.
PACKAGES = [
    ("langgraph", "langgraph", True),
    ("langchain_core", "langchain-core", True),
    # The DLL Windows Smart App Control blocked on 2026-11-23 (requirements.txt):
    # if this import fails, nothing that loads langgraph can start.
    ("xxhash", "xxhash", True),
    ("pandas", "pandas", True),
    ("numpy", "numpy", True),
    ("pydantic", "pydantic", True),
    ("pydantic_settings", "pydantic-settings", True),
    ("dotenv", "python-dotenv", True),
    ("loguru", "loguru", True),
    ("ccxt", "ccxt", True),
    ("websockets", "websockets", False),
    ("langchain_anthropic", "langchain-anthropic", False),
    ("hyperliquid", "hyperliquid-python-sdk", False),
    ("matplotlib", "matplotlib", False),
]

# Shell variables that could steer a child run away from a safe sim.
_DROP_PREFIXES = ("MAYA_", "LANGSMITH_", "LANGCHAIN_")
_DROP_NAMES = {"ANTHROPIC_API_KEY", "BINANCE_API_KEY", "BINANCE_API_SECRET"}
SAFE_ENV = {
    "MAYA_MODE": "sim",
    "MAYA_API_ENABLED": "false",
    "MAYA_TELEGRAM_ENABLED": "false",
    "MAYA_LLM_ENABLED": "false",
    "MAYA_LANGSMITH_TRACE": "off",
    "MAYA_USE_WEBSOCKET": "false",
    "MAYA_KRONOS_ENABLED": "false",
}
_SECRET_HINTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PRIVATE", "SEED", "MNEMONIC")


@dataclass
class Result:
    name: str
    ok: bool
    required: bool
    detail: str
    seconds: float = 0.0

    @property
    def label(self) -> str:
        if self.ok:
            return "PASS"
        return "FAIL" if self.required else "warn"


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(_DROP_PREFIXES) and k not in _DROP_NAMES}
    env.update(SAFE_ENV)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"   # Windows consoles default to cp1252
    if extra:
        env.update(extra)
    return env


def _run(args: list[str], cwd: Path, env: dict[str, str], timeout: float):
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env, timeout=timeout,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def _tail(text: str, n: int = 6) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return "\n".join("      " + ln for ln in lines[-n:])


# -- checks -------------------------------------------------------------------- #
def check_python() -> Result:
    v = sys.version_info
    return Result("python >= 3.11", v >= (3, 11), True,
                  f"{v.major}.{v.minor}.{v.micro} at {sys.executable}")


def check_packages() -> list[Result]:
    out = []
    for mod, pip_name, required in PACKAGES:
        try:
            m = importlib.import_module(mod)
            out.append(Result(f"import {mod}", True, required,
                              getattr(m, "__version__", "") or "ok"))
        except Exception as exc:  # noqa: BLE001 — a blocked DLL raises OSError, not ImportError
            out.append(Result(f"import {mod}", False, required,
                              f"{type(exc).__name__}: {exc} -> pip install {pip_name}"))
    return out


def check_dotenv(repo: Path = REPO) -> Result:
    """Report what a plain ``python -m maya`` here would start as. Read-only."""
    path = repo / ".env"
    if not path.exists():
        return Result(".env", True, False, "none: Maya starts in sim mode with no keys")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    mode = values.get("MAYA_MODE", "sim") or "sim"
    venue = values.get("MAYA_VENUE", "binance") or "binance"
    secrets = sorted(k for k, v in values.items()
                     if v and any(h in k.upper() for h in _SECRET_HINTS))
    detail = f"MAYA_MODE={mode} MAYA_VENUE={venue}; secrets set: {', '.join(secrets) or 'none'}"
    if mode == "live":
        armed = values.get("MAYA_LIVE_CONFIRM") == "I_UNDERSTAND_THE_RISK"
        detail += ("; LIVE and ARMED: python -m maya will trade real money"
                   if armed else "; live mode but MAYA_LIVE_CONFIRM not set, so it will refuse")
        return Result(".env", False, False, detail)
    return Result(".env", True, False, detail)


def check_tests() -> Result:
    # pytest is a development tool, so requirements.txt does not install it.
    if importlib.util.find_spec("pytest") is None:
        return Result("test suite (pytest)", False, True,
                      "pytest not installed: pip install pytest (or run with --quick)")
    t = time.monotonic()
    p = _run(["-m", "pytest", "-q", "-p", "no:cacheprovider"], REPO, safe_env(), 900)
    last = (p.stdout.strip().splitlines() or [""])[-1]
    return Result("test suite (pytest)", p.returncode == 0, True,
                  last if p.returncode == 0 else last + "\n" + _tail(p.stdout, 15),
                  time.monotonic() - t)


def check_ruff() -> Result:
    # ruff is often a standalone binary (pipx, uv, a system package) rather
    # than a module of this Python, so prefer whichever exists.
    lint = ["check", "maya", "tests", "--select", "F,E9,B"]
    if importlib.util.find_spec("ruff") is not None:
        cmd = [sys.executable, "-m", "ruff", *lint]
    elif (exe := shutil.which("ruff")) is not None:
        cmd = [exe, *lint]
    else:
        return Result("lint (ruff)", False, False, "ruff not installed: pip install ruff")
    t = time.monotonic()
    p = subprocess.run(cmd, cwd=REPO, env=safe_env(), timeout=300, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return Result("lint (ruff)", p.returncode == 0, False,
                  "clean" if p.returncode == 0 else _tail(p.stdout + p.stderr),
                  time.monotonic() - t)


def _maya_in_tempdir(name: str, extra: dict[str, str], must_contain: list[str],
                     timeout: float = 300) -> Result:
    t = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="maya-selfcheck-") as tmp:
        try:
            p = _run(["-m", "maya"], Path(tmp), safe_env(extra), timeout)
        except subprocess.TimeoutExpired:
            return Result(name, False, True, f"timed out after {timeout:.0f}s",
                          time.monotonic() - t)
        log = p.stdout + p.stderr
        missing = [s for s in must_contain if s not in log]
        ok = p.returncode == 0 and not missing
        detail = ("ok" if ok else
                  f"exit {p.returncode}; missing {missing}\n" + _tail(log, 12))
    return Result(name, ok, True, detail, time.monotonic() - t)


def check_sim_run() -> Result:
    return _maya_in_tempdir("sim run, 200 candles", {"MAYA_MAX_CANDLES": "200"},
                            ["Candles processed : 200"])


def check_scenario() -> Result:
    # The scripted liquidity sweep must open and close one paper trade, which
    # exercises signal -> strategy -> risk -> execution -> journal end to end.
    return _maya_in_tempdir("scripted demo trade, every layer",
                            {"MAYA_SCENARIO": "true", "MAYA_MAX_CANDLES": "0"},
                            ["[PAPER] OPEN", "Trade closed:"])


def check_research_cli() -> Result:
    p = _run(["-m", "maya.research", "list"], REPO, safe_env(), 120)
    n = sum(1 for ln in p.stdout.splitlines() if ln.strip())
    return Result("research harness lists hypotheses", p.returncode == 0 and n > 0, True,
                  f"{n} declared" if p.returncode == 0 else _tail(p.stdout + p.stderr))


def run_all(quick: bool = False) -> list[Result]:
    results = [check_python(), *check_packages(), check_dotenv()]
    if not all(r.ok for r in results if r.required):
        return results          # the runs below cannot work without these
    if not quick:
        results.append(check_tests())
    results += [check_ruff(), check_sim_run(), check_scenario(), check_research_cli()]
    return results


def render(results: list[Result]) -> str:
    lines = []
    for r in results:
        secs = f" ({r.seconds:.0f}s)" if r.seconds >= 1 else ""
        first, *rest = r.detail.splitlines() or [""]
        lines.append(f"[{r.label:<4}] {r.name}{secs}: {first}")
        lines.extend(rest)
    failed = [r for r in results if r.required and not r.ok]
    warned = [r for r in results if not r.required and not r.ok]
    lines.append("")
    lines.append("READY: every required check passed." if not failed else
                 f"NOT READY: {len(failed)} required check(s) failed.")
    if warned:
        lines.append(f"{len(warned)} warning(s): optional features or settings to look at.")
    lines.append("This checks the software, not the strategy: no setup has passed "
                 "research and holdout (README, Results).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m maya.selfcheck",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--quick", action="store_true", help="skip the test suite")
    a = ap.parse_args(argv)
    print(f"Maya self-check in {REPO}\n", flush=True)
    results = run_all(quick=a.quick)
    print(render(results))
    return 0 if all(r.ok for r in results if r.required) else 1


if __name__ == "__main__":
    raise SystemExit(main())
