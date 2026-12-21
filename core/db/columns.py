from enum import Enum

from sqlalchemy import Enum as SQLEnum


def string_enum[E: Enum](enum_cls: type[E], length: int = 16) -> SQLEnum:
    """A column that stores the *values* of `enum_cls` as plain text.

    Not a native `ENUM`: a value added to the enum later then needs no `ALTER TABLE`, only the code that knows it.
    """
    return SQLEnum(enum_cls, native_enum=False, length=length, values_callable=lambda cls: [member.value for member in cls])
