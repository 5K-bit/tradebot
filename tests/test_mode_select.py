"""
The startup mode prompt.

The property that matters most is the last one here: no sequence of answers at
the prompt can put real money at risk unless config.yaml already allowed it. The
rest of the file is the ordinary behaviour around that.
"""
import copy
import io

import pytest

import config_schema as cs
import mode_select as ms


def safety(**kw):
    """A config holding only what mode_select reads."""
    block = {"default_mode": "ASK", "live_trading_enabled": False,
             "require_demo_account": True}
    block.update(kw)
    return {"safety": block}


def answers(*lines):
    return io.StringIO("".join(line + "\n" for line in lines))


@pytest.fixture
def full(config):
    """
    The real config fixture with a cautious safety block, for the tests that go
    through normalise() and so need a whole valid config, not just safety.
    """
    def build(**kw):
        cfg = copy.deepcopy(config)
        cfg["safety"] = safety(**kw)["safety"]
        return cfg
    return build


# --- what the file permits --------------------------------------------------

def test_a_cautious_config_does_not_permit_real_money():
    assert not ms.file_allows_real_money(safety())


@pytest.mark.parametrize("kw", [
    {"live_trading_enabled": True},                      # guard still on
    {"require_demo_account": False},                     # switch still off
])
def test_one_switch_alone_does_not_permit_real_money(kw):
    assert not ms.file_allows_real_money(safety(**kw))


def test_both_switches_permit_real_money():
    assert ms.file_allows_real_money(
        safety(live_trading_enabled=True, require_demo_account=False))


def test_an_empty_config_permits_nothing():
    """A config with no safety block at all must not read as permissive."""
    assert not ms.file_allows_real_money({})
    assert ms.available({}) == [ms.PAPER, ms.DEMO]


# --- the menu ---------------------------------------------------------------

def test_paper_and_demo_are_always_offered():
    assert ms.available(safety()) == [ms.PAPER, ms.DEMO]


def test_live_is_offered_only_when_the_file_permits_it():
    permissive = safety(live_trading_enabled=True, require_demo_account=False)
    assert ms.available(permissive) == [ms.PAPER, ms.DEMO, ms.LIVE]


def test_the_menu_says_why_live_is_missing():
    out = io.StringIO()
    ms.ask(safety(), answers(""), out)
    shown = out.getvalue()
    assert "LIVE is not on this menu" in shown
    # And says which switches to change, so the answer is not a hunt.
    assert "live_trading_enabled" in shown
    assert "require_demo_account" in shown


# --- answering it -----------------------------------------------------------

def test_enter_means_paper():
    """The reflex answer has to be the harmless one."""
    assert ms.ask(safety(), answers(""), io.StringIO()) == ms.PAPER


@pytest.mark.parametrize("reply,expected", [
    ("1", ms.PAPER), ("2", ms.DEMO),
    ("paper", ms.PAPER), ("demo", ms.DEMO), ("DEMO", ms.DEMO),
])
def test_a_number_or_a_name_both_work(reply, expected):
    assert ms.ask(safety(), answers(reply), io.StringIO()) == expected


def test_a_bad_answer_is_retried_not_guessed():
    out = io.StringIO()
    assert ms.ask(safety(), answers("yes please", "2"), out) == ms.DEMO
    assert "not one of them" in out.getvalue()


def test_giving_up_raises_rather_than_defaulting():
    """Three bad answers must not quietly become PAPER, or anything else."""
    with pytest.raises(ms.ModeError, match="attempts"):
        ms.ask(safety(), answers("x", "y", "z"), io.StringIO())


def test_an_out_of_range_number_is_not_accepted():
    """3 is LIVE on a permissive config and nothing on a cautious one."""
    with pytest.raises(ms.ModeError):
        ms.ask(safety(), answers("3", "3", "3"), io.StringIO())


# --- choosing LIVE ----------------------------------------------------------

def permissive():
    return safety(live_trading_enabled=True, require_demo_account=False)


def test_live_needs_the_word_typed_in_full():
    out = io.StringIO()
    assert ms.ask(permissive(), answers("3", "LIVE"), out) == ms.LIVE
    assert "REAL MONEY" in out.getvalue()


@pytest.mark.parametrize("confirmation", ["", "y", "yes", "live", "Live"])
def test_anything_but_the_word_cancels(confirmation):
    """Including a lowercase 'live' - this is the one place to be strict."""
    with pytest.raises(ms.ModeError, match="not confirmed"):
        ms.ask(permissive(), answers("3", confirmation), io.StringIO())


# --- how a choice reaches the engine ----------------------------------------

def test_paper_sends_nothing(full):
    norm = cs.normalise(ms.apply_choice(full(), ms.PAPER))
    assert cs.effective_mode(norm) != cs.MODE_LIVE


