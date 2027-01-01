"""Questions, offers and talks of AI leaders: what a leader says, every answer, and no answer.

Needs a game where you have met an AI leader and are at peace with them, and that was started
with CIV_LLM_TEST=1, so that the leaders can be made to speak. Other games skip these tests.
Any such game works:

    python -m pytest dlltest/test_leaders.py --any-game -v

The tests quarrel with the leaders and end in war, so load the save again before the next run.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dlltest.test_turns import force_end_turn, request_end_of_turn
from dlltest.transport import TransportError

pytestmark = pytest.mark.smoke

ENUMS = Path(__file__).resolve().parents[2] / "Community-Patch-DLL" / "CvGameCoreDLLUtil" / "include" / "CvEnums.h"


def statement(name: str) -> int:
    """The number of a DiploStatementTypes value."""
    text = ENUMS.read_text(encoding="latin-1")
    body = text[text.index("DIPLO_STATEMENT_REQUEST_PEACE"):]
    return re.findall(r"^\s*(DIPLO_STATEMENT_\w+)", body[: body.index("}")], re.MULTILINE).index(f"DIPLO_STATEMENT_{name}")


def civilizations(call) -> list[dict]:
    return [c for c in call("get_diplomacy", "get_diplomacy_result")["civilizations"] if not c["at_war"]]


@pytest.fixture
def leader(call) -> int:
    met = civilizations(call)
    if not met:
        pytest.skip("no AI leader that you have met and are at peace with")
    return met[0]["player_id"]


@pytest.fixture
def third(call, leader) -> int:
    """A civilization that both you and the leader know."""
    about = next(c for c in civilizations(call) if c["player_id"] == leader).get("ask_opinion_about")
    if not about:
        pytest.skip("no third civilization that you both know")
    return about[0]


@pytest.fixture
def make_say(dll, call, leader):
    """Make the leader say something, and return the event that reaches the player."""

    def _say(name: str, about: int = -1) -> dict:
        drain(dll)
        reply = call(
            "test_leader_statement", "test_leader_statement_result",
            player_id=leader, statement=statement(name), about_player_id=about,
        )
        if not reply["success"] and reply["error"]["code"] == "TEST_ONLY":
            pytest.skip("start the game with CIV_LLM_TEST=1")
        assert reply["success"], reply
        return spoken(dll, leader)

    return _say


def drain(dll) -> None:
    while True:
        try:
            dll.next_event(types=("diplomatic_message", "diplomatic_expired"), timeout=0.2)
        except TransportError:
            return


def spoken(dll, leader: int) -> dict:
    while True:
        event = dll.next_event(types=("diplomatic_message",), timeout=5)
        if event["player"] == leader:
            return event


def answer(call, question: dict, number: int) -> dict:
    return call("answer_leader", "answer_leader_result", question_id=question["question_id"], answer=number)


def refused(response: dict, code: str) -> None:
    assert response["success"] is False and response["error"]["code"] == code, response


# --- Refusals. These work on any save. ---------------------------------------


def test_answer_to_no_question_refused(call):
    refused(call("answer_leader", "answer_leader_result", question_id=999999, answer=1), "NO_QUESTION")


def test_talk_to_yourself_refused(call, game):
    refused(call("talk_to_leader", "talk_to_leader_result", player_id=game.player_id, topic="denounce"), "CANNOT_TALK")


def test_leader_statement_needs_a_leader(call, game):
    response = call("test_leader_statement", "test_leader_statement_result", player_id=game.player_id, statement=0)
    assert response["success"] is False and response["error"]["code"] in ("TEST_ONLY", "INVALID_PARAMS")


def test_unknown_topic_refused(call, leader):
    refused(call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic="weather"), "INVALID_PARAMS")


# --- Questions ---------------------------------------------------------------

# (statement, number of answers). Each answer is given once, to a new question.
QUESTIONS = [
    ("EXPANSION_WARNING", 2),
    ("PLOT_BUYING_WARNING", 2),
    ("ATTACKED_PROTECTED_CITY_STATE", 2),  # about a city-state
    ("BULLIED_PROTECTED_CITY_STATE", 2),
    ("CAUGHT_YOUR_SPY", 2),
    ("KILLED_YOUR_SPY", 2),
    ("KILLED_MY_SPY", 2),
    ("STOP_CONVERSIONS", 2),
    ("STOP_DIGGING", 2),
]


def check_question(question: dict, count: int) -> None:
    assert [a["answer"] for a in question["answers"]] == list(range(1, count + 1)), question
    assert not [a for a in question["answers"] if "TXT_KEY" in a["text"] + a.get("note", "")], question
    assert question["no_answer"]


@pytest.mark.parametrize("name,count", QUESTIONS)
def test_every_answer_gets_a_reaction(dll, call, leader, make_say, name, count):
    about = -1
    if name.endswith("PROTECTED_CITY_STATE"):
        city_states = call("get_diplomacy", "get_diplomacy_result")["city_states"]
        if not city_states:
            pytest.skip("no city-state that you have met")
        about = city_states[0]["player_id"]
    for number in range(1, count + 1):
        question = make_say(name, about)
        check_question(question, count)
        refused(answer(call, question, count + 1), "INVALID_PARAMS")
        assert answer(call, question, number)["success"]
        assert spoken(dll, leader)["message"]  # the leader's reaction
        refused(answer(call, question, number), "NO_QUESTION")


def test_two_questions_at_once(dll, call, leader, make_say):
    first, second = make_say("STOP_DIGGING"), make_say("STOP_CONVERSIONS")
    assert answer(call, first, 1)["success"]
    assert answer(call, second, 2)["success"]


def test_remark_can_be_left_alone(call, make_say):
    remark = make_say("INSULT")
    check_question(remark, 2)
    assert remark["no_answer"] == "the same as answer 1"
    assert answer(call, remark, 1)["success"]


@pytest.mark.parametrize("name", ["WE_ATTACKED_YOUR_MINOR", "WE_BULLIED_YOUR_MINOR"])
def test_attack_on_your_city_state(dll, call, leader, make_say, name):
    city_states = call("get_diplomacy", "get_diplomacy_result")["city_states"]
    protected = [s["player_id"] for s in city_states if s["you_protect_it"]]
    if not protected:
        for s in city_states:
            if any(a["action"] == "pledge_protection" for a in s["actions"]):
                assert call("city_state_action", "city_state_action_result", player_id=s["player_id"], action="pledge_protection")["success"]
                protected = [s["player_id"]]
                break
        else:
            pytest.skip("no city-state that you can protect")
    question = make_say(name, protected[0])
    check_question(question, 2)
    assert answer(call, question, 1)["success"]  # forgiven, which ends the protection
    assert spoken(dll, leader)["message"]


# --- Offers ------------------------------------------------------------------


def respond(call, leader: int, accept: bool) -> dict:
    return call("trade_respond", "trade_respond_result", ai_player_id=leader, accept=accept)


@pytest.mark.parametrize("name", ["LUXURY_TRADE", "GENEROUS_OFFER"])
def test_offer_accepted(call, leader, make_say, name):
    gold = call("get_player_status", "player_status_result")["gold"]["current_times100"]
    offer = make_say(name)
    assert [i["text"] for i in offer["deal"]["items"]] == ["1 gold"] and offer["no_answer"]
    assert respond(call, leader, True)["success"]
    assert call("get_player_status", "player_status_result")["gold"]["current_times100"] == gold + 100
    assert respond(call, leader, True)["success"] is False


def test_refused_request_gets_a_reaction(dll, call, leader, make_say):
    assert make_say("REQUEST")["no_answer"] == "counts as a refusal"
    assert respond(call, leader, False)["success"]
    assert spoken(dll, leader)["message"]


# --- Talks -------------------------------------------------------------------


@pytest.mark.parametrize("topic", ["stop_settling", "stop_spying", "stop_converting", "stop_digging", "friendship"])
def test_talk(dll, call, leader, topic):
    topics = next(c for c in civilizations(call) if c["player_id"] == leader)["topics"]
    drain(dll)
    response = call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic=topic)
    if topic not in topics:
        refused(response, "TOPIC_NOT_AVAILABLE")
        return
    assert response["success"], response
    assert spoken(dll, leader)["message"]


def test_ask_opinion(dll, call, leader, third):
    refused(call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic="ask_opinion"), "INVALID_PARAMS")
    drain(dll)
    assert call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic="ask_opinion", about_player_id=third)["success"]
    assert spoken(dll, leader)["message"]


# --- No answer ---------------------------------------------------------------


def test_unanswered_question_and_request_expire(dll, call, leader, make_say):
    question = make_say("STOP_DIGGING")
    make_say("REQUEST")
    force_end_turn(dll, call)
    if leader not in [c["player_id"] for c in civilizations(call)]:
        pytest.skip("the leader declared war meanwhile")
    drain(dll)
    request_end_of_turn(dll, call)
    expired = {}
    while len(expired) < 2:
        event = dll.next_event(types=("diplomatic_expired",), timeout=120)
        if event["player"] == leader:
            expired[event["what"]] = event["effect"]
    assert "refused nothing" in expired["question"]
    assert "counts as a refusal" in expired["request"]
    refused(answer(call, question, 1), "NO_QUESTION")
    assert respond(call, leader, True)["success"] is False


# --- Friendship, denouncing and war. The order matters: each changes the relations. --------


def relation(call, leader: int) -> dict:
    return next(c for c in call("get_diplomacy", "get_diplomacy_result")["civilizations"] if c["player_id"] == leader)


def test_friendship_declined_then_accepted(dll, call, leader, make_say):
    if relation(call, leader)["declared_friendship"]:
        pytest.skip("already friends")
    for number, friends in ((2, False), (1, True)):
        question = make_say("WORK_WITH_US")
        check_question(question, 2)
        assert answer(call, question, number)["success"]
        assert relation(call, leader)["declared_friendship"] is friends


def test_joint_war_declined_and_reported(dll, call, leader, third, make_say):
    for number in (1, 2, 3):
        question = make_say("COOP_WAR_REQUEST", third)
        check_question(question, 4)
        assert answer(call, question, number)["success"]
        assert spoken(dll, leader)["message"]
    assert not relation(call, third)["at_war"]


def test_request_to_denounce(dll, call, leader, third, make_say):
    question = make_say("REQUEST_FRIEND_DENOUNCE", third)
    check_question(question, 2)
    assert answer(call, question, 1)["success"]
    assert relation(call, third)["you_denounced_them"]


def test_joint_war_accepted(dll, call, leader, third, make_say):
    if not relation(call, third)["can_declare_war"]:
        pytest.skip("war on the third civilization is not possible")
    question = make_say("COOP_WAR_REQUEST", third)
    assert answer(call, question, 4)["success"]
    assert relation(call, third)["at_war"]


def test_end_friendship_and_denounce(dll, call, leader):
    for topic in ("end_friendship", "denounce"):
        if topic in relation(call, leader)["topics"]:
            drain(dll)
            assert call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic=topic)["success"]
            assert spoken(dll, leader)["message"]
    assert not relation(call, leader)["declared_friendship"]


def test_refused_demand(dll, call, leader, make_say):
    make_say("DEMAND")
    assert respond(call, leader, False)["success"]
    assert spoken(dll, leader)["message"]  # "so be it", or a declaration of war


def test_threat_declares_war_and_peace_is_refused_at_once(dll, call, leader, make_say):
    question = make_say("AGGRESSIVE_MILITARY_WARNING")
    check_question(question, 2)
    possible = relation(call, leader)["can_declare_war"]
    assert answer(call, question, 2)["success"]
    now = relation(call, leader)
    assert now["at_war"] is possible
    if "peace" in now["topics"]:
        drain(dll)
        assert call("talk_to_leader", "talk_to_leader_result", player_id=leader, topic="peace")["success"]
        assert spoken(dll, leader)["message"]
