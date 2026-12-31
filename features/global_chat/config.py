from core.enums.global_chat import QueuePriority

#                       THIS FILE INCLUDES THE VALUES THAT TUNE THE GLOBAL-CHAT.
#       Everything that is a number of seconds, a count or a limit lives here, so it is easy to adjust later.


# Retention of the message tracking
RETENTION_DAYS: int = 60  # messages older than this are deleted
RETENTION_INTERVAL_MINUTES: int = 60  # how often the job that does it runs
RETENTION_BATCH_SIZE: int = 1000  # rows deleted per statement, so a big clean-up never locks the table for long
RETENTION_BATCH_PAUSE_SECONDS: float = 0.5  # pause between two batches

# Delivery queue
QUEUE_WORKERS: int = 64  # deliveries that run at the same time (the HTTP connector of discord.py allows 100 connections)
QUEUE_MAX_ATTEMPTS: int = 4  # tries of one delivery that failed for a reason that may pass (a Discord hiccup)
QUEUE_RETRY_BASE_SECONDS: float = 1.0  # wait before the second try, doubled for each further one
QUEUE_RETRY_MAX_SECONDS: float = 30.0
QUEUE_MAX_RATE_LIMIT_WAITS: int = 8  # how often one delivery may be sent back by a 429 before it is given up
QUEUE_FORBIDDEN_STRIKES: int = 3  # deliveries of a server in a row that get a 403 before the server is disabled
QUEUE_MAX_PENDING: int = 20_000  # unfinished deliveries; above it the intake slows down
QUEUE_MAX_ETA_SECONDS: float = 30.0  # estimated time to process the queue; above it the intake slows down
QUEUE_THROUGHPUT_WINDOW_SECONDS: float = 30.0  # the time the throughput (deliveries per second) is averaged over
QUEUE_LATENCY_SAMPLES: int = 1000  # how many finished messages the latency percentiles are made of

QUEUE_ACCENT_COLOUR: int = 0x4BCFFA  # the bar at the side of the message that shows the queue
QUEUE_BUSY_ACCENT_COLOUR: int = 0xFECA57  # ... yellow while it is busy (see `QUEUE_BUSY_ETA_SECONDS`) ...
QUEUE_FULL_ACCENT_COLOUR: int = 0xEE5253  # ... and red once it is so full that new messages are held back
QUEUE_BUSY_ETA_SECONDS: float = 10.0  # the queue message turns yellow when the estimated time is longer than this ...
QUEUE_BUSY_PENDING: int = 5_000  # ... or when this many deliveries wait (red: `QUEUE_MAX_ETA_SECONDS` / `QUEUE_MAX_PENDING`)
QUEUE_LOAD_IMAGE_URL: str = "https://i.imgur.com/B9rwOjb.png"  # the picture beside "load & speed" in the queue message
QUEUE_MESSAGE_IMAGE_URL: str = "https://i.imgur.com/JgVSF4F.png"  # ... and beside "your messages"
QUEUE_OWN_MESSAGES_SHOWN: int = 5  # messages of a user that the queue message lists at most

# How long (seconds) a delivery of a priority is held back in favour of more important ones. The queue orders by
# `time of arrival + delay`, so a low priority gives way to newer important items - but only up to this delay (aging).
PRIORITY_DELAY_SECONDS: dict[QueuePriority, float] = {
    QueuePriority.MODERATION_DELETE: 0.0,  # moderation deletions
    QueuePriority.ANNOUNCEMENT_HIGH: 0.2,  # announcements (high)
    QueuePriority.USER_MESSAGE: 0.5,  # user messages
    QueuePriority.SERVER_JOIN: 1.5,  # server joins
    QueuePriority.OWN_EDIT_DELETE: 2.5,  # edits and deletions of the users
    QueuePriority.ANNOUNCEMENT_MEDIUM: 6.0,  # announcements (medium)
    QueuePriority.ANNOUNCEMENT_LOW: 12.0,  # announcements (low)
    QueuePriority.EVENT: 30.0,  # automated events
    QueuePriority.SHOWCASE: 60.0,  # server showcases
}

