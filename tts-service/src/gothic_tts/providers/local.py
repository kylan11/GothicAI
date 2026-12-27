"""Stream VoxCPM2 directly from a loopback audio.cpp server."""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator

import httpx
import numpy as np

from .base import ChunkCallback, TtsError, Voice, WordsCallback

_END = re.compile(r'(?<=[.!?…])\s+(?=[A-ZА-ЯЁĄĆĘŁŃÓŚŹŻ"“])')
_RATE = 48000
_FRAME = _RATE // 100 * 2  # 10 ms of PCM16
_PAUSE_FRAMES = {"PC_FIGHTER_NW_VOR_DJG@original": 26, "PC_PSIONIC@original": 49}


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
        size = 0
        # Xardas already pauses naturally when given both sentences together.
        sentences = [text.strip()] if voice.id == "NONE_100_XARDAS@original" else _END.split(text.strip())
        for sentence in sentences:
            body["input"] = prefix + sentence
            try:
                async with self.http.stream("POST", "/v1/audio/speech", json=body) as response:
                    response.raise_for_status()
                    async for pcm in _speech(response.aiter_bytes()):
                        await on_chunk(pcm)
                        size += len(pcm)
            except httpx.HTTPError as err:
                raise TtsError(str(err)) from err
            # The dialogue server may already have split this turn into separate requests.
            if sentence.endswith(("...", "…")):
                pause = 48
            elif sentence.endswith((".", "!", "?")):
                pause = _PAUSE_FRAMES.get(voice.id, 32)
            else:
                pause = 10 if sentence.endswith((",", ":", ";", "—")) else 0
            if pause:
                await on_chunk(bytes(pause * _FRAME))
                size += pause * _FRAME
        return size / (2 * self.rate)

    async def aclose(self) -> None:
        await self.http.aclose()
