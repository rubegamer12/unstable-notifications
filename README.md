# Unstable Notifications

A `discord.py` 2.x bot that checks the YouTube channels for Wemmbu, FlameFrags, ParrotX2, and Spoke. It supports Discord slash commands and per-server channel settings. While running, it checks all four creators concurrently once a minute.

## Commands

- `/check` checks all creators, or a selected creator, now and posts new videos to configured video channels.
- `/latest` lists the latest public video from each creator.
- `/creators` lists the tracked creators.
- `/status` shows the bot and this server's video destination.
- `/test` sends a test embed to the configured video channel (or a selected playlist channel).
- `/help` shows command help.
- `/channel set` selects a Video or Playlist channel; when setting Video, you can optionally choose a ping role.
- `/channel show` displays both settings.
- `/channel reset` clears a selected setting, including the video ping role.
- `/playlist check` reads a YouTube playlist URL you provide and lists up to 15 video titles.

For example, use `/playlist check` and paste a playlist link such as `https://www.youtube.com/playlist?list=...`. The command reports the playlist title and video count, then shows the first 15 titles. It does not save that playlist or send automatic playlist notifications.

Only server administrators can use any `/channel` command. Optional role mentions apply to new video uploads. Make the role mentionable, or give the bot permission to mention roles. Playlist channel settings are saved, and `/test` can send a test there if selected. `/playlist check` inspects a YouTube playlist URL on demand; automatic playlist upload notifications are not implemented because no playlist sources are configured.

## Discord setup

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create or select your application and add a bot user.
2. Under **Installation**, enable Guild Install and include the `bot` and `applications.commands` scopes. The `applications.commands` scope makes slash commands available.
3. Give it **View Channels**, **Send Messages**, and **Embed Links** permissions. Install it to your server, then make sure it can access the channel you select. If you want role pings, make the chosen role mentionable or allow the bot to mention roles.
4. Set the token from the Bot page as the `DISCORD_TOKEN` environment variable on the host. Keep it private. If it was ever posted publicly, reset it in the Developer Portal.
5. Start the bot below. Slash commands are synced on startup; Discord can take a short time to display newly synced global commands.

You do not type commands into the Developer Portal. Install the application with the scopes above, then use commands in your server.

## Run the bot

Python 3.10 or newer is recommended.

```bash
python -m pip install -r requirements.txt
```

Set `DISCORD_TOKEN` in your host's environment, then run:

```bash
python bot.py
```

Keep this process running on a computer or hosting service that stays online. Use a service manager or the provider's always-on process feature to restart it if needed. The bot writes `config.json` for server channel and optional role choices and `state.json` for the latest video IDs. Back up or mount persistent storage for those files if your host replaces its filesystem on restart. Run one bot instance so state writes and notifications do not race.

`BOT_CONFIG_PATH` and `BOT_STATE_PATH` can optionally point to persistent file locations. The bot uses atomic file replacement and stops with an error if an existing JSON file is malformed, rather than silently replacing saved settings.

## GitHub Actions

GitHub Actions is useful for finite tasks, such as the manual creator-status report and manual test-message workflow included here. If you use the test-message workflow, add `DISCORD_TOKEN` and `DISCORD_CHANNEL_ID` under **Settings → Secrets and variables → Actions → New repository secret**. `UPLOADS_ROLE_ID` is optional for that workflow. Actions exposes secrets only to its workflow run; they are not automatically available to a separate always-on host.

**GitHub Actions cannot keep the Discord slash-command listener connected continuously.** A scheduled workflow starts a temporary job and then stops. The old scheduled and manual workflows that ran the upload checker were removed so they would not compete with the continuously running bot or write `state.json` at the same time. The live bot polls once a minute and checks creators concurrently.

Never put bot tokens in source files, commits, screenshots, or chat messages. Use environment variables on the host and repository secrets for Actions.
