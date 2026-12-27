import json

import httpx
import numpy as np
import pytest

from gothic_tts import originals
from gothic_tts.providers import TtsError, Voice, local, make_provider
from gothic_tts.providers.fake import FakeProvider
from gothic_tts.providers.local import LocalVoxCPM
from gothic_tts.service import TtsService
from gothic_tts.synthesizer import Synthesizer


async def test_local_prewarm_is_silent_and_shared_and_retries_after_failure():
    requests = []

    async def request(req):
        requests.append(json.loads(req.content))
        return httpx.Response(503 if len(requests) == 1 else 200, content=b"discard")

    class Connection:
        remote_address = None

        async def __aiter__(self):
            for name in ("unknown", "mage", "alias", "mage"):
                yield json.dumps({"type": "prewarm", "voice": {"id": name}})

        async def send(self, data):
            pytest.fail("A voice hint must not send speech or subtitles")

    provider = LocalVoxCPM(transport=httpx.MockTransport(request))
    service = TtsService(Synthesizer(provider))
    voice = Voice("mage", sample="original.wav", reference_text="The original.")
    service.original_voices = dict.fromkeys(("mage", "alias"), voice)
    try:
        await service._handler(Connection())
        assert len(requests) == 2 and requests[0] == requests[1]
        assert requests[0]["voice_ref"]["path"] == voice.sample
        assert requests[0]["reference_text"] == voice.reference_text
        assert requests[0]["options"]["ultimate_clone"]
        assert requests[0]["options"]["max_tokens"] == 2
    finally:
        await provider.aclose()


async def test_local_voice_and_sentence_boundaries(tmp_path):
    ref = tmp_path / "voxcpm"
    ref.mkdir()
    (ref / "mage.wav").write_bytes(b"sample")
    (ref / "manifest.json").write_text(json.dumps({"characters": [
        {"id": "mage", "aliases": ["other"], "file": "mage.wav", "reference_text": "The original."},
    ]}))
    seen = []
    quiet = bytes(960)
    loud = b"\x00\x10" * 480

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield quiet * 40 + loud[:33]
            yield loud[33:] + quiet * 12
            yield loud + quiet * 50

    async def request(req):
        assert str(req.url) == "http://127.0.0.1:38888/v1/audio/speech"
        assert "authorization" not in req.headers
        seen.append(json.loads(req.content))
        return httpx.Response(200, stream=Stream())

    provider = LocalVoxCPM(port=38888, transport=httpx.MockTransport(request))
    synth = Synthesizer(provider)
    service = TtsService(synth, original_voices_dir=tmp_path)
    chunks = []

    async def collect(pcm, source):
        assert source is provider
        chunks.append(pcm)

    try:
        await service._prepare_originals()
        assert service.original_voices["other"] == service.original_voices["mage"]
        result = await synth.speak(
            "Wait! Is it safe?", Voice("other", style="say angrily"), collect,
            original_voice=service.original_voices["other"],
        )
        assert [req["input"] for req in seen] == ["Wait!", "Is it safe?"]
        assert all(req["voice_ref"]["path"] == str(ref / "mage.wav") for req in seen)
        assert all(req["reference_text"] == "The original." for req in seen)
        assert all(req["options"]["ultimate_clone"] for req in seen)
        assert all("max_tokens" not in req["options"] for req in seen)
        assert all(req["stream_format"] == "audio" for req in seen)
        sentence = 3 * quiet + loud + 12 * quiet + loud + 5 * quiet
        expected = sentence + 17 * quiet + sentence
        assert b"".join(chunks) == expected
        assert result.audio_s == pytest.approx(len(expected) / 96000)
    finally:
        await synth.aclose()


async def test_local_voice_design_and_silence(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "_DESIGNS", tmp_path)
    monkeypatch.setenv("GAME_LANG", "en")

    async def request(req):
        body = json.loads(req.content)
        assert body["input"] == "(A merchant)" + local._REFERENCE["en"]
        assert "voice_ref" not in body and "reference_text" not in body
        return httpx.Response(200, content=bytes(9600))

    provider = LocalVoxCPM(transport=httpx.MockTransport(request))
    try:
        with pytest.raises(TtsError, match="no speech"):
            await provider.synthesize("I want 3.5 coins.", Voice("other", "A merchant"), pytest.fail)
    finally:
        await provider.aclose()
    provider = make_provider("voxcpm-local:port=38900")
    assert isinstance(provider, LocalVoxCPM)
    await provider.aclose()


