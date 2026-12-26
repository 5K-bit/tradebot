"""
mode_select.py - choose PAPER, DEMO or LIVE when the bot starts.

config.yaml can name a fixed mode, but running the same file against a demo one
night and real money the next meant editing it each time, and an edit is easy to
forget in the direction that costs money. Setting

    safety:
      default_mode: ASK

makes the bot ask instead, offering three words that mean what an operator
thinks they mean:

    PAPER   decisions are made and logged; nothing is sent anywhere
    DEMO    real orders, real fills, real spreads, fake money
    LIVE    real orders, real money

The rule this module keeps, and the reason it can be trusted with the question:

    the menu can move toward safety but never away from it.

PAPER and DEMO are always on offer, because neither can lose anything: DEMO
forces safety.require_demo_account true, so a terminal sitting on a real account
aborts the run instead of trading it. LIVE is offered only when config.yaml
already permits real money. Putting real money at risk therefore still takes a
deliberate edit to a file, which is not something anyone does by mistake at the
end of a long evening, and the menu cannot grant it.
"""
PAPER, DEMO, LIVE = "PAPER", "DEMO", "LIVE"
CHOICES = (PAPER, DEMO, LIVE)

DESCRIPTIONS = {
    PAPER: "decisions logged, nothing sent to the broker",
    DEMO: "real orders to the DEMO account: real fills, fake money",
    LIVE: "real orders with REAL MONEY",
}

# How each choice lands in the config the engine reads. PAPER leaves the two
# live switches alone, since default_mode alone already stops every send.
OVERRIDES = {
    PAPER: {"default_mode": "PAPER"},
    DEMO: {"default_mode": "LIVE", "live_trading_enabled": True,
           "require_demo_account": True},
    LIVE: {"default_mode": "LIVE", "live_trading_enabled": True,
           "require_demo_account": False},
}

ASK = "ASK"


class ModeError(ValueError):
    """Raised when a mode cannot be honoured, rather than quietly downgraded."""


def _safety(cfg: dict) -> dict:
    return cfg.get("safety") or {}


def file_allows_real_money(cfg: dict) -> bool:
    """
    Whether config.yaml, as written, already permits real-money orders.

    Both switches, because that is what the engine itself requires: LIVE without
    live_trading_enabled degrades to PAPER, and require_demo_account true aborts
    the run on a real account however the mode is set.
    """
    safety = _safety(cfg)
    return (bool(safety.get("live_trading_enabled", False))
            and not bool(safety.get("require_demo_account", True)))


def available(cfg: dict) -> list:
    """The choices this config permits, safest first."""
    allowed = [PAPER, DEMO]
    if file_allows_real_money(cfg):
        allowed.append(LIVE)
    return allowed


def wants_prompt(cfg: dict) -> bool:
    return str(_safety(cfg).get("default_mode", "")).upper() == ASK


def apply_choice(cfg: dict, choice: str) -> dict:
    """
    Return cfg with the chosen mode written into its safety block.

    Mutates and returns the same dict: the caller hands this straight to
    validate_config, and a copy would only invite the two drifting apart.
    """
    choice = choice.upper()
    if choice not in CHOICES:
        raise ModeError(f"unknown mode {choice!r}; expected one of {CHOICES}")
    if choice == LIVE and not file_allows_real_money(cfg):
        raise ModeError(
            "LIVE needs config.yaml to permit real money first: set "
            "safety.live_trading_enabled true and safety.require_demo_account "
            "false. Refusing to grant it from a prompt, because a menu is too "
            "easy to mis-click for something this expensive.")
    cfg.setdefault("safety", {}).update(OVERRIDES[choice])
    return cfg


def _render(cfg: dict, out) -> list:
    options = available(cfg)
    out.write("\nHow should this run trade?\n\n")
    for index, name in enumerate(options, 1):
        marker = " (default)" if name == PAPER else ""
        out.write(f"  {index}) {name:<5} - {DESCRIPTIONS[name]}{marker}\n")
    if LIVE not in options:
        out.write("\n  LIVE is not on this menu because config.yaml does not "
                  "permit real money.\n"
                  "  To allow it, set safety.live_trading_enabled true and\n"
                  "  safety.require_demo_account false.\n")
    out.write(f"\nChoose 1-{len(options)}, or press Enter for PAPER: ")
    out.flush()
    return options


def ask(cfg: dict, stdin, out, attempts: int = 3) -> str:
    """
    Ask which mode to run, and return the chosen name.

    Enter means PAPER, so the reflex answer is the harmless one. LIVE asks for
    the word to be typed in full: by then the operator has chosen real money
    twice, once in the file and once here.
    """
    options = _render(cfg, out)
    for remaining in range(attempts - 1, -1, -1):
        raw = (stdin.readline() or "").strip()
        if raw == "":
            out.write("PAPER it is.\n")
            return PAPER
        chosen = None
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            chosen = options[int(raw) - 1]
        elif raw.upper() in options:
            chosen = raw.upper()
        if chosen is None:
            if remaining:
                out.write(f"  {raw!r} is not one of them. Try again: ")
                out.flush()
                continue
            raise ModeError(f"no valid mode chosen after {attempts} attempts")
        if chosen == LIVE:
            out.write("\nThis sends orders with REAL MONEY.\n"
                      "Type LIVE to confirm, anything else to cancel: ")
            out.flush()
            if (stdin.readline() or "").strip() != LIVE:
                out.write("Cancelled. Nothing was started.\n")
                raise ModeError("LIVE was not confirmed")
        return chosen
    raise ModeError("no mode chosen")


def resolve(cfg: dict, requested=None, stdin=None, out=None,
            interactive=None) -> dict:
    """
    Settle the mode before the engine sees the config.

    Order matters: an explicit --mode wins over the file, and the file's own
    fixed mode is left untouched unless it says ASK. That keeps every existing
    config running exactly as it did.
    """
    if requested:
        return apply_choice(cfg, requested)
    if not wants_prompt(cfg):
        return cfg

    if interactive is None:
        interactive = bool(stdin is not None and getattr(stdin, "isatty", bool)())
    if not interactive:
        # input() on a pipe or a service would block for ever, and a trading bot
        # wedged at a prompt looks exactly like one that is running.
        raise ModeError(
            "safety.default_mode is ASK but there is no terminal to ask. "
            "Pass --mode paper|demo|live, or set a fixed default_mode.")
    return apply_choice(cfg, ask(cfg, stdin, out))
