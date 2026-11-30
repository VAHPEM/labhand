"""beacon's real defaults make no model calls (Ve, 2026-11-15): with a key in the environment and a transport
that would answer, a stall goes to the human (the orchestrator) instead of the lighthouse, a branch keeps the
worker's order, and the budgets are 0."""
import pytest

from beacon import decider
from beacon.ledger import DEFAULT_CONFIG

pytestmark = pytest.mark.real_defaults
BUDGETS = ("max_lighthouse_calls", "max_decider_calls", "max_classifier_calls", "max_followup_calls")


def test_every_model_budget_defaults_to_zero():
    assert {k: DEFAULT_CONFIG[k] for k in BUDGETS} == {k: 0 for k in BUDGETS}


def test_a_new_run_has_no_model_budget(make_run):
    cfg = make_run().config()
    assert all(int(cfg[k]) == 0 for k in BUDGETS)


def test_the_decider_makes_no_call_by_default(make_run):
    called = []

    def transport(*a, **k):
        called.append(1)
        raise AssertionError("a model call was made")
    L = make_run()
    s = L.add_node("P1", "a hypothesis to test")
    r = L.ask("approach_choice", "static or dynamic first?", node_id=s,
              options=["read it statically", "trace it with Frida"])
    res = decider.decide(L, s, "static or dynamic first?", r["created"], transport=transport, key="sk-test-not-used")
    assert not called and res["status"] == "budget"


# Experiment mode (beacon/EXPERIMENT.md): no model call either, with every budget 0, and none at a stall even with
# every model budget > 0 (a stall stops the run for the orchestrator; follow-up lists are not read).
def _trap_model_calls(monkeypatch):
    import urllib.request

    from beacon import lighthouse
    called = []

    def trap(*a, **k):
        called.append(1)
        raise AssertionError("a model call was made")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-used")
    monkeypatch.setattr(lighthouse, "http_transport", trap)
    monkeypatch.setattr(urllib.request, "urlopen", trap)
    return called


@pytest.mark.parametrize("budgets", [0, 5])
def test_experiment_mode_makes_no_model_call_at_a_stall(make_run, monkeypatch, budgets):
    from beacon import hooks
    called = _trap_model_calls(monkeypatch)
    L = make_run(experiment_mode=True, k_stall=2, k_idle=2, **{k: budgets for k in BUDGETS})
    L.start(L.add_node("P1", "a running approach"))
    text = "Still missing:\n- not tested on the second dataset\n- not enough evidence for X\n"
    texts = [text + "Measured round one.", text + "Which dataset is the reference one?"]   # the stall stop asks
    outs = [hooks.stop(L.dir, {"session_id": "s1", "last_assistant_message": t}) for t in texts]
    assert outs[0]["decision"] == "block"
    assert "stalled" in outs[1].get("systemMessage", "") and outs[1].get("decision") != "block"
    assert not called