async def test_an_invented_character_keeps_its_voice_across_restarts(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "_DESIGNS", tmp_path)
    monkeypatch.setenv("GAME_LANG", "ru")
    monkeypatch.setenv("GOTHIC_DUB_LANG", "en")
    seen = []
    heard = []

    async def request(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=b"\x00\x10" * 480)

    async def collect(pcm):
        heard.append(pcm)

    voice = Voice("DIR_1~ade23", "A merchant")
    for text in ("Welcome.", "What do you need?"):
        provider = LocalVoxCPM(transport=httpx.MockTransport(request))
        try:
            await provider.synthesize(text, voice, collect)
        finally:
            await provider.aclose()
    design, first, second = seen
    assert first["reference_text"] == local._REFERENCE["en"]
    assert design["input"] == "(A merchant)" + first["reference_text"]
    assert first["voice_ref"] == second["voice_ref"]
    assert [first["input"], second["input"]] == ["Welcome.", "What do you need?"]
    assert len(heard) == 2 and len(list(tmp_path.glob("*.wav"))) == 1


@pytest.mark.parametrize("cid", ["PC_FIGHTER_NW_VOR_DJG", "PC_PSIONIC", "NONE_100_XARDAS"])
async def test_pauses_only_between_synthesized_sentences(cid):
    async def request(req):
        return httpx.Response(200, content=b"\x00\x10" * 480)

    provider = LocalVoxCPM(transport=httpx.MockTransport(request))
    voice = Voice(f"{cid}@original", sample="line.wav", reference_text="Hey.")
    chunks = []

    async def collect(pcm):
        chunks.append(pcm)

    try:
        await provider.synthesize("Wait. Look!", voice, collect)
        together = b"".join(chunks)
        chunks.clear()
        await provider.synthesize("Wait.", voice, collect)
        await provider.synthesize("Look!", voice, collect)
        phrase = b"\x00\x10" * 480
        assert b"".join(chunks) == phrase * 2
        assert together == (phrase if cid == "NONE_100_XARDAS" else phrase + bytes(17 * 960) + phrase)
    finally:
        await provider.aclose()


async def test_local_reference_does_not_reach_another_provider():
    async def fail(req):
        return httpx.Response(503)

    async def collect(pcm, source):
        assert source is fallback

    fallback = FakeProvider()
    fallback.supports_cloning = True
    synth = Synthesizer(LocalVoxCPM(transport=httpx.MockTransport(fail)), fallback)
    try:
        voice = Voice("mage", "An old man")
        original = Voice("mage@original", sample="mage.wav", reference_text="Welcome.")
        await synth.speak("Look!", voice, collect, original_voice=original)
        assert fallback.calls == [("Look!", voice)]
    finally:
        await synth.aclose()


def test_local_prompt_uses_short_complete_line_and_own_transcript(tmp_path, monkeypatch):
    cid = "PC_THIEF_NW"
    names = originals.ORIGINAL_LINES[cid]
    durations = [5, 5.2, 5.1, 3, 5.3]
    samples = {k: np.full(int(originals.RATE * d), 0.1, dtype=np.float32)
               for k, d in zip(names, durations, strict=True)}
    monkeypatch.setattr(originals, "decode", lambda line: samples[line])
    index = {name: (name,) for name in names}
    texts = dict(zip(names, ["(laughs) Hey!", "Coast is clear.", "One...", "Two.", "Three."], strict=True))
    entry = originals._prompt(cid, index, texts, tmp_path)
    assert entry["reference_text"] == texts[names[1]]
    assert entry["line"] == names[1]
    assert entry["aliases"] == originals.CHARACTERS[cid][2]
    assert (tmp_path / f"{cid}.wav").is_file()


def test_english_dub_assignment_follows_people_across_maps_and_respects_modified_voices():
    class Base:
        def has_file(self, name):
            return name == "ai/people.json"

        def json(self, name):
            if name == "data/npcs.json":
                return {"npcs": [
                    {"id": "KDW_1401_ADDON_CRONOS_NW", "voice": 4},
                    {"id": "KDW_14010_ADDON_CRONOS_ADW", "voice": 4},
                    {"id": "VLK_498_IGNAZ", "voice": 8},
                    {"id": "MONK", "voice": 13},
                    {"id": "UNUSED", "voice": 4, "disabled": True},
                ]}
            return {"people": {"CRONOS": ["KDW_14010_ADDON_CRONOS_ADW", "KDW_1401_ADDON_CRONOS_NW"]}}

    original = originals._actor_cast(Base(), "ru")
    english = originals._actor_cast(Base(), "en")
    assert len(original[4]) == 2 and 4 not in english
    assert sorted(english[8]) == sorted([*original[4], "VLK_498_IGNAZ"])


