"""Live Discord Voice Channel microphone receiver with AEAD + DAVE E2EE decryption.

Listens to incoming RTP/Opus UDP packets on a discord.py 2.7+ VoiceClient,
maps SSRC -> user_id from Voice WebSocket OP5 (SPEAKING) frames, decrypts
transport AEAD + DAVE E2EE frames, decodes Opus to PCM, and triggers a callback
with a compact 16 kHz mono WAV clip whenever a user finishes speaking.
"""

from __future__ import annotations

import array
import asyncio
import io
import logging
import struct
import time
import wave
from typing import Awaitable, Callable

import davey
import discord
import nacl.secret

logger = logging.getLogger(__name__)

UtteranceCallback = Callable[[int, bytes], Awaitable[None]]

# RTP Opus payload type used by Discord
_DISCORD_OPUS_PT = 120
_SILENCE_END_SECONDS = 0.55
_MIN_AUDIO_SECONDS = 0.45
_MAX_AUDIO_SECONDS = 10.0
_PCM_BYTES_PER_SEC = 48000 * 2 * 2  # 48 kHz, stereo, 16-bit signed LE


def decrypt_rtp_aead_xchacha20_rtpsize(packet: bytes, secret_key: bytes) -> tuple[int, bytes] | None:
    """Decrypt a Discord aead_xchacha20_poly1305_rtpsize RTP audio packet.

    Returns (ssrc, decrypted_opus_payload) or None for non-Opus / malformed packets.
    """
    if len(packet) < 16:
        return None

    version = (packet[0] >> 6) & 0x03
    payload_type = packet[1] & 0x7F
    if version != 2 or payload_type != _DISCORD_OPUS_PT:
        return None

    cc = packet[0] & 0x0F
    has_ext = bool(packet[0] & 0x10)
    ssrc = struct.unpack_from(">I", packet, 8)[0]

    header_end = 12 + cc * 4
    aad_len = header_end + (4 if has_ext else 0)
    if len(packet) <= aad_len + 20:  # 16-byte tag + 4-byte nonce
        return None

    aad = packet[:aad_len]
    nonce = packet[-4:] + b"\x00" * 20
    ciphertext = packet[aad_len:-4]

    box = nacl.secret.Aead(secret_key)
    plaintext = box.decrypt(ciphertext, aad, nonce)

    if has_ext:
        ext_words = struct.unpack_from(">H", packet, header_end + 2)[0]
        ext_bytes = ext_words * 4
        if len(plaintext) <= ext_bytes:
            return None
        opus_payload = plaintext[ext_bytes:]
    else:
        opus_payload = plaintext

    return ssrc, opus_payload


def pcm48k_stereo_to_wav16k_mono(pcm_bytes: bytes) -> bytes:
    """Fast C-level downsample from 48 kHz stereo 16-bit PCM to 16 kHz mono WAV (< 1 ms)."""
    # Trim to whole stereo frames (4 bytes per frame), take left channel every 3rd sample (48k -> 16k)
    usable = len(pcm_bytes) - (len(pcm_bytes) % 4)
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    mono_16k = samples[::6]  # stride 2 (stereo -> mono) * 3 (48kHz -> 16kHz)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(mono_16k.tobytes())
    return buf.getvalue()


class _UserAudioBuffer:
    def __init__(self) -> None:
        self.decoder = discord.opus.Decoder()
        self.pcm = bytearray()
        self.last_packet_at: float = 0.0