# Server statistics (member and bot counts for the headers, the welcome message, the showcase, ...)
STATS_REFRESH_INTERVAL_SECONDS: int = 300  # how often all servers are counted again (they are spread over the spread below)
STATS_REFRESH_SPREAD_SECONDS: float = 120.0  # the time one round takes: one server after the other, with some jitter
DESCRIPTION_LOAD_PAUSE_SECONDS: float = 0.2  # between two servers that are asked for their description at the start

# Message store (write-behind)
STORE_FLUSH_INTERVAL_SECONDS: float = 1.0  # how long a new message or copy waits in memory before it is written
STORE_MAX_BUFFERED_ROWS: int = 100_000  # a database that is unreachable cannot grow the buffer beyond this
LATEST_MESSAGES_KEPT: int = 20  # the newest messages are remembered: who wrote right above the next one
PLAIN_GROUP_SECONDS: int = 420  # within this time Discord shows name and picture once for what one author writes

# Cooldowns (see `features.global_chat.safety.cooldown`)
USER_COOLDOWN_SECONDS: float = 3.0  # between two messages of one user
SERVER_COOLDOWN_SECONDS: float = 1.0  # between two messages from one server

DUPLICATE_WINDOW_SECONDS: float = 300.0  # a message that is exactly the one the same user sent before: turned down this long
DUPLICATE_OTHER_USER_WINDOW_SECONDS: float = 60.0  # ... one that is exactly the message right before it, of anybody
DUPLICATE_MIN_DIGITS: int = 3  # digits a number at the start or the end of a message needs to count as a random one
DUPLICATE_MIN_DIGITS_STUCK: int = 5  # ... when it sticks to the last word ("spam48291"), where names like rtx3080 exist
DUPLICATE_MIN_WORDS: int = 3  # words the message needs without such numbers ...
DUPLICATE_MIN_LETTERS: int = 12  # ... and letters in them

HINT_COOLDOWN_SECONDS: float = 10.0  # a user gets at most one hint (cooldown, blocked message, ...) in this time
HINT_LIFETIME_SECONDS: int = 8  # hints delete themselves after this long
COOLDOWN_PRUNE_EVERY: int = 2000  # cooldowns that ran out are forgotten after this many checks, so memory stays small

# Messages
MESSAGE_MAX_LENGTH: int = 1000  # characters of the text of a message (mentions resolved); a longer one is not passed on

MENU_ACCENT_COLOUR: int = 0x778CA3  # the bar at the side of the menus

# Sizes of the thumbnails beside a text in the container design
MESSAGE_AVATAR_SIZE: int = 1  # the picture of the author
MESSAGE_COMPACT_AVATAR_SIZE: int = 4  # the picture of the author in the compact container design
MESSAGE_THUMBNAIL_SIZE: int = 4  # every other one: the picture of a server or of a shared page
RANK_THUMBNAIL_SIZE: int = 4  # not in a message: the picture of a rank on the page of the ranks

# Picture of the author of a message: round, its edge soft, their online status on it
STATUS_AVATAR_FILENAME: str = "avatar.webp"  # the file that goes with a message
AUTHOR_AVATAR_PIXELS: int = 256  # sides of the picture of an author, plain or with the status (sharp when shown large)
STATUS_AVATAR_CACHE_SIZE: int = 1000  # kept per avatar and status: the picture in its two shapes (up to 70 KB)
STATUS_AVATAR_TIMEOUT_SECONDS: float = 3.0  # longer than this: the plain picture is shown, the message goes on
STATUS_AVATAR_EDGE_SOFTNESS: float = 2.0  # how softly its round edge fades out, in pixels of the picture (0: hard)
STATUS_BADGE_SIZE: float = 8.5  # how wide the status badge is on a picture 32 wide (Discord's own one: 10)

EMBED_GALLERY_MAX: int = 4  # pictures of one message that are shown inside its embed (Discord shows four in a grid)
MEDIA_MAX_FILES: int = EMBED_GALLERY_MAX  # files a user may upload with one message: no more than the embed can show

