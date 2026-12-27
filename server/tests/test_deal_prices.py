from unittest.mock import AsyncMock

import pytest

from gothic_ai.contracts import Give
from gothic_ai.deal_items import appraise_deal, trade_names
from gothic_ai.deals import Debt
from gothic_ai.game import GameLink
from gothic_ai.gamedata.item_labels import english_item_labels
from gothic_ai.llm import Message, ToolCall, ToolResult
from gothic_ai.llm.fake import FakeBackend, FakeStep
from gothic_ai.memory import MemoryStore
from gothic_ai.parley import Parley
from gothic_ai.perception import Sight
from gothic_ai.protocol import GroundItem
from tests.fake_game import FakeGame, connected
from tests.test_deals import GOLD, POTION, XARDAS, _setup, _shown
from tests.test_dialogue import _until

SWORD = "ITMW_EXPENSIVE_SWORD"


def _item(item: str, count: int = 1) -> dict:
    return {"item": item, "count": count}


def test_installed_catalogue_matches_spoken_names_but_skips_ambiguous_names(monkeypatch, tmp_path):
    import json
    from contextlib import nullcontext
    from types import SimpleNamespace

    from gothic_ai.gamedata import base

    monkeypatch.setenv("GAME_LANG", "en")
    monkeypatch.setenv("GOTHIC_AI_DATA", str(tmp_path))
    monkeypatch.setattr(base, "resolve", lambda _: nullcontext(SimpleNamespace(path=tmp_path)))
    (tmp_path / "data").mkdir()
    (tmp_path / "data/items.json").write_text(json.dumps({"items": [
        {"id": "base_gothic:itpl_01", "name": "Fireweed"},
        {"id": "base_gothic:itpl_02", "name": "Healing Herb"},
        {"id": "base_gothic:itmw_03", "name": "Sword", "description": "Long Sword"},
        {"id": "base_gothic:itmw_04", "name": "Sword", "description": "Short Sword"},
    ]}))
    names = trade_names(english_item_labels(tmp_path))
    assert names["fireweed"] == "ITPL_01" and names["healingherb"] == "ITPL_02"
    assert names["longsword"] == "ITMW_03" and names["shortsword"] == "ITMW_04"
    assert not names.get("sword") and not names.get("gold")


async def test_catalogue_hints_are_shared_without_revealing_who_has_the_goods():
    fake = FakeGame()
    link_cm, _, _, deals = await _setup(fake, FakeBackend(), MemoryStore(":memory:"))
    try:
        deals.item_labels = {"ITPL_A": "Fireweed", "ITMI_B": "Magic Ore", "ITFO_C": "Milk"}
        deals.trade_names = trade_names(deals.item_labels)
        for npc in (XARDAS, "BAU_950_LOBART"):
            assert deals.question_context(npc, "Where is the monastery?") is None
            assert deals.question_context(npc, "Is milk safe to drink?") is None
            hint = deals.question_context(npc, "Will you buy Fire Weed and Magic Ore?")
            assert "ITPL_A" in hint and "ITMI_B" in hint and "ITFO_C" not in hint
            assert "ownership unknown" in hint
    finally:
        await link_cm.__aexit__(None, None, None)


async def test_npc_cannot_pick_up_a_named_sale_item_before_appraisal():
    milk = "ITFO_MILK"
    take = ToolCall("take_item", {"item": milk}, "take")
    llm = FakeBackend(script=[FakeStep("", [take]), FakeStep("Keep it.")], delay=0)
    llm.name = "local"
    fake = FakeGame()
    link_cm, dialogue, _, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        deals.item_labels = {milk: "Milk"}
        deals.trade_names = trade_names(deals.item_labels)
        ground = {milk: GroundItem(item=milk, name="Milk")}
        dialogue.sight = lambda *_: Sight("Tower", "Hero", "", things=ground)
        await dialogue.say_as_player(XARDAS, "How much will you pay for this milk?")
        result = next(t for t in llm.calls[-1][1] if isinstance(t, ToolResult) and t.call_id == "take")
        assert result.output.startswith("Rejected:") and not fake.acts
        assert milk in dialogue.conversations[XARDAS].trade_goods
        proposal = next(t for t in llm.sent_tools[0] if t.name == "propose_deal")
        assert proposal.parameters["properties"].keys() == {"npc_gives", "hero_gives"}
    finally:
        await link_cm.__aexit__(None, None, None)