class LiveVoiceReceiver:
    """Attaches to an active discord.VoiceClient to capture & decrypt live user speech."""

    def __init__(
        self,
        vc: discord.VoiceClient,
        on_utterance: UtteranceCallback,
    ) -> None:
        self.vc = vc
        self.on_utterance = on_utterance
        self._loop = asyncio.get_running_loop()
        self._ssrc_to_user: dict[int, int] = {}
        self._buffers: dict[int, _UserAudioBuffer] = {}
        self._running = False
        self._flush_task: asyncio.Task[None] | None = None
        self._orig_ws_received = None

    def start(self) -> None:
        if self._running:
            return
        if not discord.opus.is_loaded():
            discord.opus._load_default()

        self._running = True
        conn = self.vc._connection

        # Hook Voice WebSocket to capture OP5 SPEAKING (ssrc -> user_id)
        ws = getattr(conn, "ws", None)
        if ws is not None and self._orig_ws_received is None:
            orig = ws.received_message
            self._orig_ws_received = orig

            async def _wrapped_received(msg: dict) -> None:
                try:
                    if isinstance(msg, dict) and msg.get("op") == 5:
                        d = msg.get("d") or {}
                        uid = d.get("user_id")
                        ssrc = d.get("ssrc")
                        if uid is not None and ssrc is not None:
                            self._ssrc_to_user[int(ssrc)] = int(uid)
                except Exception:
                    pass
                await orig(msg)

            ws.received_message = _wrapped_received  # type: ignore[method-assign]

        conn.add_socket_listener(self._on_udp_packet)
        self._flush_task = self._loop.create_task(self._flush_loop())
        logger.info("LiveVoiceReceiver started for guild %s", self.vc.guild.id if self.vc.guild else "?")

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        try:
            self.vc._connection.remove_socket_listener(self._on_udp_packet)
        except Exception:
            pass

        ws = getattr(self.vc._connection, "ws", None)
        if ws is not None and self._orig_ws_received is not None:
            try:
                ws.received_message = self._orig_ws_received  # type: ignore[method-assign]
            except Exception:
                pass
            self._orig_ws_received = None

        if self._flush_task is not None:
            self._flush_task.cancel()
            self._flush_task = None
        self._buffers.clear()

    def _on_udp_packet(self, data: bytes) -> None:
        """Called on the socket reader thread for every incoming UDP packet."""
        if not self._running or not self.vc.is_connected():
            return
        # Ignore incoming audio while the bot itself is speaking to avoid self-triggering
        if self.vc.is_playing():
            return

        conn = self.vc._connection
        mode = getattr(conn, "mode", "")
        secret_key = getattr(conn, "secret_key", None)
        if not secret_key or mode != "aead_xchacha20_poly1305_rtpsize":
            return

        try:
            decrypted = decrypt_rtp_aead_xchacha20_rtpsize(data, bytes(secret_key))
            if decrypted is None:
                return
            ssrc, opus_bytes = decrypted
        except Exception:
            return

        user_id = self._ssrc_to_user.get(ssrc)
        dave_session = getattr(conn, "dave_session", None)
        dave_ver = getattr(conn, "dave_protocol_version", 0)

        # Fallback SSRC -> user_id discovery if OP5 SPEAKING packet was missed during connect
        if user_id is None:
            bot_id = self.vc.user.id if self.vc.user else 0
            candidate_ids: list[int] = []
            if dave_session is not None and dave_ver > 0:
                try:
                    candidate_ids = [int(u) for u in dave_session.get_user_ids() if int(u) != bot_id]
                except Exception:
                    candidate_ids = []
            if not candidate_ids and self.vc.channel is not None:
                candidate_ids = [m.id for m in getattr(self.vc.channel, "members", []) if not m.bot]

            if dave_session is not None and dave_ver > 0:
                for cand_uid in candidate_ids:
                    try:
                        decrypted_opus = dave_session.decrypt(cand_uid, davey.MediaType.audio, opus_bytes)
                        user_id = cand_uid
                        opus_bytes = decrypted_opus
                        self._ssrc_to_user[ssrc] = cand_uid
                        logger.info("LiveVoiceReceiver mapped SSRC %s -> user %s via DAVE", ssrc, cand_uid)
                        break
                    except Exception:
                        continue
                if user_id is None:
                    return
            elif len(candidate_ids) == 1:
                user_id = candidate_ids[0]
                self._ssrc_to_user[ssrc] = user_id
            else:
                return
        elif dave_session is not None and dave_ver > 0:
            try:
                opus_bytes = dave_session.decrypt(user_id, davey.MediaType.audio, opus_bytes)
            except Exception:
                return

        # Discord 3-byte Opus silence frame signals user stopped talking — accelerate flush!
        if not opus_bytes or opus_bytes == b"\xf8\xff\xfe":
            existing = self._buffers.get(user_id)
            if existing is not None and existing.pcm:
                existing.last_packet_at = min(existing.last_packet_at, time.monotonic() - 0.35)
            return

        buf = self._buffers.get(user_id)
        if buf is None:
            buf = _UserAudioBuffer()
            self._buffers[user_id] = buf

        try:
            pcm = buf.decoder.decode(opus_bytes, fec=False)
        except Exception:
            return

        now = time.monotonic()
        buf.pcm.extend(pcm)
        buf.last_packet_at = now

        # Hard cap at _MAX_AUDIO_SECONDS
        max_bytes = int(_MAX_AUDIO_SECONDS * _PCM_BYTES_PER_SEC)
        if len(buf.pcm) >= max_bytes:
            pcm_copy = bytes(buf.pcm)
            buf.pcm.clear()
            self._dispatch_pcm(user_id, pcm_copy)

    def _dispatch_pcm(self, user_id: int, pcm_bytes: bytes) -> None:
        duration_sec = len(pcm_bytes) / _PCM_BYTES_PER_SEC
        if duration_sec < _MIN_AUDIO_SECONDS:
            return
        wav_bytes = pcm48k_stereo_to_wav16k_mono(pcm_bytes)
        logger.info("LiveVoiceReceiver captured %.2fs mic utterance from user %s (%d bytes WAV)", duration_sec, user_id, len(wav_bytes))
        self._loop.call_soon_threadsafe(
            lambda uid=user_id, wb=wav_bytes: asyncio.create_task(self.on_utterance(uid, wb))
        )

    async def _flush_loop(self) -> None:
        """Detect end-of-speech silence (~0.55s) quickly and dispatch completed utterances."""
        try:
            while self._running and self.vc.is_connected():
                await asyncio.sleep(0.10)
                now = time.monotonic()
                for user_id, buf in list(self._buffers.items()):
                    if buf.pcm and (now - buf.last_packet_at) >= _SILENCE_END_SECONDS:
                        pcm_copy = bytes(buf.pcm)
                        buf.pcm.clear()
                        self._dispatch_pcm(user_id, pcm_copy)
        except asyncio.CancelledError:
            pass
