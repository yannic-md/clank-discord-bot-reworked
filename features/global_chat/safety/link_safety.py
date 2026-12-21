import difflib
import ipaddress
import logging
import re
from collections.abc import Callable
from logging import Logger
from urllib.parse import urlsplit

from discord import Message

from core.i18n.translator import translate
from features.global_chat.common.registry import GuildConfig
from features.global_chat.safety.guards import Verdict

logger: Logger = logging.getLogger("discord")

# Full links (with a scheme or `www.`) and bare addresses such as `grabify.link/abc`, which Discord makes clickable as well.
_LINK = re.compile(r"https?://\[[0-9a-f:.]+][^\s<>()\[\]|]*|(?:https?://|www\.)[^\s<>()\[\]|]+", re.IGNORECASE)
_BARE = re.compile(r"(?<![@\w.-])((?:[a-z0-9-]{1,63}\.)+[a-z][a-z0-9-]{1,23})(?=[/\s:?#,;!)\]]|\.(?:\s|$)|$)", re.IGNORECASE)

# Sites that exist to find out the address of whoever clicks, or to steal accounts. A local list that anybody can read, not a
# service: no address of a user is sent anywhere. The Global-Team can add more at run time (`LinkSafety.block`).
BLOCKED_DOMAINS: frozenset[str] = frozenset(
    {
        "grabify.link",
        "leancoding.co",
        "stopify.co",
        "freegiftcards.co",
        "joinmy.site",
        "curiouscat.club",
        "catsnthings.fun",
        "catsnthings.com",
        "iplogger.org",
        "iplogger.com",
        "iplogger.ru",
        "iplogger.co",
        "2no.co",
        "yip.su",
        "ipgrabber.ru",
        "blasze.tk",
        "blasze.com",
        "bmwforum.co",
        "quickmessage.us",
        "spottyfly.com",
        "ps3cfw.com",
        "gyazo.nl",
        "lovebird.guru",
        "datauth.xyz",
        "discordgift.site",
        "discord-nitro.gift",
        "dlscord.gift",
    }
)
# Sites that are no scam but do not belong in a chat that every server reads: what they are about is private (a place, a
# person, a payment), unfit for the many ages in it, or a way to pass files and data on without anybody looking. The value is
# the reason (`global_chat.link.reason.<reason>`). The Global-Team cannot lift these: they are rules of the chat.
RESTRICTED_DOMAINS: dict[str, str] = {
    # a person's profile
    "instagram.com": "social",
    "instagr.am": "social",
    "ig.me": "social",
    "facebook.com": "social",
    "fb.com": "social",
    "fb.me": "social",
    "fb.watch": "social",
    "m.me": "social",
    "messenger.com": "social",
    "snapchat.com": "social",
    "linkedin.com": "social",
    # a place
    "maps.app.goo.gl": "location",
    "maps.apple.com": "location",
    "openstreetmap.org": "location",
    "osm.org": "location",
    "waze.com": "location",
    "what3words.com": "location",
    "w3w.co": "location",
    "life360.com": "location",
    "glympse.com": "location",
    "mapquest.com": "location",
    "wego.here.com": "location",
    "share.here.com": "location",
    # other messengers: invites to them are advertising for them, and a way out of the chat
    "whatsapp.com": "messenger",
    "wa.me": "messenger",
    "t.me": "messenger",
    "telegram.me": "messenger",
    "telegram.org": "messenger",
    "telegram.dog": "messenger",
    "telesco.pe": "messenger",
    # money
    "paypal.me": "payment",
    "cash.app": "payment",
    "venmo.com": "payment",
    "revolut.me": "payment",
    # files anybody can put up without an account and nobody checks
    "mega.nz": "filehost",
    "mega.io": "filehost",
    "mega.co.nz": "filehost",
    "mediafire.com": "filehost",
    "gofile.io": "filehost",
    "wetransfer.com": "filehost",
    "we.tl": "filehost",
    "file.io": "filehost",
    "transfer.sh": "filehost",
    "catbox.moe": "filehost",
    "pixeldrain.com": "filehost",
    "sendspace.com": "filehost",
    "1fichier.com": "filehost",
    "krakenfiles.com": "filehost",
    "anonfiles.com": "filehost",
    "zippyshare.com": "filehost",
    "uploadhaven.com": "filehost",
    "workupload.com": "filehost",
    "filedropper.com": "filehost",
    "bayfiles.com": "filehost",
    "filemail.com": "filehost",
    # adult content
    "e621.net": "adult",
    "e-hentai.org": "adult",
    "exhentai.org": "adult",
    "gelbooru.com": "adult",
    "hanime.tv": "adult",
    "fakku.net": "adult",
    "literotica.com": "adult",
    "8muses.com": "adult",
    "motherless.com": "adult",
    "beeg.com": "adult",
    "tube8.com": "adult",
    "tnaflix.com": "adult",
    "hclips.com": "adult",
}
# ... by the name of the site, whatever the ending of the address is (such sites change it often, and have many mirrors)
RESTRICTED_LABELS: dict[str, str] = {
    "doxbin": "doxxing",
    "pastebin": "paste",
    "stake": "gambling",
    "pornhub": "adult",
    "xvideos": "adult",
    "xnxx": "adult",
    "xhamster": "adult",
    "redtube": "adult",
    "youporn": "adult",
    "spankbang": "adult",
    "eporner": "adult",
    "chaturbate": "adult",
    "stripchat": "adult",
    "bongacams": "adult",
    "livejasmin": "adult",
    "cam4": "adult",
    "onlyfans": "adult",
    "fansly": "adult",
    "nhentai": "adult",
    "rule34": "adult",
    "brazzers": "adult",
}
RESTRICTED_ENDINGS: dict[str, str] = {".xxx": "adult", ".porn": "adult", ".sex": "adult", ".adult": "adult"}
# Sites that are fine except for one part: the paths of a link that give them away, by the name of the site (google.com/maps,
# google.de/maps ...), and the subdomains that are such a part (maps.google.com)
RESTRICTED_PATHS: dict[str, tuple[tuple[str, ...], str]] = {
    "google": (("/maps", "/earth"), "location"),
    "bing": (("/maps",), "location"),
    "yandex": (("/maps",), "location"),
    "paypal": (("/paypalme",), "payment"),
}
RESTRICTED_SUBDOMAINS: dict[str, tuple[frozenset[str], str]] = {"google": (frozenset({"maps", "earth"}), "location")}
# Shorteners hide where a link leads, so a harmful target cannot be told by its address.
SHORTENERS: frozenset[str] = frozenset(
    {
        "bit.ly",
        "tinyurl.com",
        "goo.gl",
        "ow.ly",
        "is.gd",
        "v.gd",
        "cutt.ly",
        "rb.gy",
        "shorturl.at",
        "tiny.cc",
        "buff.ly",
        "rebrand.ly",
        "bit.do",
        "t.ly",
        "s.id",
        "shorte.st",
        "adf.ly",
        "lnkd.in",
    }
)
# Whoever pretends to be one of these is a phisher: the real sites are on this list, everything that looks like them is not.
OFFICIAL_DOMAINS: frozenset[str] = frozenset(
    {
        "discord.com",
        "discord.gg",
        "discord.gift",
        "discord.media",
        "discord.new",
        "discord.co",
        "discordapp.com",
        "discordapp.net",
        "discordstatus.com",
        "discordcdn.com",
        "dis.gd",
        "steamcommunity.com",
        "steampowered.com",
        "steamstatic.com",
        "steamgames.com",
        "steam-chat.com",
    }
)
OFFICIAL_LABELS: tuple[str, ...] = ("discord", "discordapp", "steamcommunity", "steampowered")
# An official address inside a longer one (`discord.com.evil.example`, `steamcommunity.com-login.xyz`): what is read first is
# the real Discord, what counts is the end. Whoever writes the official address at the start of somebody else's is a phisher.
_OFFICIAL_NAMES: str = "|".join(sorted(map(re.escape, OFFICIAL_DOMAINS)))
_OFFICIAL_PATTERN: str = rf"(?:^|\.)(?:{_OFFICIAL_NAMES})(?=[.\-])"  # (the names are put in: no fixed pattern to inspect)
_OFFICIAL_INSIDE = re.compile(_OFFICIAL_PATTERN)
SCAM_WORDS: tuple[str, ...] = ("nitro", "gift", "free", "airdrop", "promo", "giveaway", "claim", "verify")
LOOKALIKE_RATIO: float = 0.85
_HOMOGLYPHS = str.maketrans({"0": "o", "1": "l", "!": "i", "3": "e", "4": "a", "5": "s", "$": "s", "-": ""})
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "ac", "edu"})