EMBED_FOOTER_NAME_LIMIT: int = 30  # characters of a server name in the footer of a message
RULES_ACCENT_COLOUR: int = 0xEE5253  # the bar at the side of the built-in rules
RULES_IMAGE_URL: str = "https://i.imgur.com/zInbhua.png"  # the picture at the bottom of the built-in rules

# Closing the chat for a while
CLOSURE_MIN_SECONDS: int = 60  # a chat is closed (or opened later) for at least this long
CLOSURE_MAX_DAYS: int = 30  # ... and at most this long
CLOSURE_CHECK_INTERVAL_SECONDS: float = 30.0  # how often it is looked at whether a closed chat is to open again
CLOSURE_REASON_MAX_LENGTH: int = 200  # characters of the reason an admin gives
CLOSURE_CONFIRM_TIMEOUT_SECONDS: float = 120.0  # how long an admin has to confirm that a lock is overwritten
LOCK_ACCENT_COLOUR: int = 0xEE5253  # the bar at the side of the message that says the chat was locked
UNLOCK_ACCENT_COLOUR: int = 0x10AC84  # ... and of the one that says it was opened again (the green that goes with that red)

# Commands of bots with a prefix (".help", "!ping", ...) are left to those bots
# what such a command starts with (left out: `* _ ~ ` : @ # < /`, which mean something in a message of their own)
COMMAND_PREFIX_SYMBOLS: str = "!?.,;$%&+->"
COMMAND_MIN_LETTERS: int = 2  # letters right behind the symbol (so ";D", ">w<" and "-_-" are no commands)

# Message path
INTAKE_WAIT_SECONDS: float = 10.0  # how long a message waits for room in an overfull queue before it is turned away
INTAKE_POLL_SECONDS: float = 0.5  # how often it looks again meanwhile
RESUME_MAX_AGE_SECONDS: int = 600  # after a restart only messages younger than this are sent on; older ones are given up

# Verification of a new user
RULES_VERSION: int = 1  # raise it when the rules change: everybody is asked to accept them again
RULES_TEMPLATE_MAX_TEXT: int = 2600  # characters the rules may have (the prompt around them needs the rest of the message)
RULES_TEMPLATE_MAX_COMPONENTS: int = 25  # components rules made of a container may have (a message holds 40)
RULES_EMBED_MAX_COUNT: int = 7  # embeds rules made of embeds may have (a message holds 10: the prompt needs three of them)
RULES_EDITOR_TIMEOUT_SECONDS: float = 900.0  # how long the buttons that replace the rules keep working
VERIFICATION_TIMEOUT_SECONDS: float = 600.0  # how long the prompt for the first message waits for an answer

# The settings of a user (`/global-chat`) and the menus
NICKNAME_MIN_LENGTH: int = 2
RANK_NAME_MAX_LENGTH: int = 20  # a name of one's own for a rank (its column holds as many)
NICKNAME_CHANGE_WAIT_DAYS: int = 7  # between two nicknames of a user (ranks will shorten it, see `UserPreferences`)
NICKNAME_RESERVED_PARTS: tuple[str, ...] = ("clank", "globalchat", "globalteam")  # names that make a user look like staff
# ... and those none of its words may be
NICKNAME_RESERVED_WORDS: frozenset[str] = frozenset({"system", "admin", "administrator", "moderator"})
SETTINGS_TIMEOUT_SECONDS: float = 900.0  # how long the buttons of the settings keep working (as long as in the builders)
MENU_TIMEOUT_SECONDS: float = 900.0  # how long the menus of `/global-chat` and `/global-chat-setup` keep working

