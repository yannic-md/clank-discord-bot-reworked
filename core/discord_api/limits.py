#                       THIS FILE INCLUDES SOME USED HARD LIMITS FROM DISCORD'S API.
#       To avoid changing these values everywhere in the project and because some of it is not documented,
#           we store them here to easily adjust it later and to use it as a guide for what is possible.


# Users
MAX_DISPLAY_NAME: int = 32

# Messages
MAX_MESSAGE_CONTENT: int = 2000
MAX_MESSAGE_FILES: int = 10

# Slash Commands
MAX_SLASH_NAME: int = 32
MAX_SLASH_DESCRIPTION: int = 100
MAX_SLASH_CHOICE_NAME: int = 100
MAX_SLASH_CHOICE_VALUE: int = 100
MAX_SLASH_PARAMETER_LIMIT: int = 25
MAX_SLASH_PARAMETER_NAME: int = 32
MAX_SLASH_PARAMETER_DESCRIPTION: int = 100

# Context Menus
MAX_CONTEXT_MENU_USER_COMMANDS: int = 15
MAX_CONTEXT_MENU_MESSAGE_COMMANDS: int = 15
MAX_CONTEXT_MENU_NAME: int = 32

# Select / Dropdown
MAX_SELECT_ITEMS: int = 25
MAX_SELECT_PLACEHOLDER: int = 150
MAX_SELECT_OPTION_LABEL: int = 100
MAX_SELECT_OPTION_VALUE: int = 100
MAX_SELECT_OPTION_DESCRIPTION: int = 100

# Button
MAX_BUTTON_LABEL: int = 80
MAX_BUTTON_CUSTOM_ID: int = 100
MAX_BUTTON_URL: int = 512

# Modals
MAX_MODAL_TITLE: int = 45
MAX_MODAL_TEXTINPUT: int = 4000
MAX_MODAL_TEXTINPUT_LABEL: int = 45
MAX_MODAL_TEXTINPUT_PLACEHOLDER: int = 100
MAX_MODAL_FILEUPLOAD_FILES: int = 10
MAX_MODAL_RADIOBUTTON_OPTIONS: int = 10
MAX_MODAL_RADIOBUTTON_LABEL: int = 100
MAX_MODAL_RADIOBUTTON_VALUE: int = 100
MAX_MODAL_RADIOBUTTON_DESCRIPTION: int = 100
MAX_MODAL_CHECKBOX_OPTIONS: int = 10
MAX_MODAL_CHECKBOX_LABEL: int = 100
MAX_MODAL_CHECKBOX_VALUE: int = 100
MAX_MODAL_CHECKBOX_DESCRIPTION: int = 100

# Embed
MAX_EMBED_COUNT: int = 10
MAX_EMBED_TITLE: int = 256
MAX_EMBED_DESCRIPTION: int = 4096
MAX_EMBED_URL: int = 2048
MAX_EMBED_FIELDS: int = 25
MAX_EMBED_FIELD_NAME: int = 256
MAX_EMBED_FIELD_VALUE: int = 1024
MAX_EMBED_FOOTER_TEXT: int = 2048
MAX_EMBED_AUTHOR_NAME: int = 256
MAX_EMBED_GLOBAL_TEXT: int = 6000  # TOTAL AMOUNT OF TEXT INSIDE OF ALL (MESSAGE) EMBEDS AND FIELDS TOGETHER.

# Webhook
MAX_WEBHOOK_COUNT: int = 15
MAX_WEBHOOK_USERNAME: int = 80
MAX_WEBHOOK_AVATARURL: int = 2048

# Threads
MAX_THREADS_NAME: int = 100

# Files
MAX_FILE_SIZE: int = 20971520  # 20 MiB default per file (since Aug 2026)

# Components V2 (Container)
MAX_V2_TOTAL_COMPONENTS: int = 40
MAX_V2_TEXT_DISPLAY_LENGTH: int = 4000
MAX_V2_TOTAL_TEXT_LENGTH: int = 4000  # sum of all TextDisplay content across the whole message
MAX_V2_MEDIA_GALLERY_ITEMS: int = 10
MAX_V2_MEDIA_GALLERY_ITEM_DESCRIPTION: int = 1024
MAX_V2_THUMBNAIL_DESCRIPTION: int = 1024
MAX_V2_TOTAL_MEDIA_ITEMS: int = 40

# Size of all components of ONE message (classic and Components V2) - NOT DOCUMENTED BY DISCORD, measured on 2026-12-06.
# Past it Discord answers "Message size exceeds maximum allowed" or "Request entity too large" - no matter how few components
# there are. It is reached long before the 25 options of 5 dropdowns: 40 options of 100 characters in label and description
# fit, 50 do not. What Discord counts (found by sending dropdowns of growing size and reading its answer):
#   - every character of every TextDisplay,
#   - of every select option the label, the description and the value, plus SELECT_OPTION_SIZE_OVERHEAD (about 15 without an
#     emoji, about 24 with one - an option without a description saves another 4 or so),
#   - SELECT_SIZE_OVERHEAD for every dropdown (and the placeholder, 10 more than its length), BUTTON_SIZE_OVERHEAD more than
#     the label for every button, about COMPONENT_SIZE_OVERHEAD for a container or a separator, and about 70 for the message.
# The last size it took was 10105, the first it refused 10148 - the limit is kept below that on purpose.
MAX_MESSAGE_COMPONENTS_SIZE: int = 10000
SELECT_OPTION_SIZE_OVERHEAD: int = 24  # as counted for an option with an emoji (the worst case)
SELECT_SIZE_OVERHEAD: int = 24
BUTTON_SIZE_OVERHEAD: int = 50
COMPONENT_SIZE_OVERHEAD: int = 10
MESSAGE_SIZE_OVERHEAD: int = 70


#                              THESE LIMITS BELOW ARE NOT DISCORD RELATED.


# Templates
MAX_TEMPLATES_PERSONAL: int = 100  # templates one user may keep for themselves
MAX_TEMPLATES_SERVER: int = 100  # templates one server may keep in its library
BUILT_IN_FOLDER_ENTRIES: int = 6  # what the folder dropdown always has (default categories)
MAX_FOLDERS_PER_OWNER: int = (MAX_SELECT_ITEMS - BUILT_IN_FOLDER_ENTRIES) // 2  # for a user - and for a server
MAX_FOLDER_NAME_LENGTH: int = 50
MAX_IMPORT_BYTES: int = 512 * 1024  # how large a file with a template may be to import it