async def test_local_barter_rejects_stray_terms_but_keeps_contracts_for_other_turns():
    price = {"hero_gives": [_item(POTION)], "npc_gives": [_item(GOLD, 8)]}
    bad = ToolCall("propose_deal", {**price, "lead": "</parameter>"}, "bad")
    llm = FakeBackend(script=[
        FakeStep("", [bad]),
        FakeStep("Eight gold.", [ToolCall("propose_deal", price, "offer")]),
        FakeStep("Where do you want to go?"),
    ], delay=0)
    llm.name = "local"
    fake = FakeGame()
    link_cm, dialogue, _, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        fake.item_sell_prices[POTION] = 8
        fake.hero_items[POTION] = 1
        deals.item_labels = {POTION: "Potion"}
        deals.trade_names = trade_names(deals.item_labels)
        await dialogue.say_as_player(XARDAS, "Will you buy a potion?")
        await _until(lambda: len(_shown(fake)) == 1)
        result = next(t for t in llm.calls[1][1] if isinstance(t, ToolResult) and t.call_id == "bad")
        assert "only include terms" in result.output
        assert deals.open[XARDAS].purchase_gold == 8
        assert fake.hero_items == {POTION: 1} and not fake.acts
        await dialogue.say_as_player(XARDAS, "Could you guide me?")
        proposal = next(t for t in llm.sent_tools[-1] if t.name == "propose_deal")
        assert "lead" in proposal.parameters["properties"]
    finally:
        await link_cm.__aexit__(None, None, None)


@pytest.mark.parametrize("same_batch", [True, False])
async def test_dropped_goods_stay_put_through_appraisal_and_proposal(monkeypatch, same_batch):
    monkeypatch.setenv("GAME_LANG", "en")
    root = "ITPL_STRENGTH_HERB_01"
    quote = ToolCall("appraise_deal", {"hero_gives": [_item(root)], "npc_gives": []}, "quote")
    take = ToolCall("take_item", {"item": root}, "take")
    price = {"hero_gives": [_item(root)], "npc_gives": [_item(GOLD, 75)]}
    markup = '<parameter=npc_gives>\n[{"item":"ITMI_GOLD","count":500}]\n</parameter>'
    llm = FakeBackend(script=[
        FakeStep("", [take, quote] if same_batch else [quote]),
        FakeStep(markup, [] if same_batch else [take]),
        *([] if same_batch else [FakeStep(markup)]),
        FakeStep("Seventy-five gold.", [ToolCall("propose_deal", price, "offer")]),
    ], delay=0, chunk=1)
    llm.name = "local"
    fake = FakeGame()
    link_cm, dialogue, _, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        fake.symbols[root], fake.item_names[root] = "item", "Dragonroot"
        fake.item_values[root], fake.item_sell_prices[root] = 500, 75
        ground = {root: GroundItem(item=root, name="Dragonroot")}
        dialogue.sight = lambda *_: Sight("Tower", "Hero", "", things=ground)
        await dialogue.say_as_player(XARDAS, "So, what do you think?")
        result = next(t for t in llm.calls[-1][1] if isinstance(t, ToolResult) and t.call_id == "take")
        assert result.output.startswith("Rejected:") and "pick them back up" in result.output
        assert not fake.acts and not fake.hero_items and not deals.open
        assert not any("<parameter" in str(m) for _, messages, _ in llm.calls for m in messages)
        proposal = next(t for t in llm.sent_tools[0] if t.name == "propose_deal")
        assert proposal.parameters["required"] == ["npc_gives", "hero_gives"]
        assert "lead" in proposal.parameters["properties"]
        ground.clear()
        fake.hero_items[root] = 1
        await dialogue.say_as_player(XARDAS, "That works for me.")
        await _until(lambda: len(_shown(fake)) == 1)
        assert fake.said == ["Keep your goods until we settle on a price.", "Seventy-five gold."]
        assert fake.hero_items == {root: 1} and not fake.acts
        offer = deals.open[XARDAS]
        dialogue.event_turn = lambda *a, **kw: None
        await deals.decline(offer.id, offer.version)
        assert not dialogue.conversations[XARDAS].trade_goods
    finally:
        await link_cm.__aexit__(None, None, None)


