from dataclasses import dataclass

from discord import Guild, SelectOption
from discord.ui import Label, Modal, Select, TextInput

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog, TemplateScope
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON, MAX_TEMPLATE_ICON_LENGTH, MAX_TEMPLATE_NAME_LENGTH
from features.misc.builder.validation import convert_to_emoji


@dataclass(frozen=True, slots=True)
class SaveRequest:
    """What somebody asked for with the modal: the template to save, and where."""

    name: str
    icon: str
    scope: TemplateScope
    folder_id: int | None


class SaveFields:
    """The inputs of a save-template modal, added to `modal`. They start with what the template that is loaded - and so
    replaced by saving under the same name - has."""

    def __init__(
        self,
        modal: Modal,
        language: SupportedLanguage,
        catalog: TemplateCatalog | None,
        *,
        may_edit_server: bool,
        active: LibraryEntry | None,
        title_key: str = "builder.modals.template",
    ) -> None:
        """`catalog` offers the folders to choose from, `may_edit_server` whether the template may be saved for the
        server, and `active` is the template loaded now (if there is one). `title_key` is the locale key of the texts of
        the name and the emoji, as both builders have them."""
        self.language = language
        self.catalog = catalog
        self.may_edit_server = may_edit_server

        self.name_input: TextInput = TextInput(
            placeholder=translate(language, f"{title_key}.name.placeholder"),
            min_length=1,
            max_length=MAX_TEMPLATE_NAME_LENGTH,
            default=active.name if active else None,
        )
        self.icon_input: TextInput = TextInput(
            placeholder=translate(language, f"{title_key}.icon.placeholder"),
            required=False,
            max_length=MAX_TEMPLATE_ICON_LENGTH,
            default=active.icon if active else None,
        )
        modal.add_item(Label(text=translate(language, f"{title_key}.name.question"), component=self.name_input))
        modal.add_item(Label(text=translate(language, f"{title_key}.icon.question"), component=self.icon_input))

        self.folder_select: Select | None = None
        folders = catalog.folders if catalog is not None else []
        if folders:
            folder_select: Select = Select(
                placeholder=lt(language, "save.folder.placeholder"),
                required=False,
                min_values=0,
                max_values=1,
                options=[
                    SelectOption(
                        label=folder.name[:100],
                        value=str(folder.id),
                        emoji=folder.emoji,
                        description=lt(language, f"scope.{folder.scope.value}"),
                        default=active is not None and active.folder_id == folder.id,
                    )
                    for folder in folders
                ],
            )
            self.folder_select = folder_select
            modal.add_item(Label(text=lt(language, "save.folder.question"), component=folder_select))

        self.scope_select: Select | None = None
        if may_edit_server:
            chosen = active.scope if active is not None else TemplateScope.PERSONAL
            scope_select: Select = Select(
                options=[
                    SelectOption(
                        label=lt(language, f"scope.{scope.value}"),
                        description=lt(language, f"save.scope.{scope.value}"),
                        value=scope.value,
                        emoji="🏠" if scope is TemplateScope.SERVER else "👤",
                        default=scope is chosen,
                    )
                    for scope in TemplateScope
                ]
            )
            self.scope_select = scope_select
            modal.add_item(Label(text=lt(language, "save.scope.question"), component=scope_select))

    def read(self, guild: Guild) -> SaveRequest | str:
        """What the inputs ask for - or the text that tells what is wrong with them."""
        language = self.language
        icon_text = self.icon_input.value.strip()
        icon = DEFAULT_TEMPLATE_ICON if not icon_text else convert_to_emoji(icon_text, guild)
        if icon is None:
            return translate(language, "builder.errors.invalid_icon")

        scope = TemplateScope.PERSONAL
        if self.scope_select is not None and self.scope_select.values:
            scope = TemplateScope(self.scope_select.values[0])

        folder_id: int | None = None
        if self.folder_select is not None and self.folder_select.values:
            chosen = self.folder_select.values[0]
            folder_id = int(chosen) if chosen.isdecimal() else None

        return SaveRequest(name=self.name_input.value.strip(), icon=icon, scope=scope, folder_id=folder_id)