def host_of(link: str) -> str | None:
    """The host of a link (lower case, without `www.`, a user name or a port), or `None` if there is none."""
    candidate: str = link if "//" in link else f"//{link}"
    try:
        hostname = urlsplit(candidate).hostname
    except ValueError:
        return None
    if not hostname:
        return None
    host: str = hostname.strip().rstrip(".").lower()
    return host.removeprefix("www.") or None


def registered_domain(host: str) -> str:
    """The domain a site is registered under: `login.example.com` gives `example.com`."""
    labels: list[str] = host.split(".")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def path_of(link: str) -> str:
    """The path of a link (`/maps/place/x`), or an empty text if it has none."""
    candidate: str = link if "//" in link else f"//{link}"
    try:
        return urlsplit(candidate).path
    except ValueError:
        return ""


def links_in(text: str) -> list[str]:
    """All the links and bare addresses in a text, as they were written (with their path), in order of appearance."""
    found: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for match in _LINK.finditer(text):
        spans.append(match.span())
        found.append((match.start(), match.group(0).rstrip(".,;:!?'\"")))

    for match in _BARE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        end: int = next((position for position in range(match.end(), len(text)) if text[position].isspace()), len(text))
        found.append((match.start(1), text[match.start(1) : end].rstrip(".,;:!?'\")")))
    return [link for _, link in sorted(found)]


