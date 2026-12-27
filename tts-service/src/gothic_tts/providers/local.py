"""Stream VoxCPM2 directly from a loopback audio.cpp server."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import tempfile
import wave
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import httpx
import numpy as np

from .base import ChunkCallback, TtsError, Voice, WordsCallback

_END = re.compile(r'(?<=[.!?…])\s+(?=[A-ZА-ЯЁĄĆĘŁŃÓŚŹŻ"“])')
_RATE = 48000
_FRAME = _RATE // 100 * 2  # 10 ms of PCM16
_DESIGNS = Path.home() / ".local/share/gothic-ai/voices/designed/voxcpm"
_REFERENCE = {
    "en": "The road stays quiet until the first traders arrive in the morning.",
    "pl": "Na drodze panuje spokój, aż rano pojawią się pierwsi kupcy.",
    "ru": "На дороге тихо, пока утром не появятся первые торговцы.",
}


async def _speech(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Trim only the edges. Keep quiet frames inside an utterance, including breaths."""
    pending = b""
    started = False
    async for chunk in chunks:
        data = pending + chunk
        size = len(data) // _FRAME * _FRAME
        if not size:
            pending = data
            continue
        frames = np.frombuffer(data[:size], dtype="<i2").astype(np.float32).reshape(-1, _FRAME // 2)
        loud = np.flatnonzero(np.mean(frames**2, axis=1) > 130**2)
        if not len(loud):
            pending = data if started else data[max(0, size - 3 * _FRAME):]
            continue
        first = 0 if started else max(0, loud[0] - 3) * _FRAME
        end = (loud[-1] + 1) * _FRAME
        yield data[first:end]
        pending = data[end:]
        started = True
    if not started:
        raise TtsError("VoxCPM2 returned no speech")
    if len(pending) % 2:
        raise TtsError("Truncated VoxCPM2 audio")
    if pending:
        yield pending[:5 * _FRAME]


class LocalVoxCPM:
    name = "voxcpm-local"
    rate = _RATE
    supports_cloning = True

    def __init__(self, port: str | int = 47830, transport: httpx.AsyncBaseTransport | None = None):
        self._designing = asyncio.Lock()
        self._primed: set[str] = set()
        self.http = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{int(port)}", timeout=30, trust_env=False, transport=transport
        )

    async def warmup(self) -> None:
        try:
            (await self.http.get("/health")).raise_for_status()
        except httpx.HTTPError as err:
            raise TtsError(str(err)) from err

    async def synthesize(
        self, text: str, voice: Voice, on_chunk: ChunkCallback, on_words: WordsCallback | None = None,
    ) -> float:
        if not voice.sample:
            voice = await self._designed(voice)
        return await self._stream(text, voice, on_chunk)

    async def _designed(self, voice: Voice) -> Voice:
        """Give new characters a reusable sample without recording anything from the conversation."""
        language = os.environ.get("GOTHIC_DUB_LANG") or os.getenv("GAME_LANG", "ru")
        line = _REFERENCE.get(language, _REFERENCE["en"])
        key = hashlib.sha256(f"{voice.id}\0{voice.description}\0{line}".encode()).hexdigest()
        path = _DESIGNS / f"{key}.wav"
        async with self._designing:
            if not path.is_file():
                pcm = bytearray()

                async def collect(chunk: bytes) -> None:
                    pcm.extend(chunk)

                await self._stream(line, voice, collect)
                try:
                    _DESIGNS.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=_DESIGNS) as temp:
                        staged = Path(temp) / path.name
                        with wave.open(str(staged), "wb") as wav:
                            wav.setparams((1, 2, self.rate, 0, "NONE", ""))
                            wav.writeframes(pcm)
                        staged.replace(path)
                except OSError as err:
                    raise TtsError(f"Cannot cache local voice: {err}") from err
        return replace(voice, sample=str(path), reference_text=line)

    def _request(self, voice: Voice) -> tuple[dict, str]:
        options = {"retry_badcase": False, "num_inference_steps": 10, "seed": 732}
        body = {"model": "voxcpm2", "response_format": "pcm", "stream_format": "audio", "options": options}
        prefix = ""
        if voice.sample:
            body["voice_ref"] = {"type": "path", "path": voice.sample}
            if voice.reference_text:
                # Continuation mode reads parenthesized stage directions aloud.
                options["ultimate_clone"] = True
                body["reference_text"] = voice.reference_text
        else:
            description = re.sub(r"[()]", "", voice.description or "A calm, slightly rough voice")
            prefix = f"({description})"
            options["seed"] = int.from_bytes(hashlib.sha256(voice.id.encode()).digest()[:4], "big") >> 1
        return body, prefix

    async def prewarm(self, voice: Voice) -> None:
        """Encode a shared sample once while the player speaks. Discard the two-token output."""
        if not voice.sample or voice.sample in self._primed:
            return
        self._primed.add(voice.sample)
        body, _ = self._request(voice)
        body["input"] = "."
        body["options"]["max_tokens"] = 2
        try:
            async with asyncio.timeout(2):
                (await self.http.post("/v1/audio/speech", json=body)).raise_for_status()
        except (httpx.HTTPError, TimeoutError):
            self._primed.discard(voice.sample)

    async def _stream(self, text: str, voice: Voice, on_chunk: ChunkCallback) -> float:
        body, prefix = self._request(voice)
        size = 0
        # Xardas already pauses naturally when given both sentences together.
        sentences = [text.strip()] if voice.id == "NONE_100_XARDAS@original" else _END.split(text.strip())
        for index, sentence in enumerate(sentences):
            body["input"] = prefix + sentence
            try:
                async with self.http.stream("POST", "/v1/audio/speech", json=body) as response:
                    response.raise_for_status()
                    async for pcm in _speech(response.aiter_bytes()):
                        await on_chunk(pcm)
                        size += len(pcm)
                    if voice.sample:
                        self._primed.add(voice.sample)
            except httpx.HTTPError as err:
                raise TtsError(str(err)) from err
            # The game already leaves a breath between separate lines.
            if index + 1 < len(sentences):
                pause = 28 if sentence.endswith(("...", "…")) else 17
                await on_chunk(bytes(pause * _FRAME))
                size += pause * _FRAME
        return size / (2 * self.rate)

    async def aclose(self) -> None:
        await self.http.aclose()