@pytest.mark.parametrize("stray_truce", [True, False])
async def test_failed_local_job_does_not_confirm_a_reward_in_speech(monkeypatch, stray_truce):
    monkeypatch.setenv("GAME_LANG", "en")
    terms = {"npc_gives": [_item(GOLD, 10)], "hero_gives": []}
    job = {**terms, "task": {"kill": [], "bring": [], "days": 0}}
    if stray_truce:
        job["truce"] = {"hours": 1}
    llm = FakeBackend(delay=0, script=[
        FakeStep("Can you investigate the blockade?", [ToolCall("appraise_deal", terms, "quote")]),
        FakeStep("", [ToolCall("propose_deal", job, "bad")]),
        FakeStep("Ten gold for your trouble."),
    ])
    llm.name = "local"
    fake = FakeGame()
    link_cm, dialogue, chronicle, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        fake.npc_items[XARDAS][GOLD] = 50
        deals.parley = Parley(dialogue.link, dialogue, chronicle)
        dialogue.guild_of = lambda _: 0
        await dialogue.say_as_player(XARDAS, "What can I do for you?")
        await _until(lambda: len(fake.said) >= 2)
        assert len(llm.calls) == 2
        assert "haven't struck a deal" in fake.said[-1]
        assert not _shown(fake) and not deals.open and not chronicle.facts("contract")
        assert "No job or payment agreed" in dialogue.conversations[XARDAS].history[-1].content
        tool = next(t for t in llm.sent_tools[0] if t.name == "propose_deal")
        assert "truce" not in tool.parameters["properties"]
        dialogue.guild_of = lambda _: 9
        assert "truce" in deals.tools(XARDAS)[0].parameters["properties"]
    finally:
        await link_cm.__aexit__(None, None, None)


async def test_local_job_can_be_corrected_before_the_final_step(monkeypatch):
    monkeypatch.setenv("GAME_LANG", "en")
    terms = {"npc_gives": [], "hero_gives": [], "reward": {"npc_gives": [_item(POTION)]}}
    invalid = {**terms, "task": {"kill": [], "bring": []}}
    valid = {**terms, "task": {"kill": [], "bring": [_item(GOLD, 5)]}}
    llm = FakeBackend(delay=0, script=[
        FakeStep("", [ToolCall("propose_deal", invalid, "bad")]),
        FakeStep("Bring me five gold.", [ToolCall("propose_deal", valid, "good")]),
    ])
    llm.name = "local"
    fake = FakeGame()
    link_cm, dialogue, _, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        await dialogue.say_as_player(XARDAS, "Is there any work?")
        await _until(lambda: len(_shown(fake)) == 1)
        assert deals.open[XARDAS].task.bring
        assert fake.said == ["Bring me five gold."]
    finally:
        await link_cm.__aexit__(None, None, None)