# Experience and levels (`features.global_chat.levels`)
XP_PER_MESSAGE_MIN: int = 15  # a message is worth a random amount of experience between this ...
XP_PER_MESSAGE_MAX: int = 25  # ... and this
XP_COOLDOWN_SECONDS: float = 30.0  # a message gives experience only this long after the last one that did
XP_MIN_CHARS: int = 2  # letters and digits a message needs to give experience (one with a file or a sticker always does)
XP_CURVE_BASE: int = 100  # from level n to n + 1 it takes `base + linear * n + square * n²` experience, rounded
XP_CURVE_LINEAR: int = 6
XP_CURVE_SQUARE: float = 0.2
MAX_LEVEL: int = 250  # experience is counted on after it, the level stays
XP_FLUSH_INTERVAL_SECONDS: float = 5.0  # how long new experience waits in memory before it is written
XP_DAY_RETENTION_DAYS: int = 90  # the numbers of single days (leaderboards of the last 14 days) are kept this long
LEVEL_CARD_FILENAME: str = "level.webp"  # the picture of the level card that goes with the screen

# Ranks (the ranks themselves are in `features.global_chat.levels.ranks`): what a rank perk needs
LEVEL_CARD_COLOUR_LEVEL: int = 10  # a colour of one's own for the level card: from this level on ("Chatter")
RANK_NAME_LEVEL: int = 200  # a name of one's own for one's rank: from this level on ("Legend")
MESSAGE_COLOUR_LEVEL: int = 50  # a colour of one's own for the bar of one's messages: from this level on ("Veteran")
# the colours to choose from for it: the name of its text, the sign it has in the list and the colour
MESSAGE_COLOURS: tuple[tuple[str, str, int], ...] = (
    ("red", "🟥", 0xE74C3C),
    ("orange", "🟧", 0xE67E22),
    ("yellow", "🟨", 0xF1C40F),
    ("green", "🟩", 0x2ECC71),
    ("blue", "🟦", 0x3498DB),
    ("purple", "🟪", 0x9B59B6),
    ("brown", "🟫", 0x8D6E63),
    ("black", "⬛", 0x23272A),
    ("white", "⬜", 0xECF0F1),
)
RANK_PATH_FILENAME: str = "ranks.webp"  # the picture of the way through the ranks that goes with their page
RANK_ICON_TIMEOUT_SECONDS: float = 3.0  # longer than this: the level card is drawn without the picture of the rank

# The profile of a server
SERVER_DESCRIPTION_MAX_LENGTH: int = 100  # characters of the description a server writes about itself
SHOWN_DESCRIPTION_MAX_LENGTH: int = 120  # characters of a description in a message (Discord's own allow this many)
WEBHOOK_AVATAR_PIXELS: int = 256  # the size of the picture a server gives the webhook of its chat

# Mentions, replies, edits and deletes
MENTION_DM_COOLDOWN_SECONDS: float = (
    30.0  # a user is told about a mention at most this often (so nobody can be flooded with DMs)
)
MENTION_DM_PACING_SECONDS: float = 1.0  # pause between two DMs of the notification worker
MENTION_DM_MAX_QUEUED: int = 500  # waiting notifications; more are dropped (they are a courtesy, never a duty)
MENTION_DM_MAX_PER_MESSAGE: int = 3  # users one message can tell about a mention (a message with 20 mentions is no tool)
REPLY_EXCERPT_LENGTH: int = 120  # characters of the quote of the message that is answered
REPLY_NAME_LIMIT: int = 80  # characters of the name of the answered user in the title of the field of an answer
EDIT_WINDOW_SECONDS: int = 3600  # a message can be edited for this long (deleting is possible for as long as it is kept)
RECENT_MESSAGES_SHOWN: int = 25  # messages offered in the list of `/global-chat` (a dropdown holds no more)
CHOICE_RELATIVE_HOURS: int = 24  # up to this age the autocomplete says "3 hours ago", from then on it names the day and time
CHOICE_DATE_FORMAT: str = "%d.%m.%Y %H:%M"  # ... like this (an autocomplete is plain text: no Discord timestamps)
CHOICE_TIMEZONE: str = "Europe/Berlin"  # ... in this time zone

# Media
MEDIA_MAX_BYTES: int = (
    8 * 1024 * 1024
)  # one file; every server gets its own upload, so this is kept well below Discord's limit
MEDIA_MAX_TOTAL_BYTES: int = 20 * 1024 * 1024  # all files of one message together
MEDIA_DOWNLOAD_TIMEOUT_SECONDS: float = 20.0  # how long the download of the attachments of one message may take