def hosts_in(text: str) -> list[str]:
    """The hosts of all the links and bare addresses in a text, in order and without duplicates."""
    found: list[str] = []
    for link in links_in(text):
        host: str | None = host_of(link)
        if host and host not in found:
            found.append(host)
    return found


class LinkSafety:
    """Looks at the links of a message before it is passed on, and keeps back what is known to be harmful.

    Everything is local and instant (no address is sent to a third party, no lookup can delay a message): a list of harmful
    sites, shorteners, addresses that are IP numbers, look-alike (punycode) addresses and addresses that imitate Discord or
    Steam. What is on the lists is *always* stopped; the other services of the Global-Chat (the report system) are the net
    under it. Services with a reputation list can be added later by calling `block` with what they report.
    """

    def __init__(self) -> None:
        """Start with the built-in lists."""
        self.blocked: set[str] = set(BLOCKED_DOMAINS)
        self.on_blocked: list[Callable[[int, int, str, str], None]] = []
        """Called with `(user, server, host, reason)` whenever a message is stopped (the team log listens)."""

    def block(self, domain: str) -> None:
        """Add a site to the list of harmful ones."""
        self.blocked.add(domain.lower().removeprefix("www."))

    def unblock(self, domain: str) -> None:
        """Take a site off the list again (the built-in ones as well)."""
        self.blocked.discard(domain.lower().removeprefix("www."))

    def reason_for(self, host: str, path: str = "") -> str | None:
        """Why a host must not be linked, or `None` if nothing is against it. The path of the link (`/maps/...`) tells the
        sites that are only partly restricted (Google Maps)."""
        registered: str = registered_domain(host)
        if host in self.blocked or registered in self.blocked:
            return "blocklist"
        restricted: str | None = self._restricted(host, registered, path)
        if restricted is not None:
            return restricted
        if registered in OFFICIAL_DOMAINS:
            return None
        if host == "localhost" or "." not in host or self._is_ip(host):
            return "ip_address"
        if registered in SHORTENERS or host in SHORTENERS:
            return "shortener"
        if any(label.startswith("xn--") for label in host.split(".")):
            return "punycode"
        if self._imitates_official(registered) or _OFFICIAL_INSIDE.search(host):
            return "lookalike"
        return None

    @staticmethod
    def _restricted(host: str, registered: str, path: str) -> str | None:
        """The reason a site is kept out although it is no scam (see `RESTRICTED_DOMAINS`), or `None`."""
        name: str = registered.split(".")[0]
        reason: str | None = (
            RESTRICTED_DOMAINS.get(host) or RESTRICTED_DOMAINS.get(registered) or RESTRICTED_LABELS.get(name)
        )
        if reason is None:
            reason = next((why for ending, why in RESTRICTED_ENDINGS.items() if host.endswith(ending)), None)
        if reason is None and name in RESTRICTED_PATHS:
            prefixes, why = RESTRICTED_PATHS[name]
            reason = why if path.lower().startswith(prefixes) else None
        if reason is None and name in RESTRICTED_SUBDOMAINS:
            parts, why = RESTRICTED_SUBDOMAINS[name]
            reason = why if host.split(".")[0] in parts else None
        return reason

    @staticmethod
    def _official_as_user(link: str) -> bool:
        """Whether the part of a link before an `@` (a user name that nobody uses) is an official address."""
        try:
            user: str = (urlsplit(link if "//" in link else f"//{link}").username or "").lower()
        except ValueError:
            return False
        return any(official in user for official in OFFICIAL_DOMAINS)

    @staticmethod
    def _is_ip(host: str) -> bool:
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return False
        return True

    @staticmethod
    def _imitates_official(registered: str) -> bool:
        """Whether an address pretends to be Discord or Steam: it looks almost like their name, or it combines it with a
        word that scammers use (`discord-nitro.com`)."""
        label: str = registered.split(".")[0].translate(_HOMOGLYPHS)
        for official in OFFICIAL_LABELS:
            if label == official:
                return True  # the right name on the wrong domain (discord.xyz)
            if difflib.SequenceMatcher(None, label, official).ratio() >= LOOKALIKE_RATIO:
                return True
            if official in label and any(word in label for word in SCAM_WORDS):
                return True
        return False

    def first_problem(self, text: str) -> tuple[str, str] | None:
        """The first link of a text that must not be passed on, as `(host, reason)`."""
        for link in links_in(text):
            host: str | None = host_of(link)
            if host is None:
                continue
            # `https://discord.com@evil.example`: what stands before the `@` is read as the address, but is no address at all
            reason: str | None = "lookalike" if self._official_as_user(link) else self.reason_for(host, path_of(link))
            if reason is not None:
                return host, reason
        return None

    async def check_text(self, text: str, _user_id: int) -> Verdict | None:
        """The verdict for a text that is shown (a new message, or the new text of an edit): `None` or the verdict that
        stops it. The server it came from is not known here, so the team log is told by the guard only."""
        problem: tuple[str, str] | None = self.first_problem(text)
        if problem is None:
            return None
        return Verdict("link_blocked", {"reason": problem[1]})

    async def guard(self, message: Message, config: GuildConfig) -> Verdict | None:
        """The guard of the message path: stops a message with a harmful link and says why (in the server's language)."""
        problem: tuple[str, str] | None = self.first_problem(message.content)
        if problem is None:
            return None

        host, reason = problem
        for listener in self.on_blocked:
            # noinspection PyBroadException
            try:
                listener(message.author.id, config.guild_id, host, reason)
            except Exception:
                logger.exception("A listener of the link protection failed")
        return Verdict("link_blocked", {"reason": translate(config.language, f"global_chat.link.reason.{reason}")})
