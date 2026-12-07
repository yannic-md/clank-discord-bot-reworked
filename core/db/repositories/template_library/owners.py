"""Who owns a template or a folder of the template library.

A template belongs to a user (a *personal* template) or to a server. Both are written in the same two columns, so that
`(user_id, guild_id, name)` is unique per owner in a single constraint, without a column that may be `NULL` (the
database does not compare `NULL`s): a personal template has `guild_id` 0, a server template has `user_id` 0.
"""

NO_GUILD: int = 0
"""The `guild_id` of a personal template or folder."""
NO_USER: int = 0
"""The `user_id` of a template or folder that belongs to a server."""

KIND_EMBED: str = "embed"
KIND_CONTAINER: str = "container"
"""The kinds of template, as stored in the tables that point at a template without a foreign key."""
