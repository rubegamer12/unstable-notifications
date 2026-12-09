
import yt_dlp

CHANNELS = {
    "Wemmbu": "https://www.youtube.com/@wemmbumc/videos",
    "FlameFrags": "https://www.youtube.com/@FlameFragsMC/videos",
    "ParrotX2": "https://www.youtube.com/@ParrotX2/videos",
    "Spoke": "https://www.youtube.com/@Spokeishere/videos",
}

options = {
    "quiet": True,
    "no_warnings": True,
    "extract_flat": True,
    "playlistend": 1,
}

for creator, url in CHANNELS.items():
    print(f"\nChecking {creator}...")

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            data = ydl.extract_info(url, download=False)

        entries = data.get("entries") or []

        if entries:
            video = entries[0]
            title = video.get("title", "Unknown title")
            video_id = video.get("id", "")

            print(f"Latest video: {title}")
            print(f"Link: https://www.youtube.com/watch?v={video_id}")
        else:
            print("No public videos found.")

    except Exception as error:
        print(f"Could not check channel: {error}")
