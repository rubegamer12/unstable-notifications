"""Discord slash-command bot for Unstable SMP YouTube upload notices."""

import asyncio
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks
import yt_dlp

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("unstable_notifications")
TOKEN = os.getenv("DISCORD_TOKEN")
CONFIG_FILE = Path(os.getenv("BOT_CONFIG_PATH", "config.json"))
STATE_FILE = Path(os.getenv("BOT_STATE_PATH", "state.json"))
POLL_MINUTES = 5

CREATORS = {
    "Wemmbu": "https://www.youtube.com/@wemmbumc/videos",
    "FlameFrags": "https://www.youtube.com/@FlameFragsMC/videos",
    "ParrotX2": "https://www.youtube.com/@ParrotX2/videos",
    "Spoke": "https://www.youtube.com/@Spokeishere/videos",
}
VIDEO_OPTIONS = [
    app_commands.Choice(name="Video", value="video"),
    app_commands.Choice(name="Playlist", value="playlist"),
]


def load_json(path: Path) -> dict[str, Any]:
    """Load a JSON object; fail closed so malformed state isn't overwritten."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{path} must contain a JSON object.")
    return value


def save_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically replace a JSON file to avoid partial writes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = temporary.name
            json.dump(value, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def get_recent_videos(url: str) -> list[dict[str, str | None]]:
    options = {
        "quiet": True, "no_warnings": True, "extract_flat": True,
        "playlistend": 10, "ignoreerrors": True, "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as youtube:
        data = youtube.extract_info(url, download=False)
    videos: list[dict[str, str | None]] = []
    for entry in (data or {}).get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        video_id = str(entry["id"])
        page_url = entry.get("webpage_url")
        if not page_url or not str(page_url).startswith("https://"):
            page_url = f"https://www.youtube.com/watch?v={video_id}"
        videos.append({
            "id": video_id, "title": str(entry.get("title") or "New upload"),
            "url": str(page_url), "thumbnail": entry.get("thumbnail"),
            "date": entry.get("upload_date"),
            "duration": str(entry["duration"]) if entry.get("duration") is not None else None,
        })
    return videos


def make_embed(creator: str, video: dict[str, str | None]) -> discord.Embed:
    embed = discord.Embed(title=video["title"], url=video["url"], color=discord.Color.blurple())
    embed.set_author(name=creator)
    if video.get("thumbnail"):
        embed.set_thumbnail(url=video["thumbnail"])
    date = video.get("date")
    if date and len(date) == 8:
        embed.add_field(name="Upload date", value=f"{date[:4]}-{date[4:6]}-{date[6:]}")
    if video.get("duration"):
        minutes, seconds = divmod(int(video["duration"]), 60)
        embed.add_field(name="Duration", value=f"{minutes}:{seconds:02d}")
    embed.description = f"[Watch video]({video['url']})"
    return embed


class NotificationBot(commands.Bot):
    def __init__(self) -> None:
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.settings = load_json(CONFIG_FILE)
        self.state = load_json(STATE_FILE)
        self.check_lock = asyncio.Lock()

    async def setup_hook(self) -> None:
        synced = await self.tree.sync()
        log.info("Synced %s application commands", len(synced))
        if not self.upload_poll.is_running():
            self.upload_poll.start()

    async def on_ready(self) -> None:
        log.info("Logged in as %s", self.user)

    def guild_settings(self, guild_id: int) -> dict[str, Any]:
        key = str(guild_id)
        current = self.settings.get(key)
        if not isinstance(current, dict):
            current = {}
            self.settings[key] = current
        return current

    async def check_creator(self, creator: str) -> tuple[dict[str, str | None] | None, int, str | None]:
        async with self.check_lock:
            try:
                videos = await asyncio.to_thread(get_recent_videos, CREATORS[creator])
            except Exception as exc:
                log.exception("Could not check %s", creator)
                return None, 0, str(exc)
            if not videos:
                return None, 0, None

            latest = videos[0]
            old_id = self.state.get(creator)
            if old_id == latest["id"]:
                return latest, 0, None
            # First run records a baseline instead of announcing older videos.
            if not old_id:
                self.state[creator] = latest["id"]
                save_json(STATE_FILE, self.state)
                return latest, 0, "baseline"

            new_videos = []
            for video in videos:
                if video["id"] == old_id:
                    break
                new_videos.append(video)
            if not new_videos:
                new_videos = [latest]
            new_videos.reverse()
            for video in new_videos:
                for guild in self.guilds:
                    channel_id = self.guild_settings(guild.id).get("video_channel")
                    destination = guild.get_channel(channel_id) if isinstance(channel_id, int) else None
                    if not isinstance(destination, discord.TextChannel):
                        continue
                    try:
                        await destination.send(embed=make_embed(creator, video))
                    except discord.HTTPException:
                        log.exception("Could not post an upload in guild %s", guild.id)
            self.state[creator] = latest["id"]
            save_json(STATE_FILE, self.state)
            return latest, len(new_videos), None

    @tasks.loop(minutes=POLL_MINUTES)
    async def upload_poll(self) -> None:
        for creator in CREATORS:
            await self.check_creator(creator)

    @upload_poll.before_loop
    async def before_upload_poll(self) -> None:
        await self.wait_until_ready()


bot = NotificationBot()


def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if not interaction.guild or not interaction.user.guild_permissions.administrator:
            raise app_commands.CheckFailure("Administrator permission is required.")
        return True
    return app_commands.check(predicate)


@bot.tree.command(name="check", description="Check tracked creators for new uploads")
@app_commands.guild_only()
async def check(interaction: discord.Interaction) -> None:
    await interaction.response.defer(thinking=True)
    lines = []
    for creator in CREATORS:
        video, count, error = await bot.check_creator(creator)
        if error and error != "baseline":
            lines.append(f"**{creator}:** check failed; try again later.")
        elif video and count:
            lines.append(f"**{creator}:** found {count} new upload(s): [{video['title']}]({video['url']})")
        elif video and error == "baseline":
            lines.append(f"**{creator}:** latest recorded as the starting point: [{video['title']}]({video['url']})")
        elif video:
            lines.append(f"**{creator}:** no new upload. Latest: [{video['title']}]({video['url']})")
        else:
            lines.append(f"**{creator}:** no public videos found.")
    await interaction.followup.send("\n".join(lines))


@bot.tree.command(name="latest", description="Show each creator's latest video")
@app_commands.guild_only()
async def latest(interaction: discord.Interaction) -> None:
    await interaction.response.defer(thinking=True)
    lines = []
    for creator, url in CREATORS.items():
        try:
            videos = await asyncio.to_thread(get_recent_videos, url)
        except Exception:
            log.exception("Could not check %s", creator)
            lines.append(f"**{creator}:** unavailable right now.")
            continue
        if videos:
            video = videos[0]
            lines.append(f"**{creator}:** [{video['title']}]({video['url']})")
        else:
            lines.append(f"**{creator}:** no public videos found.")
    await interaction.followup.send("\n".join(lines))


@bot.tree.command(name="creators", description="Show tracked YouTube creators")
@app_commands.guild_only()
async def creators(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        "**Tracked creators**\n" + "\n".join(f"• {name}" for name in CREATORS)
    )


@bot.tree.command(name="status", description="Show bot and channel status")
@app_commands.guild_only()
async def status(interaction: discord.Interaction) -> None:
    settings = bot.guild_settings(interaction.guild_id)
    channel_id = settings.get("video_channel")
    destination = interaction.guild.get_channel(channel_id) if isinstance(channel_id, int) else None
    channel_text = destination.mention if destination else "not set"
    await interaction.response.send_message(
        f"Online as **{bot.user}**. Tracking {len(CREATORS)} creators; "
        f"video notifications go to {channel_text}."
    )


@bot.tree.command(name="test", description="Send a test to a configured channel")
@app_commands.guild_only()
@app_commands.choices(channel_type=VIDEO_OPTIONS)
@app_commands.describe(channel_type="Which configured channel should receive the test")
async def test(interaction: discord.Interaction, channel_type: str = "video") -> None:
    settings = bot.guild_settings(interaction.guild_id)
    kind = channel_type
    channel_id = settings.get(f"{kind}_channel")
    destination = interaction.guild.get_channel(channel_id) if isinstance(channel_id, int) else None
    if not isinstance(destination, discord.TextChannel):
        await interaction.response.send_message(
            f"No {kind} channel is configured. An administrator can set one with `/channel set`.",
            ephemeral=True,
        )
        return
    try:
        await destination.send(embed=discord.Embed(
            title="Test notification",
            description="The Unstable SMP bot can send messages to this channel.",
            color=discord.Color.green(),
        ))
    except discord.Forbidden:
        await interaction.response.send_message(
            "I don't have permission to send messages and embeds in that channel.", ephemeral=True
        )
        return
    await interaction.response.send_message(f"Test sent to {destination.mention}.", ephemeral=True)


@bot.tree.command(name="help", description="Show bot commands and setup hints")
@app_commands.guild_only()
async def help_command(interaction: discord.Interaction) -> None:
    embed = discord.Embed(title="Unstable SMP bot commands", color=discord.Color.blurple())
    embed.description = (
        "`/check` check creators and announce new videos\n"
        "`/latest` show latest videos\n`/creators` list tracked channels\n"
        "`/status` show bot status\n`/test` send a test message\n"
        "`/channel set` choose a video or playlist channel\n"
        "`/channel show` view channel settings\n`/channel reset` clear a setting\n\n"
        "Playlist settings are saved for future use; playlist upload tracking is not implemented."
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class ChannelGroup(app_commands.Group):
    def __init__(self) -> None:
        super().__init__(name="channel", description="Configure notification channels")

    @app_commands.command(name="set", description="Set a video or playlist channel")
    @app_commands.guild_only()
    @admin_only()
    @app_commands.choices(channel_type=VIDEO_OPTIONS)
    @app_commands.describe(channel_type="Video or playlist", destination="Notification destination")
    async def set_channel(
        self, interaction: discord.Interaction, channel_type: app_commands.Choice[str],
        destination: discord.TextChannel,
    ) -> None:
        permissions = destination.permissions_for(interaction.guild.me)
        if not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                "I need Send Messages and Embed Links permissions in that channel.", ephemeral=True
            )
            return
        settings = bot.guild_settings(interaction.guild_id)
        settings[f"{channel_type.value}_channel"] = destination.id
        save_json(CONFIG_FILE, bot.settings)
        await interaction.response.send_message(
            f"{channel_type.name} channel set to {destination.mention}.", ephemeral=True
        )

    @app_commands.command(name="show", description="Show notification channel settings")
    @app_commands.guild_only()
    @admin_only()
    async def show_channels(self, interaction: discord.Interaction) -> None:
        settings = bot.guild_settings(interaction.guild_id)
        lines = []
        for kind in ("video", "playlist"):
            channel_id = settings.get(f"{kind}_channel")
            destination = interaction.guild.get_channel(channel_id) if isinstance(channel_id, int) else None
            lines.append(f"**{kind.title()}:** {destination.mention if destination else 'not set'}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="reset", description="Clear a channel setting")
    @app_commands.guild_only()
    @admin_only()
    @app_commands.choices(channel_type=VIDEO_OPTIONS)
    @app_commands.describe(channel_type="Video or playlist")
    async def reset_channel(
        self, interaction: discord.Interaction, channel_type: app_commands.Choice[str]
    ) -> None:
        bot.guild_settings(interaction.guild_id).pop(f"{channel_type.value}_channel", None)
        save_json(CONFIG_FILE, bot.settings)
        await interaction.response.send_message(
            f"{channel_type.name} channel setting cleared.", ephemeral=True
        )


bot.tree.add_command(ChannelGroup())


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
) -> None:
    if isinstance(error, app_commands.CheckFailure):
        message = "Only a server administrator can use this channel setting command."
    else:
        log.error("Slash command failed", exc_info=(type(error), error, error.__traceback__))
        message = "That command failed. Check the bot logs and try again."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Set the DISCORD_TOKEN environment variable before starting the bot.")
    bot.run(TOKEN)
