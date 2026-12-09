
import os
import asyncio
import discord
from datetime import datetime, timezone

async def main():
    token = os.environ["DISCORD_TOKEN"]
    channel_id = int(os.environ["DISCORD_CHANNEL_ID"])
    role_id = os.environ.get("UPLOADS_ROLE_ID")

    intents = discord.Intents.none()
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        try:
            channel = await client.fetch_channel(channel_id)

            embed = discord.Embed(
                title="🎬 TEST NOTIFICATION",
                description=(
                    "Your Unstable SMP notification system is working!\n\n"
                    "This is a test message, not a real upload."
                ),
                color=discord.Color.blurple(),
                timestamp=datetime.now(timezone.utc)
            )

            embed.set_footer(
                text="Unstable SMP Upload Notifications"
            )

            await channel.send(
                content=f"<@&{role_id}>" if role_id else None,
                embed=embed,
                allowed_mentions=discord.AllowedMentions(roles=True)
            )

            print("Test notification sent successfully!")

        except Exception as error:
            print(f"Error: {error}")

        finally:
            await client.close()

    await client.start(token)

if __name__ == "__main__":
    asyncio.run(main())