async def test_local_cast_reuses_each_game_voice_across_npcs_and_replies(tmp_path, monkeypatch):
    pinned, spoken, hero, guest, stock = (
        "DIA_MAGE_03_00", "DIA_DRAGON_FIRE_20_00", "DIA_DRAGON_FIRE_15_01",
        "DIA_GUEST_08_02", "SVM_7_GREETING",
    )
    texts = {line: f"Complete subtitle for {line}." for line in (pinned, spoken, hero, guest, stock)}
    decoded = []

    def decode(line):
        decoded.append(line)
        return np.full(3 * originals.RATE, 0.1, dtype=np.float32)

    class Base:
        fingerprint = "test"
        data = {
            "data/npcs.json": {"npcs": [
                {"id": "base:" + cid, "voice": actor}
                for cid, actor in (("mage", 3), ("alias", 3), ("farmer", 3), ("guard1", 7), ("guard2", 7),
                                   ("../outside", 7), ("hero", 15), ("dragon_fire", None), ("animal", None))
            ]},
            "storygraph/story.json": {"nodes": [
                {"npc": "$INSTANCE_HELP", "id": "DIA_DRAGON_FIRE_HELLO", "effects": [
                    {"do": "line", "speaker": ["inst", "OTHER"], "id": hero},
                    {"do": "line", "speaker": ["inst", "OTHER"], "id": guest},
                    {"do": "line", "speaker": ["inst", "SELF"], "id": spoken},
                ]},
            ]},
        }

        def has_file(self, name):
            return name in self.data

        def json(self, name):
            return self.data[name]

    monkeypatch.setattr(originals, "CHARACTERS", {"MAGE": ("Mage", [], ["ALIAS"])})
    monkeypatch.setattr(originals, "ORIGINAL_LINES", {"MAGE": [pinned]})
    monkeypatch.setattr(originals, "speech_index", lambda _: {k: (k,) for k in texts})
    monkeypatch.setattr(originals, "_texts", lambda *_: texts)
    monkeypatch.setattr(originals, "decode", decode)
    for _ in range(2):
        originals._prepare(Base(), tmp_path / "voxcpm", ou=None, ids=None, progress=None, single_line=True)
    assert sorted(decoded) == sorted([pinned, spoken, stock])
    seen = []

    async def request(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=b"\x00\x10" * 480)

    class Connection:
        async def send(self, data):
            pass

    synth = Synthesizer(LocalVoxCPM(transport=httpx.MockTransport(request)))
    service = TtsService(synth, original_voices_dir=tmp_path)
    try:
        await service._prepare_originals()
        voices = service.original_voices
        assert voices["alias"] == voices["mage"] == voices["farmer"]
        assert voices["guard1"] == voices["guard2"]
        assert voices["dragon_fire"].reference_text == texts[spoken]
        assert len(voices) == 6 and len({v.sample for v in voices.values()}) == 3
        for cid in ("Farmer", "GUARD1"):
            for text in ("Welcome.", "What do you need?"):
                await service._speak(Connection(), {"text": text, "voice": {"id": cid}})
        assert [req["reference_text"] for req in seen] == [texts[pinned]] * 2 + [texts[stock]] * 2
        assert [req["voice_ref"]["path"] for req in seen] == [
            voices[cid].sample for cid in ("farmer", "farmer", "guard1", "guard1")
        ]
    finally:
        await synth.aclose()


async def test_missing_local_recordings_still_allow_generated_voices(tmp_path, monkeypatch, caplog):
    def missing(*args, **kwargs):
        raise RuntimeError("no speech WAVs")

    monkeypatch.setattr(originals, "prepare", missing)
    synth = Synthesizer(LocalVoxCPM())
    service = TtsService(synth, game_dir=tmp_path, original_voices_dir=tmp_path)
    try:
        await service._prepare_originals()
        assert not service.original_voices
        assert "no speech WAVs" in caplog.text
    finally:
        await synth.aclose()
