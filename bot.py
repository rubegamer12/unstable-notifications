"""Discord slash-command bot for Unstable SMP YouTube upload notices."""

import asyncio
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import discord
from discord import app_commands
from discord.ext import commands, tasks
import yt_dlp

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("unstable_notifications")
TOKEN = os.getenv("DISCORD_TOKEN")
CONFIG_FILE = Path(os.getenv("BOT_CONFIG_PATH", "config.json"))
STATE_FILE = Path(os.getenv("BOT_STATE_PATH", "state.json"))
POLL_MINUTES = 1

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
CREATOR_OPTIONS = [app_commands.Choice(name=name, value=name) for name in CREATORS]
RESET_OPTIONS = VIDEO_OPTIONS + [app_commands.Choice(name="Video ping role", value="role")]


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


def get_playlist_info(url: str) -> tuple[str, int, list[dict[str, str]]]:
    parsed = urlparse(url)
    allowed_hosts = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise ValueError("Use an HTTPS playlist URL from youtube.com.")
    if not parse_qs(parsed.query).get("list"):
        raise ValueError("That URL does not include a YouTube playlist ID (`list=`).")
    options = {
        "quiet": True, "no_warnings": True, "extract_flat": True,
        "playlistend": 50, "ignoreerrors": True, "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as youtube:
        data = youtube.extract_info(url, download=False)
    if not data:
        raise ValueError("YouTube did not return playlist information.")
    entries = []
    for entry in data.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        video_id = str(entry["id"])
        entries.append({
            "title": str(entry.get("title") or "Untitled video"),
            "url": str(entry.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}"),
        })
    total = int(data.get("playlist_count") or data.get("n_entries") or len(entries))
    return str(data.get("title") or "YouTube playlist"), total, entries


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
        self.check_locks = {creator: asyncio.Lock() for creator in CREATORS}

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
        async with self.check_locks[creator]:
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
                    role_id = self.guild_settings(guild.id).get("video_role")
                    role = guild.get_role(role_id) if isinstance(role_id, int) else None
                    try:
                        await destination.send(
                            content=role.mention if role else None,
                            embed=make_embed(creator, video),
                            allowed_mentions=discord.AllowedMentions(
                                roles=[role] if role else [], users=False, everyone=False
                            ),
                        )
                    except discord.HTTPException:
                        log.exception("Could not post an upload in guild %s", guild.id)
            self.state[creator] = latest["id"]
            save_json(STATE_FILE, self.state)
            return latest, len(new_videos), None

    @tasks.loop(minutes=POLL_MINUTES)
    async def upload_poll(self) -> None:
        await asyncio.gather(*(self.check_creator(creator) for creator in CREATORS))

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
@app_commands.choices(creator=CREATOR_OPTIONS)
@app_commands.describe(creator="Optionally check only one creator")
async def check(interaction: discord.Interaction, creator: str | None = None) -> None:
    await interaction.response.defer(thinking=True)
    lines = []
    selected_creators = [creator] if creator else list(CREATORS)
    results = await asyncio.gather(*(bot.check_creator(name) for name in selected_creators))
    for creator_name, (video, count, error) in zip(selected_creators, results):
        if error and error != "baseline":
            lines.append(f"**{creator_name}:** check failed; try again later.")
        elif video and count:
            lines.append(f"**{creator_name}:** found {count} new upload(s): [{video['title']}]({video['url']})")
        elif video and error == "baseline":
            lines.append(f"**{creator_name}:** latest recorded as the starting point: [{video['title']}]({video['url']})")
        elif video:
            lines.append(f"**{creator_name}:** no new upload. Latest: [{video['title']}]({video['url']})")
        else:
            lines.append(f"**{creator_name}:** no public videos found.")
    await interaction.followup.send("\n".join(lines))


@bot.tree.command(name="latest", description="Show each creator's latest video")
@app_commands.guild_only()
async def latest(interaction: discord.Interaction) -> None:
    await interaction.response.defer(thinking=True)
    async def latest_line(creator: str, url: str) -> str:
        try:
            videos = await asyncio.to_thread(get_recent_videos, url)
        except Exception:
            log.exception("Could not check %s", creator)
            return f"**{creator}:** unavailable right now."
        if videos:
            video = videos[0]
            return f"**{creator}:** [{video['title']}]({video['url']})"
        return f"**{creator}:** no public videos found."
    lines = await asyncio.gather(*(latest_line(name, url) for name, url in CREATORS.items()))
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
        "`/check` check all creators, or choose one creator\n"
        "`/latest` show latest videos\n`/creators` list tracked channels\n"
        "`/status` show bot status\n`/test` send a test message\n"
        "`/channel set` choose a channel and optional video ping role\n"
        "`/channel show` view settings\n`/channel reset` clear a setting\n"
        "`/playlist check` list videos from a YouTube playlist URL\n\n"
        "Playlist checks inspect a URL you provide; automatic playlist upload notifications are not implemented."
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class ChannelGroup(app_commands.Group):
    def __init__(self) -> None:
        super().__init__(name="channel", description="Configure notification channels")

    @app_commands.command(name="set", description="Set a video or playlist channel")
    @app_commands.guild_only()
    @admin_only()
    @app_commands.choices(channel_type=VIDEO_OPTIONS)
    @app_commands.describe(
        channel_type="Video or playlist", destination="Notification destination",
        ping_role="Optional role to mention for new video uploads",
    )
    async def set_channel(
        self, interaction: discord.Interaction, channel_type: app_commands.Choice[str],
        destination: discord.TextChannel, ping_role: discord.Role | None = None,
    ) -> None:
        if ping_role and channel_type.value != "video":
            await interaction.response.send_message(
                "Role pings apply to video uploads. Set the role with the Video channel option.",
                ephemeral=True,
            )
            return
        permissions = destination.permissions_for(interaction.guild.me)
        if not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                "I need Send Messages and Embed Links permissions in that channel.", ephemeral=True
            )
            return
        if ping_role:
            bot_member = interaction.guild.me
            can_mention_role = ping_role.mentionable or (
                bot_member and bot_member.guild_permissions.mention_everyone
            )
            if not can_mention_role:
                await interaction.response.send_message(
                    "Make that role mentionable, or give the bot permission to mention roles.",
                    ephemeral=True,
                )
                return
        settings = bot.guild_settings(interaction.guild_id)
        settings[f"{channel_type.value}_channel"] = destination.id
        if ping_role:
            settings["video_role"] = ping_role.id
        save_json(CONFIG_FILE, bot.settings)
        role_note = f" New video uploads will mention {ping_role.mention}." if ping_role else ""
        await interaction.response.send_message(
            f"{channel_type.name} channel set to {destination.mention}.{role_note}", ephemeral=True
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
        role_id = settings.get("video_role")
        role = interaction.guild.get_role(role_id) if isinstance(role_id, int) else None
        lines.append(f"**Video ping role:** {role.mention if role else 'not set'}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="reset", description="Clear a channel setting")
    @app_commands.guild_only()
    @admin_only()
    @app_commands.choices(channel_type=RESET_OPTIONS)
    @app_commands.describe(channel_type="Video, playlist, or video ping role")
    async def reset_channel(
        self, interaction: discord.Interaction, channel_type: app_commands.Choice[str]
    ) -> None:
        key = "video_role" if channel_type.value == "role" else f"{channel_type.value}_channel"
        bot.guild_settings(interaction.guild_id).pop(key, None)
        save_json(CONFIG_FILE, bot.settings)
        await interaction.response.send_message(
            f"{channel_type.name} setting cleared.", ephemeral=True
        )


bot.tree.add_command(ChannelGroup())


class PlaylistGroup(app_commands.Group):
    def __init__(self) -> None:
        super().__init__(name="playlist", description="Inspect YouTube playlists")

    @app_commands.command(name="check", description="List videos in a YouTube playlist")
    @app_commands.guild_only()
    @app_commands.describe(url="HTTPS YouTube playlist URL containing a list= ID")
    async def check_playlist(self, interaction: discord.Interaction, url: str) -> None:
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            title, total, entries = await asyncio.to_thread(get_playlist_info, url)
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else "YouTube couldn't load that playlist. Check the URL and try again."
            await interaction.followup.send(message, ephemeral=True)
            return
        if not entries:
            await interaction.followup.send("No public videos were returned for that playlist.", ephemeral=True)
            return
        shown = entries[:15]
        description = "\n".join(
            f"{index}. [{entry['title'][:180]}]({entry['url']})"
            for index, entry in enumerate(shown, start=1)
        )
        embed = discord.Embed(
            title=title[:256], description=description, color=discord.Color.blurple(), url=url
        )
        count_text = f"{total} video(s) reported"
        if total > len(shown):
            count_text += f" · showing the first {len(shown)}"
        embed.set_footer(text=count_text)
        await interaction.followup.send(embed=embed, ephemeral=True)


bot.tree.add_command(PlaylistGroup())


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
