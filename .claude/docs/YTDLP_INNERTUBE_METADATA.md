# yt-dlp vs InnerTube: Metadata Capability Comparison

## Video metadata

| Field | InnerTube (`player` endpoint) | yt-dlp (flat/in_playlist) | yt-dlp (full extraction) |
|---|---|---|---|
| title | `videoDetails.title` | usually present | `title` |
| description | `microformat.description` (full) | absent | `description` |
| published_date | `microformat.uploadDate` (ISO 8601) | absent | `upload_date` (YYYYMMDD string) |
| tags | `videoDetails.keywords` | absent | `tags` (list) |
| category | `microformat.category` | absent | `categories[0]` |
| thumbnail | `microformat.thumbnail.thumbnails[]` | sometimes present | `thumbnail` (best URL) |
| duration | `videoDetails.lengthSeconds` | sometimes | `duration` (seconds) |
| view_count | `microformat.viewCount` | absent | `view_count` |
| like_count | **not in player response** — HTML scrape only | absent | `like_count` |
| channel name | `videoDetails.author` | absent | `channel` |
| channel_id | `videoDetails.channelId` | absent | `channel_id` |
| availability | inferred from `playabilityStatus.status` | absent | `availability` |

## Source (playlist / channel) metadata

| Field | InnerTube (`browse` endpoint) | yt-dlp (current, any sync) |
|---|---|---|
| title | `metadata.channelMetadataRenderer.title` / `playlistHeaderRenderer.title` | `title` |
| description | `metadata.channelMetadataRenderer.description` | `description` |
| thumbnail | `header.pageHeaderViewModel` avatar/banner | `thumbnail` (best URL) |
| tags | `channelMetadataRenderer.keywords` | `tags` (list) |
| modified_date | `microformat.updatedDateText` (playlists) | `modified_date` (YYYYMMDD) |
| subscriber_count | `sidebar.subscriberCountText` | `channel_follower_count` |
| video_count | `sidebar.videoCountText` | `playlist_count` |
| category | N/A for playlists/channels | N/A |
| published_date | N/A (not exposed by YouTube) | N/A |

## Summary

yt-dlp is an InnerTube client with HTML scraping bolted on. For the six fields title, description, published_date, tags, category, and thumbnail, **yt-dlp full extraction and a raw InnerTube `player` call are equivalent** — both get them from the same `player` response.

- **Direct InnerTube**: one POST per video, no yt-dlp overhead, no format/streaming data — but requires implementing the client yourself and handling PO tokens and `visitorData` headers.
- **yt-dlp full extraction**: battle-tested against YouTube's format churn, adds `like_count` and `comment_count` via HTML scraping of `ytInitialData`.

The limitation in ytac is not InnerTube vs yt-dlp — it is the `extract_flat: 'in_playlist'` param in `cli.py` that skips per-video page fetches during playlist sync. Removing flat extraction or calling `extract_info` per video during `sync` gives equivalent data from either approach.