SPOILER_PREFIX: str = "SPOILER_"  # the name of a file that was sent as a spoiler starts with this
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"})
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})

# Link previews
LINK_PREVIEW_TIMEOUT_SECONDS: float = 1.5  # a preview that takes longer is left out: a message is never held back for one
LINK_MAX_CARDS: int = 3  # links of one message that get a preview
YOUTUBE_API_URL: str = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_MAX_BYTES: int = 64 * 1024  # an answer of the API is a few hundred bytes; more than this is not read
LINK_TITLE_MIN_CHARS: int = 10  # a title is a link only if at least this much of it fits next to the address

LINK_TITLE_MAX_CHARS: int = 100  # a longer title of a page is cut (it should stay about one line)

# the plain design shows a link and an invite the way Discord's own preview does
LINK_DESCRIPTION_MAX_CHARS: int = 300  # what a page says about itself (Discord cuts it too)
LINK_CARD_COLOUR: int = 0x4E5058  # the bar at the side of a link whose site names no colour
LINK_YOUTUBE_COLOUR: int = 0xFF0000

# the custom design (a template of the container or embed builder)
CUSTOM_MIN_MESSAGE_CHARS: int = 1000  # a template must leave the text of a message at least this much room
CUSTOM_LINKS_MAX_CHARS: int = 900  # what the links and invites of a message take at most
CUSTOM_LINKS_MIN_CHARS: int = 80  # with less room they are left out

# A site that keeps our requests out (the GIF picker of Discord sends links to one) is looked at through Discord: it
# unfurls every link of a message itself and puts the result into the embeds of the message - a moment after it was sent.
LINK_EMBED_WAIT_HOSTS: frozenset[str] = frozenset({"klipy.com"})  # whose links are waited for ...
LINK_EMBED_WAIT_SECONDS: float = 1.5  # ... this long at most (any other link: only what is there already is used)
LINK_EMBED_POLL_SECONDS: float = 0.1  # how often it is looked

LINK_MAX_HTML_BYTES: int = 256 * 1024  # how much of a page is read to find its title and picture
LINK_MAX_REDIRECTS: int = 3
LINK_CACHE_SECONDS: float = 600.0  # a link that was looked at is not fetched again for this long
LINK_CACHE_SIZE: int = 512  # links remembered

# Invite cards
INVITE_MAX_CARDS: int = 2  # invites of one message that get a card
INVITE_CACHE_SECONDS: float = 600.0
INVITE_NEGATIVE_CACHE_SECONDS: float = 300.0  # an invite that does not work is not looked up again for this long
INVITE_LOOKUP_COOLDOWN_SECONDS: float = 5.0  # a user can make the bot look up new invites this often (against abuse)

# Channel description with live statistics
TOPIC_UPDATE_INTERVAL_SECONDS: int = (
    2700  # how often the descriptions are written again (Discord allows about 2 per 10 minutes)
)
TOPIC_UPDATE_SPREAD_SECONDS: float = 900.0  # the time one round takes: server after server, so the edits are no burst
MAX_TOPIC_LENGTH: int = 1024  # characters of the description of a text channel

# Welcome message
WELCOME_AWAY_HOURS: int = 24  # a server that left is announced again only if it was away this long (and others came)
WELCOME_ACCENT_COLOUR: int = 0x20BF6B  # the bar at the side of the announcement that tells all servers about a newcomer
INTRO_ACCENT_COLOUR: int = 0x7BED9F  # the bar at the side of the introduction the newcomer reads in its own channel
BANNER_URL: str | None = "https://i.imgur.com/JkT98BM.png"
"""The picture under the introduction of a new server and under the first-message prompt of a new user, `None` for none. It
has to be a link that does not run out: the link of an attachment that was sent in a Discord message stops working after a
while (and Discord refuses the whole message then)."""

# Verification of a new user
VERIFICATION_ACCENT_COLOUR: int = 0x7BED9F  # the bar at the side of the prompt a new user gets