def test_demo_sends_orders_but_keeps_the_guard_on(full):
    norm = cs.normalise(ms.apply_choice(full(), ms.DEMO))
    assert cs.effective_mode(norm) == cs.MODE_LIVE     # orders are really sent
    assert norm.require_demo is True                   # but only to a demo
    assert cs.describe_mode(norm).startswith("DEMO")


def test_demo_still_refuses_a_real_account(full):
    """The guard is not decoration: picking DEMO must abort on a real account."""
    norm = cs.normalise(ms.apply_choice(full(), ms.DEMO))
    with pytest.raises(cs.ConfigError, match="require_demo_account"):
        cs.check_account(norm, is_live_account=True)


def test_live_turns_the_guard_off_and_says_so(full):
    norm = cs.normalise(ms.apply_choice(
        full(live_trading_enabled=True, require_demo_account=False), ms.LIVE))
    assert cs.effective_mode(norm) == cs.MODE_LIVE
    assert norm.require_demo is False
    assert "REAL MONEY" in cs.describe_mode(norm)


def test_an_unknown_choice_is_refused():
    with pytest.raises(ms.ModeError, match="unknown mode"):
        ms.apply_choice(safety(), "YOLO")


# --- resolve ----------------------------------------------------------------

def test_an_explicit_mode_skips_the_prompt(full):
    stdin = answers()          # nothing to read; asking would raise
    cfg = ms.resolve(full(), requested="demo", stdin=stdin)
    assert cs.effective_mode(cs.normalise(cfg)) == cs.MODE_LIVE


def test_a_fixed_default_mode_is_left_alone():
    """Every config written before the prompt existed must behave as it did."""
    cfg = safety(default_mode="PAPER")
    assert ms.resolve(dict(cfg), stdin=answers()) == cfg


def test_ask_without_a_terminal_refuses_instead_of_hanging():
    """
    input() on a pipe or a service blocks for ever, and a bot wedged at a prompt
    looks exactly like one that is running.
    """
    with pytest.raises(ms.ModeError, match="no terminal"):
        ms.resolve(safety(), stdin=answers("2"), interactive=False)


def test_the_refusal_names_the_way_out():
    with pytest.raises(ms.ModeError, match=r"--mode"):
        ms.resolve(safety(), stdin=answers(), interactive=False)


def test_resolve_prompts_when_asked_to(full):
    cfg = ms.resolve(full(), stdin=answers("2"), out=io.StringIO(),
                     interactive=True)
    assert cs.effective_mode(cs.normalise(cfg)) == cs.MODE_LIVE


# --- the invariant ----------------------------------------------------------

def test_no_answer_can_reach_real_money_unless_the_file_allows_it(full):
    """
    The whole basis for letting a prompt decide this. Real money needs a
    deliberate edit to config.yaml; a menu is too easy to mis-click.
    """
    for reply in ("", "1", "2", "3", "paper", "demo", "live", "LIVE"):
        cfg = full()
        try:
            chosen = ms.ask(cfg, answers(reply, "LIVE", "LIVE"), io.StringIO())
        except ms.ModeError:
            continue                      # refused outright, which is fine
        norm = cs.normalise(ms.apply_choice(cfg, chosen))
        if cs.effective_mode(norm) == cs.MODE_LIVE:
            # Orders may be sent, but the guard must still stand between them
            # and a real account.
            assert norm.require_demo is True, f"{reply!r} reached real money"


def test_live_cannot_be_forced_through_the_command_line_either():
    """--mode live is not a way around the file, or the prompt would be theatre."""
    with pytest.raises(ms.ModeError, match="live_trading_enabled"):
        ms.resolve(safety(), requested="live")


def test_demo_forces_the_guard_back_on_over_a_permissive_file(full):
    """
    The case where DEMO's guard actually earns its keep, and the one the other
    tests missed: a file configured for real money, where the operator picks
    DEMO for tonight.

    If DEMO merely inherited the file's settings here, choosing it would send
    real orders to a REAL account - the exact mistake the whole mode prompt
    exists to prevent. It has to override, not inherit.
    """
    cfg = full(live_trading_enabled=True, require_demo_account=False)
    assert ms.file_allows_real_money(cfg)          # the file does permit it

    norm = cs.normalise(ms.apply_choice(cfg, ms.DEMO))

    assert cs.effective_mode(norm) == cs.MODE_LIVE  # orders are still sent
    assert norm.require_demo is True                # but only to a demo account
    assert cs.describe_mode(norm).startswith("DEMO")
    with pytest.raises(cs.ConfigError, match="require_demo_account"):
        cs.check_account(norm, is_live_account=True)


def test_paper_over_a_permissive_file_still_sends_nothing(full):
    """The same inheritance trap, one rung safer down the menu."""
    cfg = full(live_trading_enabled=True, require_demo_account=False)
    norm = cs.normalise(ms.apply_choice(cfg, ms.PAPER))
    assert cs.effective_mode(norm) != cs.MODE_LIVE
