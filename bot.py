
import os
import json
import asyncio
import discord
import yt_dlp

CHANNELS = {
    "Wemmbu": "https://www.youtube.com/@wemmbumc/videos",
    "FlameFrags": "https://www.youtube.com/@FlameFragsMC/videos",
    "ParrotX2": "https://www.youtube.com/@ParrotX2/videos",
    "Spoke": "https://www.youtube.com/@Spokeishere/videos",
}

STATE_FILE = "state.json"


def load_state():
    try:
        with open(STATE_FILE, "r") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as file:
        json.dump(state, file, indent=2)


def get_videos(url):
    options = {
        "extract_flat": True,
        "playlistend": 5,
        "quiet": True,
        "ignoreerrors": True,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        result = ydl.extract_info(url, download=False)

    if not result:
        return []

    return [
        video for video in (result.get("entries") or [])
        if video and video.get("id")
    ]


async def main():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = int(os.environ["DISCORD_CHANNEL_ID"])

    state = load_state()
    first_run = not bool(state)

    intents = discord.Intents.none()
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        print(f"Connected as {client.user}")

        try:
            channel = await client.fetch_channel(channel_id)

            for creator, url in CHANNELS.items():
                videos = await asyncio.to_thread(get_videos, url)

                if not videos:
                    print(f"Couldn't retrieve {creator}")
                    continue

                newest_id = videos[0]["id"]
                previous_id = state.get(creator)

                if first_run or not previous_id:
                    state[creator] = newest_id
                    continue

                new_videos = []

                for video in videos:
                    if video["id"] == previous_id:
                        break
                    new_videos.append(video)

                for video in reversed(new_videos):
                    video_id = video["id"]
                    title = video.get("title") or "New video"

                    embed = discord.Embed(
                        title=f"🎬 {title}",
                        url=f"https://www.youtube.com/watch?v={video_id}",
                        description=f"**{creator}** just uploaded a new video!",
                        color=discord.Color.blurple()
                    )

                    embed.set_thumbnail(
                        url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
                    )

                    embed.set_footer(
                        text="Unstable SMP Upload Notifications"
                    )

                    role_id = os.environ.get("UPLOADS_ROLE_ID")
await channel.send(
    content=f"<@&{role_id}>" if role_id else None,
    embed=embed,
    allowed_mentions=discord.AllowedMentions(roles=True)
)

                state[creator] = newest_id

            save_state(state)
            print("Upload check completed!")

        except Exception as error:
            print(f"Error: {error}")

        finally:
            await client.close()

    await client.start(token)


if __name__ == "__main__":
    asyncio.run(main())