async def test_npc_sees_prices_before_barter_and_in_the_open_offer():
    fake = FakeGame()
    fake.item_values = {POTION: 80, SWORD: 3000}
    fake.item_sell_prices = {POTION: 12, SWORD: 450}
    terms = {"npc_gives": [_item(POTION, 2)], "hero_gives": [_item(SWORD), _item(GOLD, 20)]}
    offer = {**terms, "hero_gives": [_item(SWORD)]}
    llm = FakeBackend(delay=0, script=[
        FakeStep(tool_calls=[ToolCall("appraise_deal", terms, "quote")]),
        FakeStep("Твой меч стоит четыреста пятьдесят. За эти два эликсира ты переплатишь."),
        FakeStep("Раз ты хочешь мне помочь, я согласен.", [ToolCall("propose_deal", offer)]),
        FakeStep("Условия мы помним."),
    ])
    link_cm, dialogue, _, deals = await _setup(fake, llm, MemoryStore(":memory:"))
    try:
        fake.symbols[SWORD], fake.item_names[SWORD] = "item", "Меч"
        fake.hero_items = {}  # The hero named the sword. Its script price is public even if he has none.
        await dialogue.say_as_player(XARDAS, "Дам меч и двадцать золотых за два эликсира.")
        assert "appraise_deal" in {tool.name for tool in llm.calls[0][2]}
        situation = next(
            m.content for m in llm.calls[0][1] if isinstance(m, Message) and "Your inventory" in m.content
        )
        assert "×3 (80 gold each)" in situation and SWORD not in situation
        quote = next(m.output for m in llm.calls[1][1] if isinstance(m, ToolResult) and m.call_id == "quote")
        assert "Эликсир лечения ×2 at 80 gold = 160 gold" in quote
        assert "Меч ×1 at 450 gold = 450 gold" in quote
        assert "Total: 160 gold" in quote and "Total: 470 gold" in quote
        queries = [m for m in fake.received if m["type"] == "story_state" and m.get("items")]
        assert [m["items"] for m in queries] == [sorted([POTION, SWORD])]
        assert not any(m["type"] == "story_eval" for m in fake.received)
        assert not _shown(fake) and not deals.open and not fake.hero_items

        await dialogue.say_as_player(XARDAS, "Я хочу помочь. Давай за один меч, золото оставлю себе.")
        await _until(lambda: len(_shown(fake)) == 1)
        assert not fake.hero_items
        await dialogue.say_as_player(XARDAS, "Напомни, о чём договорились.")
        situation = next(
            m.content for m in llm.calls[-1][1]
            if isinstance(m, Message) and "The hero has yet to accept" in m.content
        )
        assert "Total: 160 gold" in situation and "Total: 450 gold" in situation
        assert "470 gold" not in situation
    finally:
        await link_cm.__aexit__(None, None, None)


async def test_offer_includes_items_paid_now_towards_a_debt():
    fake = FakeGame()
    fake.item_values = {SWORD: 3000}
    fake.item_sell_prices = {SWORD: 450}
    link_cm, dialogue, _, deals = await _setup(fake, FakeBackend(), MemoryStore(":memory:"))
    try:
        fake.symbols[SWORD], fake.item_names[SWORD] = "item", "Меч"
        deals.debts["owed"] = Debt("owed", XARDAS, "Ксардас", Give(SWORD, 1, "Меч"), due=1)
        snap = await dialogue.link.snapshot(XARDAS)
        args = {"hero_gives": [_item(SWORD)], "repay": ["owed"]}
        result = await deals.propose(XARDAS, "Ксардас", args, snap)
        assert result.status == "accepted" and "Меч ×2 at 450 gold = 900 gold" in result.output
        assert "Total: 900 gold" in deals.situation(XARDAS)
    finally:
        await link_cm.__aexit__(None, None, None)


@pytest.mark.parametrize("protocol", [66, 67])
async def test_unknown_prices_and_known_zero_stay_distinct(protocol):
    fake = FakeGame(protocol=protocol)
    fake.item_names = {POTION: "Пустая бутылка"}
    fake.item_values = {POTION: 0}
    terms = {
        "npc_gives": [_item(POTION), _item(POTION.lower(), 2)],
        "hero_gives": [_item("UNKNOWN"), _item(GOLD, 30)],
    }
    async with connected(fake) as link:
        result = await appraise_deal(link, terms)
        npc, hero = result.output.splitlines()
        assert result.status == "read"
        assert "Пустая бутылка ×3" in npc
        if protocol == 67:
            assert "at 0 gold = 0 gold" in npc and "Total: 0 gold" in npc
        else:
            assert "unknown price" in npc and "Total: unknown" in npc
        assert "UNKNOWN ×1 (unknown price)" in hero and "Total: unknown" in hero
        assert "30 gold" in hero and "Total: 30" not in hero


async def test_gold_is_currency_and_invalid_or_empty_quotes_do_not_query_the_game():
    link = AsyncMock(spec=GameLink)
    result = await appraise_deal(link, {"hero_gives": [_item(GOLD, 21)]})
    assert result.status == "read" and "Total: 21 gold" in result.output
    for terms in ({}, {"npc_gives": [_item(POTION, 0)]}, {"hero_gives": [_item(POTION, 100_001)]}):
        assert (await appraise_deal(link, terms)).status == "rejected"
    link.story_state.assert_not_awaited()
