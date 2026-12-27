import json

import httpx
import numpy as np
import pytest

from gothic_tts import originals
from gothic_tts.providers import TtsError, Voice, make_provider
from gothic_tts.providers.fake import FakeProvider
from gothic_tts.providers.local import LocalVoxCPM
from gothic_tts.service import TtsService
from gothic_tts.synthesizer import Synthesizer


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
        assert all(req["stream_format"] == "audio" for req in seen)
        sentence = 3 * quiet + loud + 12 * quiet + loud + 5 * quiet
        expected = sentence + 17 * quiet + sentence
        assert b"".join(chunks) == expected
        assert result.audio_s == pytest.approx(len(expected) / 96000)
    finally:
        await synth.aclose()


async def test_local_voice_design_and_silence():
    async def request(req):
        body = json.loads(req.content)
        assert body["input"] == "(A merchant)I want 3.5 coins."
        assert "voice_ref" not in body and "reference_text" not in body
        return httpx.Response(200, content=bytes(9600))

    provider = LocalVoxCPM(transport=httpx.MockTransport(request))
    try:
        with pytest.raises(TtsError, match="no speech"):
            await provider.synthesize("I want 3.5 coins.", Voice("other", "A merchant"), pytest.fail)
    finally:
        await provider.aclose()
    local = make_provider("voxcpm-local:port=38900")
    assert isinstance(local, LocalVoxCPM)
    await local.aclose()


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
