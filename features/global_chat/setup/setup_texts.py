from core.enums.language import SupportedLanguage
from core.i18n.translator import lookup, translate
from features.global_chat.common.permissions import SETUP_PERMISSIONS
from features.global_chat.setup.setup_service import WEBHOOK_LIMIT, SetupOutcome, SetupResult


def permission_name(language: SupportedLanguage, permission: str) -> str:
    """The display name of a Discord permission in `language` (the flag name made readable if there is none)."""
    return lookup(language, f"errors.permissions.{permission}") or permission.replace("_", " ").title()


def permission_checklist(
    language: SupportedLanguage, missing: tuple[str, ...], required: tuple[str, ...] = SETUP_PERMISSIONS
) -> str:
    """Every permission the Global-Chat needs in the channel, one per line, marked as granted or missing."""
    lines: list[str] = []
    for name in required:
        state: str = "missing" if name in missing else "ok"
        lines.append(translate(language, f"global_chat.setup.checklist.{state}", permission=permission_name(language, name)))
    return "\n".join(lines)


def setup_text(language: SupportedLanguage, result: SetupResult, channel_mention: str) -> str:
    """What the admin is told after the setup (`channel_mention` is how the channel they asked for is shown)."""
    match result.outcome:
        case SetupOutcome.UNSUPPORTED_CHANNEL:
            return translate(language, "global_chat.setup.unsupported_channel")
        case SetupOutcome.MISSING_PERMISSIONS:
            checklist: str = permission_checklist(language, result.missing, result.required)
            return translate(language, "global_chat.setup.missing_permissions", channel=channel_mention, checklist=checklist)
        case SetupOutcome.BLOCKED:
            return translate(language, "global_chat.setup.blocked", reason=result.reason)
        case SetupOutcome.WEBHOOK_FORBIDDEN:
            return translate(language, "global_chat.setup.webhook_forbidden", channel=channel_mention)
        case SetupOutcome.WEBHOOK_LIMIT:
            return translate(language, "global_chat.setup.webhook_limit", channel=channel_mention, limit=WEBHOOK_LIMIT)
        case _:
            kind: str = "moved" if result.moved else ("new" if result.first_time else "repaired")
            text: str = translate(language, f"global_chat.setup.success.{kind}", channel=channel_mention)
            if result.thread_locked:
                text += "\n" + translate(language, "global_chat.setup.thread_locked_note")
            return text
