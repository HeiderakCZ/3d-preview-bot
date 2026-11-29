"""Discord bot: watch for 3D model attachments and answer with a preview."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import tempfile
from collections.abc import AsyncIterator
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from . import __version__
from .cache import Cache
from .config import Settings
from .jobs import render_model
from .loaders import SUPPORTED_EXTENSIONS, ModelLoadError
from .render import RENDERER_VERSION
from .workers import limit_worker_memory

log = logging.getLogger(__name__)

PENDING = "\N{HOURGLASS}"
DONE = "\N{WHITE HEAVY CHECK MARK}"
FAILED = "\N{CROSS MARK}"

RENDER_TIMEOUT = 300.0
MAX_ATTACHMENTS_PER_MESSAGE = 3
ACCENT = 0x5865F2
REPOSITORY = "https://github.com/HeiderakCZ/3d-preview-bot"


class StlViewer(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.message_content = True  # required: attachments arrive with the content intent
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.cache = Cache(settings.cache_dir, settings.cache_max_bytes)
        self.pool = self._new_pool()
        self.slots = asyncio.Semaphore(settings.max_concurrent)
        self.tasks: set[asyncio.Task] = set()
        self._synced = False

    # ------------------------------------------------------------------ setup

    async def setup_hook(self) -> None:
        self.tree.add_command(self._preview_command())
        self.tree.add_command(self._about_command())
        self.tree.add_command(self._ping_command())
        self.tree.add_command(self._preview_context_menu())

    async def on_ready(self) -> None:
        log.info("logged in as %s (%s)", self.user, self.user.id if self.user else "?")
        await self.change_presence(
            activity=discord.CustomActivity(name="Watching for 3D models")
        )
        if not self._synced:
            await self._sync_commands()
            self._synced = True

    async def on_guild_join(self, guild: discord.Guild) -> None:
        log.info("joined guild %s (%s)", guild.name, guild.id)
        try:
            await self.tree.sync(guild=guild)
        except discord.HTTPException:
            log.warning("could not sync commands to guild %s", guild.id, exc_info=True)

    async def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
        await super().close()

    def _new_pool(self) -> ProcessPoolExecutor:
        return ProcessPoolExecutor(
            max_workers=self.settings.max_concurrent,
            initializer=limit_worker_memory,
            initargs=(self.settings.max_worker_mb,),
        )

    def _restart_pool(self) -> None:
        """A killed worker poisons the executor for good; build a fresh one."""
        log.warning("render worker died, restarting the process pool")
        with contextlib.suppress(Exception):
            self.pool.shutdown(wait=False, cancel_futures=True)
        self.pool = self._new_pool()

    # ----------------------------------------------------------------- events

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        if self.settings.guild_ids and message.guild.id not in self.settings.guild_ids:
            return

        await self.process_commands(message)

        accepted, rejected = self._classify(message.attachments)
        if rejected and not accepted:
            await message.reply(
                self._too_large_note(rejected[0]),
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if not accepted:
            return

        task = asyncio.create_task(
            self._handle_attachments(message, accepted[:MAX_ATTACHMENTS_PER_MESSAGE])
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    # ------------------------------------------------------------- rendering

    async def _handle_attachments(
        self, message: discord.Message, attachments: list[discord.Attachment]
    ) -> None:
        await self._react(message, PENDING)
        # "STLVIEWER is typing..." while the render runs, like a person answering.
        async with _typing(message.channel):
            delivered = await self._deliver(message, attachments)
        await self._unreact(message, PENDING)
        await self._react(message, DONE if delivered else FAILED)

    async def _deliver(
        self, message: discord.Message, attachments: list[discord.Attachment]
    ) -> int:
        delivered = 0
        for attachment in attachments:
            try:
                path, stats = await self._render(attachment)
            except ModelLoadError as exc:
                await self._reply(message, f"**{attachment.filename}** — {exc}")
                continue
            except TimeoutError:
                await self._reply(message, f"**{attachment.filename}** — rendering took too long")
                continue
            except MemoryError:
                await self._reply(
                    message,
                    f"**{attachment.filename}** — that model needs more memory than this server has",
                )
                continue
            except BrokenProcessPool:
                await self._reply(
                    message,
                    f"**{attachment.filename}** — the file crashed the renderer, "
                    "try a simpler export",
                )
                continue
            except Exception:  # noqa: BLE001 - never kill the handler
                log.exception("render failed for %s", attachment.filename)
                await self._reply(
                    message, f"**{attachment.filename}** — rendering failed, try another file"
                )
                continue
            try:
                await self._send_preview(message.reply, attachment, path, stats)
                delivered += 1
            except discord.HTTPException:
                log.warning("could not reply in channel %s", message.channel.id, exc_info=True)

        return delivered

    def _cache_key(self, payload: bytes) -> str:
        """Hash the file together with the renderer identity and its settings.

        Without this a preview made by an older version of the code would be
        served from the cache forever, which looks exactly like "the fix did
        nothing".
        """
        fingerprint = hashlib.sha256(payload)
        fingerprint.update(RENDERER_VERSION.encode())
        fingerprint.update(json.dumps(self.settings.job_options(), sort_keys=True).encode())
        return fingerprint.hexdigest()

    async def _render(self, attachment: discord.Attachment) -> tuple[Path, dict]:
        """Return a cached or freshly rendered GIF plus its statistics."""
        payload = await attachment.read()
        digest = self._cache_key(payload)

        cached = self.cache.get(digest)
        if cached is not None:
            log.debug("cache hit for %s", attachment.filename)
            return cached, self.cache.meta(digest) or {}

        suffix = Path(attachment.filename).suffix.lower() or ".bin"
        with tempfile.TemporaryDirectory(prefix="stlviewer-") as workspace:
            source = Path(workspace) / f"model{suffix}"
            source.write_bytes(payload)
            target = Path(workspace) / "preview.gif"
            async with self.slots:
                loop = asyncio.get_running_loop()
                try:
                    stats = await asyncio.wait_for(
                        loop.run_in_executor(
                            self.pool,
                            render_model,
                            str(source),
                            str(target),
                            self.settings.job_options(),
                        ),
                        timeout=RENDER_TIMEOUT,
                    )
                except BrokenProcessPool:
                    self._restart_pool()
                    raise
            stored = self.cache.put(digest, target, meta=stats)
        return stored, stats

    async def _send_preview(
        self,
        send,
        attachment: discord.Attachment,
        path: Path,
        stats: dict,
    ) -> None:
        filename = f"{_safe_stem(attachment.filename)}.gif"
        await send(
            embed=self._build_embed(attachment, stats, filename),
            file=discord.File(str(path), filename=filename),
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    def _build_embed(
        self, attachment: discord.Attachment, stats: dict, filename: str
    ) -> discord.Embed:
        embed = discord.Embed(
            title=_truncate(attachment.filename, 200),
            colour=ACCENT,
        )
        extents = stats.get("extents") or [0.0, 0.0, 0.0]
        dimensions = " x ".join(f"{float(value):.1f}" for value in extents)
        faces = int(stats.get("faces") or 0)
        embed.add_field(
            name="Format",
            value=str(stats.get("format") or Path(attachment.filename).suffix.lstrip(".").upper()),
            inline=True,
        )
        embed.add_field(name="Triangles", value=f"{faces:,}", inline=True)
        embed.add_field(name="Size", value=f"{dimensions} mm", inline=True)
        embed.set_image(url=f"attachment://{filename}")
        embed.set_footer(text="STLVIEWER")
        return embed

    # -------------------------------------------------------------- commands

    def _preview_command(self) -> app_commands.Command:
        @app_commands.command(
            name="preview",
            description="Render an animated preview of a 3D model file",
        )
        @app_commands.describe(file="STL, 3MF, STEP, IGES, OBJ, PLY, GLB or GLTF file")
        async def preview(interaction: discord.Interaction, file: discord.Attachment) -> None:
            if not self._is_model(file):
                await interaction.response.send_message(
                    self._unsupported_note(), ephemeral=True
                )
                return
            if file.size > self.settings.max_file_bytes:
                await interaction.response.send_message(
                    self._too_large_note(file), ephemeral=True
                )
                return

            await interaction.response.defer(thinking=True)
            try:
                path, stats = await self._render(file)
            except Exception as exc:  # noqa: BLE001
                log.exception("render failed for %s", file.filename)
                await interaction.followup.send(f"Could not render that file: {exc}")
                return

            filename = f"{_safe_stem(file.filename)}.gif"
            await interaction.followup.send(
                embed=self._build_embed(file, stats, filename),
                file=discord.File(str(path), filename=filename),
            )

        return preview

    def _preview_context_menu(self) -> app_commands.ContextMenu:
        @app_commands.context_menu(name="Preview 3D model")
        async def preview_message(
            interaction: discord.Interaction, message: discord.Message
        ) -> None:
            accepted, _ = self._classify(message.attachments)
            if not accepted:
                await interaction.response.send_message(
                    self._unsupported_note(), ephemeral=True
                )
                return

            await interaction.response.defer(thinking=True)
            try:
                path, stats = await self._render(accepted[0])
            except Exception as exc:  # noqa: BLE001
                log.exception("render failed for %s", accepted[0].filename)
                await interaction.followup.send(f"Could not render that file: {exc}")
                return

            filename = f"{_safe_stem(accepted[0].filename)}.gif"
            await interaction.followup.send(
                embed=self._build_embed(accepted[0], stats, filename),
                file=discord.File(str(path), filename=filename),
            )

        return preview_message

    def _about_command(self) -> app_commands.Command:
        @app_commands.command(name="about", description="What this bot does and which formats it reads")
        async def about(interaction: discord.Interaction) -> None:
            formats = ", ".join(sorted(self.settings.allowed_extensions)).upper()
            embed = discord.Embed(
                title="STLVIEWER",
                description=(
                    "Drop a 3D model into any channel and I answer with an animated "
                    "turntable preview.\n\n"
                    f"**Formats:** {formats}\n"
                    f"**Max file size:** {self.settings.max_file_mb} MB\n"
                    f"**Version:** {__version__}"
                ),
                colour=ACCENT,
            )
            embed.set_footer(text=REPOSITORY)
            await interaction.response.send_message(embed=embed)

        return about

    def _ping_command(self) -> app_commands.Command:
        @app_commands.command(name="ping", description="Check whether the bot is awake")
        async def ping(interaction: discord.Interaction) -> None:
            latency = round(self.latency * 1000)
            await interaction.response.send_message(f"Pong — {latency} ms", ephemeral=True)

        return ping

    # --------------------------------------------------------------- helpers

    def _classify(
        self, attachments: list[discord.Attachment]
    ) -> tuple[list[discord.Attachment], list[discord.Attachment]]:
        accepted: list[discord.Attachment] = []
        rejected: list[discord.Attachment] = []
        for attachment in attachments:
            if not self._is_model(attachment):
                continue
            if attachment.size > self.settings.max_file_bytes:
                rejected.append(attachment)
            else:
                accepted.append(attachment)
        return accepted, rejected

    def _is_model(self, attachment: discord.Attachment) -> bool:
        suffix = Path(attachment.filename).suffix.lower().lstrip(".")
        return suffix in self.settings.allowed_extensions and suffix in SUPPORTED_EXTENSIONS

    def _unsupported_note(self) -> str:
        formats = ", ".join(sorted(self.settings.allowed_extensions)).upper()
        return f"That is not a supported 3D file. I read: {formats}."

    def _too_large_note(self, attachment: discord.Attachment) -> str:
        size = attachment.size / (1024 * 1024)
        return (
            f"**{attachment.filename}** is {size:.1f} MB, my limit is "
            f"{self.settings.max_file_mb} MB."
        )

    async def _reply(self, message: discord.Message, text: str) -> None:
        try:
            await message.reply(
                _truncate(text, 1900),
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            log.warning("could not reply to message %s", message.id, exc_info=True)

    async def _react(self, message: discord.Message, emoji: str) -> None:
        with contextlib.suppress(discord.HTTPException):
            await message.add_reaction(emoji)

    async def _unreact(self, message: discord.Message, emoji: str) -> None:
        if self.user is None:
            return
        with contextlib.suppress(discord.HTTPException):
            await message.remove_reaction(emoji, self.user)

    async def _sync_commands(self) -> None:
        guilds = list(self.guilds)
        if self.settings.guild_ids:
            guilds = [guild for guild in guilds if guild.id in self.settings.guild_ids]

        if not guilds:
            try:
                await self.tree.sync()
                log.info("synced commands globally")
            except discord.HTTPException:
                log.warning("global command sync failed", exc_info=True)
            return

        for guild in guilds:
            try:
                await self.tree.sync(guild=guild)
                log.info("synced commands to %s", guild.name)
            except discord.HTTPException:
                log.warning("command sync failed for %s", guild.id, exc_info=True)


def _safe_stem(filename: str, limit: int = 48) -> str:
    stem = Path(filename).stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    return (cleaned or "model")[:limit]


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\N{HORIZONTAL ELLIPSIS}"


@contextlib.asynccontextmanager
async def _typing(channel) -> AsyncIterator[None]:
    """Show "bot is typing..." for as long as the block runs.

    discord.py refreshes the indicator every few seconds, so a slow render
    keeps it alive. A channel that cannot show it simply gets nothing.
    """
    typing = getattr(channel, "typing", None)
    if typing is None:
        yield
        return

    try:
        manager = typing()
        await manager.__aenter__()
    except Exception:  # noqa: BLE001 - missing permissions, unsynced thread, ...
        yield
        return
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            await manager.__aexit__(None, None, None)
