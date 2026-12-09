
import os
import json
import asyncio
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp

TOKEN = os.getenv("DISCORD_TOKEN")

CONFIG_FILE = Path("config.json")
STATE_FILE = Path("state.json")

CREATORS = {
    "Wemmbu": "https://www.youtube.com/@wemmbumc/videos",
    "FlameFrags": "https://www.youtube.com/@FlameFragsMC/videos",
    "ParrotX2": "https://www.youtube.com/@ParrotX2/videos",
    "Spoke": "https://www.youtube.com/@Spokeishere/videos",
}


def load_json(path):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2))


config = load_json(CONFIG_FILE)
state = load_json(STATE_FILE)


def get_server_config(guild_id):
    return config.setdefault(str(guild_id), {})


def get_latest_video(url):
    options = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "playlistend": 5,
        "ignoreerrors": True,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        data = ydl.extract_info(url, download=False)

    if not data:
        return None

    entries = data.get("entries") or []

    for video in entries:
        if video and video.get("id"):
            return {
                "id": video["id"],
                "title": video.get("title", "New upload"),
                "url": video.get("url") or
                       f"https://www.youtube.com/watch?v={video['id']}",
                "thumbnail": video.get("thumbnail"),
                "duration": video.get("duration"),
                "date": video.get("upload_date"),
            }

    return None


async def check_creator(creator):
    return await asyncio.to_thread(
        get_latest_video,
        CREATORS[creator]
    )


def make_embed(creator, video):
    embed = discord.Embed(
        title=video["title"],
        url=video["url"],
        color=discord.Color.blurple(),
    )

    embed.set_author(name=creator)

    if video.get("thumbnail"):
        embed.set_thumbnail(url=video["thumbnail"])

    if video.get("date"):
        date = video["date"]
        embed.add_field(
            name="Upload date",
            value=f"{date[:4]}-{date[4:6]}-{date[6:8]}",
            inline=True,
        )

    if video.get("duration") is not None:
        seconds = int(video["duration"])
        minutes, seconds = divmod(seconds, 60)
        embed.add_field(
            name="Duration",
            value=f"{minutes}:{seconds:02d}",
            inline=True,
        )

    embed.description = f"[Watch video]({video['url']})"
    return embed


intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print(f"Logged in as {bot.user}")
        print(f"Synced {len(synced)} slash commands.")
    except Exception as error:
        print(f"Command sync failed: {error}")


@bot.tree.command(name="check", description="Check YouTube creators for new uploads")
@app_commands.guild_only()
async def check(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)

    found = []

    for creator in CREATORS:
        try:
            video = await check_creator(creator)

            if video:
                found.append((creator, video))
        except Exception as error:
            print(f"Error checking {creator}: {error}")

    if not found:
        await interaction.followup.send(
            "I couldn't find any uploads. There may have been a YouTube error."
        )
        return

    for creator, video in found:
        await interaction.followup.send(
            embed=make_embed(creator, video)
        )


@bot.tree.command(name="channel", description="Configure notification channels")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def channel(interaction: discord.Interaction):
    await interaction.response.send_message(
        "Use `/channel-set` to configure your notification channels.",
        ephemeral=True,
    )


@bot.tree.command(name="channel-set", description="Set a notification channel")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(
    category="Choose video or playlist notifications",
    destination="Choose the Discord channel"
)
@app_commands.choices(category=[
    app_commands.Choice(name="Video", value="video"),
    app_commands.Choice(name="Playlist", value="playlist"),
])
async def channel_set(
    interaction: discord.Interaction,
    category: app_commands.Choice[str],
    destination: discord.TextChannel,
):
    if not destination.permissions_for(interaction.guild.me).send_messages:
        await interaction.response.send_message(
            "I can't send messages in that channel.",
            ephemeral=True,
        )
        return

    settings = get_server_config(interaction.guild_id)
    settings[f"{category.value}_channel"] = destination.id
    save_json(CONFIG_FILE, config)

    await interaction.response.send_message(
        f"{category.name} notifications will go to {destination.mention}.",
        ephemeral=True,
    )


@bot.tree.command(name="channel-show", description="Show notification channel settings")
@app_commands.guild_only()
async def channel_show(interaction: discord.Interaction):
    settings = get_server_config(interaction.guild_id)

    video_id = settings.get("video_channel")
    playlist_id = settings.get("playlist_channel")

    video = f"<#{video_id}>" if video_id else "Not set"
    playlist = f"<#{playlist_id}>" if playlist_id else "Not set"

    await interaction.response.send_message(
        f"**Video notifications:** {video}\n"
        f"**Playlist notifications:** {playlist}",
        ephemeral=True,
    )


@bot.tree.command(name="channel-reset", description="Reset a notification channel")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.choices(category=[
    app_commands.Choice(name="Video", value="video"),
    app_commands.Choice(name="Playlist", value="playlist"),
])
async def channel_reset(
    interaction: discord.Interaction,
    category: app_commands.Choice[str],
):
    settings = get_server_config(interaction.guild_id)
    settings.pop(f"{category.value}_channel", None)
    save_json(CONFIG_FILE, config)

    await interaction.response.send_message(
        f"{category.name} notification channel has been reset.",
        ephemeral=True,
    )


@bot.tree.command(name="creators", description="Show tracked YouTube creators")
@app_commands.guild_only()
async def creators(interaction: discord.Interaction):
    await interaction.response.send_message(
        "**Tracked creators:**\n" +
        "\n".join(f"• {name}" for name in CREATORS)
    )


@bot.tree.command(name="latest", description="Show the latest uploads")
@app_commands.guild_only()
async def latest(interaction: discord.Interaction):
    await interaction.response.defer(thinking=True)

    messages = []

    for creator in CREATORS:
        try:
            video = await check_creator(creator)
            if video:
                messages.append(
                    f"**{creator}:** [{video['title']}]({video['url']})"
                )
        except Exception as error:
            print(f"Error checking {creator}: {error}")

    await interaction.followup.send(
        "\n".join(messages) if messages else "No uploads found."
    )


@bot.tree.command(name="status", description="Show bot status")
@app_commands.guild_only()
async def status(interaction: discord.Interaction):
    await interaction.response.send_message(
        f"Online as **{bot.user}**.\n"
        f"Tracking {len(CREATORS)} creators."
    )


@bot.tree.command(name="test", description="Send a test notification")
@app_commands.guild_only()
async def test(interaction: discord.Interaction):
    settings = get_server_config(interaction.guild_id)
    channel_id = settings.get("video_channel")

    if not channel_id:
        await interaction.response.send_message(
            "Set a video channel first using `/channel-set`.",
            ephemeral=True,
        )
        return

    destination = interaction.guild.get_channel(channel_id)

    if not destination:
        await interaction.response.send_message(
            "That notification channel no longer exists.",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="Test notification",
        description="Your Unstable SMP notification bot is working!",
        color=discord.Color.green(),
    )

    await destination.send(embed=embed)
    await interaction.response.send_message(
        f"Test sent to {destination.mention}.",
        ephemeral=True,
    )


if not TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN environment variable.")

bot.run(TOKEN)
