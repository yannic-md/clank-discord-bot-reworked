"""Find out which texts the code uses and where it shows them (for `check_locale_usage`).

Keys are often put together while the bot runs (`f"menu.{key}"`), so a text search is not enough. The code is read with
`ast` instead, and whatever cannot be known beforehand counts as a wildcard.
"""

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import chain, product
from pathlib import Path

from core.discord_api import limits

SOURCE_ROOTS: tuple[str, ...] = ("core", "features", "utils", "main.py")
MAX_ALTERNATIVES: int = 64
MAX_DEPTH: int = 12

# The functions that read the catalog: (module, name) -> the position of their `key` argument.
TRANSLATORS: dict[tuple[str, str], int] = {
    ("core.i18n.translator", "translate"): 1,
    ("core.i18n.translator", "lookup"): 1,
    ("core.i18n.discord_translator", "cmd"): 0,
}

_SELECT_LIMITS: dict[str, int] = {"placeholder": limits.MAX_SELECT_PLACEHOLDER}
_OPTION_LIMITS: dict[str, int] = {
    "label": limits.MAX_SELECT_OPTION_LABEL,
    "description": limits.MAX_SELECT_OPTION_DESCRIPTION,
    "value": limits.MAX_SELECT_OPTION_VALUE,
}

# Component of discord.py (or its decorator) -> {argument: the most characters Discord takes}.
COMPONENT_LIMITS: dict[str, dict[str, int]] = {
    "Button": {"label": limits.MAX_BUTTON_LABEL},
    "button": {"label": limits.MAX_BUTTON_LABEL},
    "Select": _SELECT_LIMITS,
    "select": _SELECT_LIMITS,
    "ChannelSelect": _SELECT_LIMITS,
    "RoleSelect": _SELECT_LIMITS,
    "UserSelect": _SELECT_LIMITS,
    "MentionableSelect": _SELECT_LIMITS,
    "SelectOption": _OPTION_LIMITS,
    "RadioGroupOption": _OPTION_LIMITS,
    "CheckboxGroupOption": _OPTION_LIMITS,
    "TextInput": {
        "label": limits.MAX_MODAL_TEXTINPUT_LABEL,
        "placeholder": limits.MAX_MODAL_TEXTINPUT_PLACEHOLDER,
        "default": limits.MAX_MODAL_TEXTINPUT,
    },
    "Label": {"text": limits.MAX_MODAL_TEXTINPUT_LABEL, "description": limits.MAX_SELECT_OPTION_DESCRIPTION},
    "Modal": {"title": limits.MAX_MODAL_TITLE},
    "Embed": {"title": limits.MAX_EMBED_TITLE, "description": limits.MAX_EMBED_DESCRIPTION},
    "TextDisplay": {"content": limits.MAX_V2_TEXT_DISPLAY_LENGTH},
    "Thumbnail": {"description": limits.MAX_V2_THUMBNAIL_DESCRIPTION},
    "MediaGalleryItem": {"description": limits.MAX_V2_MEDIA_GALLERY_ITEM_DESCRIPTION},
    "Choice": {"name": limits.MAX_SLASH_CHOICE_NAME},
}
# Methods of an embed: they are called on objects whose type the source does not tell, so their name has to do.
METHOD_LIMITS: dict[str, dict[str, int]] = {
    "add_field": {"name": limits.MAX_EMBED_FIELD_NAME, "value": limits.MAX_EMBED_FIELD_VALUE},
    "set_field_at": {"name": limits.MAX_EMBED_FIELD_NAME, "value": limits.MAX_EMBED_FIELD_VALUE},
    "set_footer": {"text": limits.MAX_EMBED_FOOTER_TEXT},
    "set_author": {"name": limits.MAX_EMBED_AUTHOR_NAME},
}
# Arguments that may be given without their name.
POSITIONAL_SLOTS: dict[str, str] = {"TextDisplay": "content"}
# Slots that hold data rather than a text somebody wrote: a literal there needs no translation.
DATA_SLOTS: frozenset[str] = frozenset({"default", "value"})
# Methods of `str` that leave a translated text about as long as it was.
_PASSED_THROUGH: frozenset[str] = frozenset(
    {"upper", "lower", "strip", "lstrip", "rstrip", "replace", "capitalize", "title"}
)


class Written(str):
    """A piece of text typed right where it is used - as opposed to one that comes out of a named constant."""


@dataclass(frozen=True, slots=True)
class Wild:
    """A part of a text or key that is only known at runtime."""


WILD = Wild()


@dataclass(frozen=True, slots=True)
class Member(Wild):
    """`something.value` of an enum of the project: at runtime the value of one of its members."""

    enum: str = ""
    values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Param:
    """A part that is whatever the caller of the function passes as this parameter."""

    name: str
    excluded: frozenset[str] = frozenset()  # what it cannot be where it is used (`if name == "x": ... else: here`)


@dataclass(frozen=True, slots=True)
class Key:
    """One request for a text of the catalog."""

    parts: Value
    origin: str  # "path:line" of the call that reads the catalog
    formatted: bool  # `translate` formats the text; `lookup` and `cmd` hand it out as it is
    variables: frozenset[str] = frozenset()
    known: bool = True  # False: it also passes a `**mapping` whose names the source does not tell
    forwards: str | None = None  # the function's own `**kwargs`, which it passes on
    counted: bool | Param = False


type Part = str | Wild | Param | Key
type Value = tuple[Part, ...]

_UNKNOWN: list[Value] = [(WILD,)]
# Stands for a value the source does not spell out: what a loop runs over, or one item of an unpacked tuple. Such a name
# stays a wildcard on purpose: which of the items reach a key depends on the `if`s around it, which are not followed.
_UNREADABLE: ast.expr = ast.Constant(value=Ellipsis)


@dataclass(frozen=True, slots=True)
class Slot:
    """Something a Discord component shows."""

    component: str  # e.g. "Button.label"
    limit: int
    value: Value
    origin: str  # "path:line" of the component
    literal_checked: bool = True  # False: the text is replaced before anybody sees it


type Fact = Key | Slot


@dataclass(eq=False)
class Unit:
    """A function, or the top level of a module (`node` is None): the place names are looked up in."""

    module: Module
    node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    parent: Unit | None = None
    owner: ClassInfo | None = None
    params: list[str] = field(default_factory=list)
    vararg_keywords: str | None = None
    assignments: dict[str, list[ast.expr]] = field(default_factory=dict)
    nested: dict[str, Unit] = field(default_factory=dict)
    calls: list[ast.Call] = field(default_factory=list)
    # call -> the names that cannot equal these expressions where it is made
    guards: dict[ast.Call, list[tuple[str, ast.expr]]] = field(default_factory=dict)
    attribute_writes: list[tuple[ast.Attribute, ast.expr]] = field(default_factory=list)
    returns: list[ast.expr] = field(default_factory=list)


@dataclass(eq=False)
class ClassInfo:
    """A class of the project."""

    module: Module
    node: ast.ClassDef
    methods: dict[str, Unit] = field(default_factory=dict)


@dataclass(eq=False)
class Module:
    """One source file."""

    name: str
    path: str
    tree: ast.Module
    imports: dict[str, tuple[str, str | None]] = field(default_factory=dict)  # local name -> (module, name in it)
    functions: dict[str, Unit] = field(default_factory=dict)
    classes: dict[str, ClassInfo] = field(default_factory=dict)
    top: Unit = field(init=False)

    def __post_init__(self) -> None:
        """Create the unit for the statements outside of functions."""
        self.top = Unit(self)


@dataclass(frozen=True, slots=True)
class External:
    """Something imported from outside the project, by its dotted name."""

    name: str


type Target = Unit | ClassInfo | External | tuple[str, str] | None  # a tuple: one of the `TRANSLATORS`


@dataclass(frozen=True, slots=True)
class Binding:
    """What one call passes to a function."""

    values: dict[str, list[Value]]  # parameter -> what it may be
    counts: dict[str, bool | Param]  # parameter -> whether a count arrives in it
    extra: frozenset[str]  # keyword arguments that land in the function's `**kwargs`
    extra_known: bool
    extra_forwards: str | None  # the caller's own `**kwargs`, passed on
    vararg_keywords: str | None  # the name of the function's `**kwargs`
    origin: str  # "path:line" of the call


@dataclass(frozen=True, slots=True)
class Scan:
    """Everything the source asks of the catalog."""

    keys: list[Key]
    slots: list[Slot]


def _named(values: list[Value]) -> list[Value]:
    """`values` as they arrive through a name: whoever gave a text a name meant it to stay as it is."""
    return [tuple(str(part) if isinstance(part, Written) else part for part in value) for value in values]


def _combine(choices: list[list[Value]]) -> list[Value]:
    """Every way to put one alternative of each part after the other."""
    total: int = 1
    for alternatives in choices:
        total *= max(len(alternatives), 1)
    if total > MAX_ALTERNATIVES:
        return list(_UNKNOWN)
    combinations = product(*(alternatives or _UNKNOWN for alternatives in choices))
    return [tuple(chain.from_iterable(combination)) for combination in combinations]


def _unique[T](items: list[T]) -> list[T]:
    """The items without repetitions, in their order."""
    return list(dict.fromkeys(items))


def _as_values(keys: list[Key]) -> list[Value]:
    """Each request as a value of its own."""
    values: list[Value] = []
    for key in keys:
        values.append((key,))
    return values


def _bind_value(value: Value, binding: Binding) -> list[Value]:
    """What `value` may be for this call. Empty if the call cannot get there."""
    choices: list[list[Value]] = []
    for part in value:
        if isinstance(part, Param):
            passed: list[Value] = [
                given for given in binding.values.get(part.name, _UNKNOWN) if literal(given) not in part.excluded
            ]
        elif isinstance(part, Key):
            passed = _as_values(_bind_key(part, binding))
        else:
            passed = [(part,)]
        if not passed:
            return []
        choices.append(passed)
    return _combine(choices)


def _bind_key(key: Key, binding: Binding) -> list[Key]:
    """The requests `key` stands for when a function that makes it is called like this."""
    variables: frozenset[str] = key.variables
    known: bool = key.known
    forwards: str | None = key.forwards
    if forwards is not None and forwards == binding.vararg_keywords:
        variables, known, forwards = variables | binding.extra, known and binding.extra_known, binding.extra_forwards
    counted: bool | Param = key.counted
    if isinstance(counted, Param):
        counted = binding.counts.get(counted.name, False)
    origin: str = binding.origin if _is_open(key.parts) else key.origin  # (where the key is written)
    if "count" in variables:  # (it travelled in `**variables` and reaches the `count` of `translate`)
        counted = True
    return [
        replace(key, parts=parts, origin=origin, variables=variables, known=known, forwards=forwards, counted=counted)
        for parts in _bind_value(key.parts, binding)
    ]


def _is_open(value: Value) -> bool:
    """Whether `value` still depends on what a caller passes."""
    return any(isinstance(part, Param) or (isinstance(part, Key) and _key_is_open(part)) for part in value)


def _key_is_open(key: Key) -> bool:
    """Whether a request still depends on what a caller passes."""
    return key.forwards is not None or isinstance(key.counted, Param) or _is_open(key.parts)


def _fact_is_open(fact: Fact) -> bool:
    """Whether a fact is only complete once a caller has filled it in."""
    return _key_is_open(fact) if isinstance(fact, Key) else _is_open(fact.value)


def _close_value(value: Value) -> Value:
    """`value` for a function nobody is seen to call: what a caller would pass is unknown."""
    return tuple(_close_key(part) if isinstance(part, Key) else WILD if isinstance(part, Param) else part for part in value)


def _close_key(key: Key) -> Key:
    """`key` for a function nobody is seen to call."""
    return replace(
        key,
        parts=_close_value(key.parts),
        known=key.known and key.forwards is None,
        forwards=None,
        counted=True if isinstance(key.counted, Param) else key.counted,
    )


def _argument(call: ast.Call, position: int, name: str) -> ast.expr | None:
    """The expression a call passes for an argument, by position or by name."""
    if position < len(call.args) and not any(isinstance(arg, ast.Starred) for arg in call.args[: position + 1]):
        return call.args[position]
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _is_super(expression: ast.expr) -> bool:
    """Whether an expression is `super()`."""
    return isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name) and expression.func.id == "super"


_LEAVING: tuple[type[ast.stmt], ...] = (ast.Return, ast.Raise, ast.Continue, ast.Break)


def _comparison(test: ast.expr) -> tuple[tuple[str, ast.expr], bool] | None:
    """For `name == x` / `name != x`: the name with what it is compared to, and whether it asks for equality."""
    if not (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and len(test.ops) == 1):
        return None
    if not isinstance(test.ops[0], (ast.Eq, ast.NotEq)):
        return None
    return (test.left.id, test.comparators[0]), isinstance(test.ops[0], ast.Eq)


def _optional(unit: Unit) -> set[str]:
    """The parameters of a function that are None unless a caller passes them."""
    if unit.node is None:
        return set()
    arguments: ast.arguments = unit.node.args
    positional: list[ast.arg] = [*arguments.posonlyargs, *arguments.args]
    defaulted = [
        *zip(positional[::-1], arguments.defaults[::-1], strict=False),
        *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
    ]
    return {arg.arg for arg, default in defaulted if isinstance(default, ast.Constant) and default.value is None}


class _Indexer(ast.NodeVisitor):
    """Sorts the statements of a module into its units."""

    def __init__(self, module: Module) -> None:
        """Start at the top level of `module`."""
        self.module = module
        self.unit: Unit = module.top
        self.owner: ClassInfo | None = None
        self.guards: list[tuple[str, ast.expr]] = []

    def visit_Import(self, node: ast.Import) -> None:
        """Remember what `import` brings."""
        for alias in node.names:
            if alias.asname:
                self.module.imports[alias.asname] = (alias.name, None)
            else:
                root: str = alias.name.split(".")[0]
                self.module.imports[root] = (root, None)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Remember what `from ... import` brings, relative imports included."""
        source: str = node.module or ""
        if node.level:
            parents: list[str] = self.module.name.split(".")[: -node.level]
            source = ".".join([*parents, source] if source else parents)
        for alias in node.names:
            self.module.imports[alias.asname or alias.name] = (source, alias.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Collect a class and its methods."""
        info = ClassInfo(self.module, node)
        if self.unit.node is None and self.owner is None:
            self.module.classes[node.name] = info
        for expression in (*node.decorator_list, *node.bases, *(keyword.value for keyword in node.keywords)):
            self.visit(expression)
        previous, self.owner = self.owner, info
        for statement in node.body:
            self.visit(statement)
        self.owner = previous

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Give the function a unit of its own."""
        self._function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Give the coroutine a unit of its own."""
        self._function(node)

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Index a function: its parameters, and its body as a new unit."""
        arguments: ast.arguments = node.args
        unit = Unit(
            self.module,
            node,
            parent=None if self.unit.node is None else self.unit,
            owner=self.owner or self.unit.owner,
            params=[arg.arg for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)],
            vararg_keywords=arguments.kwarg.arg if arguments.kwarg else None,
        )
        if self.owner is not None:
            self.owner.methods[node.name] = unit
        elif self.unit.node is None:
            self.module.functions[node.name] = unit
        else:
            self.unit.nested[node.name] = unit

        # Decorators and defaults run where the function is defined
        for expression in (*node.decorator_list, *arguments.defaults, *(d for d in arguments.kw_defaults if d)):
            self.visit(expression)
        previous_unit, previous_owner, previous_guards = self.unit, self.owner, self.guards
        self.unit, self.owner, self.guards = unit, None, []
        self._block(node.body)
        self.unit, self.owner, self.guards = previous_unit, previous_owner, previous_guards

    def visit_Call(self, node: ast.Call) -> None:
        """Note a call, with the values the `if`s around it rule out."""
        self.unit.calls.append(node)
        if self.guards:
            self.unit.guards[node] = list(self.guards)
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        """Follow the two branches of an `if`."""
        self._branches(node.test, node.body, node.orelse)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        """Follow the two branches of a conditional expression."""
        self._branches(node.test, [node.body], [node.orelse])

    def _branches(
        self, test: ast.expr, body: list[ast.stmt] | list[ast.expr], orelse: list[ast.stmt] | list[ast.expr]
    ) -> None:
        """Visit both branches, noting the one in which a name compared with `==` / `!=` cannot be that value."""
        self.visit(test)
        comparison: tuple[tuple[str, ast.expr], bool] | None = _comparison(test)
        for position, branch in enumerate((body, orelse)):
            outer: list[tuple[str, ast.expr]] = self.guards
            if comparison is not None and position == (1 if comparison[1] else 0):
                self.guards = [*outer, comparison[0]]
            self._block(branch)
            self.guards = outer

    def _block(self, statements: list[ast.stmt] | list[ast.expr]) -> None:
        """Visit statements in order: after `if name == x: return ...` the ones that follow run without that value."""
        outer: list[tuple[str, ast.expr]] = self.guards
        for statement in statements:
            self.visit(statement)
            if isinstance(statement, ast.If) and not statement.orelse and isinstance(statement.body[-1], _LEAVING):
                comparison: tuple[tuple[str, ast.expr], bool] | None = _comparison(statement.test)
                if comparison is not None and comparison[1]:
                    self.guards = [*self.guards, comparison[0]]
        self.guards = outer

    def visit_Return(self, node: ast.Return) -> None:
        """Note what the function returns."""
        if node.value is not None:
            self.unit.returns.append(node.value)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        """Note what names and attributes are set to."""
        for target in node.targets:
            self._bind(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """Note what an annotated name or attribute is set to."""
        if node.value is not None:
            self._bind(node.target, node.value)
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        """Note what `:=` binds."""
        self._bind(node.target, node.value)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        """A loop variable is unknown."""
        self._bind(node.target, _UNREADABLE)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        """A comprehension variable is unknown."""
        self._bind(node.target, _UNREADABLE)
        self.generic_visit(node)

    def _bind(self, target: ast.expr, value: ast.expr) -> None:
        """Record that `target` may hold `value`."""
        if isinstance(target, ast.Name):
            if self.owner is None:  # (a class attribute is no name the functions below could read)
                self.unit.assignments.setdefault(target.id, []).append(value)
        elif isinstance(target, ast.Attribute):
            self.unit.attribute_writes.append((target, value))
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind(element, _UNREADABLE)


class Project:
    """The source of the project, indexed for reading keys out of it."""

    def __init__(self, root: Path, sources: tuple[str, ...] = SOURCE_ROOTS) -> None:
        """Parse every Python file below the `sources` of `root`."""
        self.modules: dict[str, Module] = {}
        for source in sources:
            path: Path = root / source
            files: list[Path] = sorted(path.rglob("*.py")) if path.is_dir() else [path] if path.is_file() else []
            for file in files:
                relative: Path = file.relative_to(root)
                name: str = ".".join(relative.with_suffix("").parts).removesuffix(".__init__")
                module = Module(
                    name, relative.as_posix(), ast.parse(file.read_text(encoding="utf-8-sig"), filename=str(file))
                )
                _Indexer(module).visit(module.tree)
                self.modules[name] = module

        self._facts: dict[Unit, list[Fact]] = {}
        self._running: set[Unit] = set()
        self._returning: set[Unit] = set()
        self._called: set[Unit] = set()
        self._decorated: dict[str, str] = self._decorated_items()
        self._replaced: dict[str, set[str]] = self._attribute_replacements()

    def scan(self) -> Scan:
        """Every request for a text and every limited component of the project."""
        units: list[Unit] = list(self._units())
        facts_by_unit: list[tuple[Unit, list[Fact]]] = [(unit, self._facts_of(unit)) for unit in units]

        keys: list[Key] = []
        slots: list[Slot] = []
        for unit, facts in facts_by_unit:
            for fact in facts:
                if _fact_is_open(fact):
                    if unit in self._called:
                        continue  # (its callers fill it in and report it)
                    fact = _close_key(fact) if isinstance(fact, Key) else replace(fact, value=_close_value(fact.value))
                if isinstance(fact, Key):
                    keys.append(fact)
                else:
                    slots.append(fact)
                    keys.extend(part for part in fact.value if isinstance(part, Key))
        return Scan(_unique(keys), _unique(slots))

    def string_constants(self) -> set[str]:
        """Every string written in the source, for keys that travel as data."""
        found: set[str] = set()
        for module in self.modules.values():
            for node in ast.walk(module.tree):
                if isinstance(node, ast.Constant):
                    constant: object = node.value
                    if isinstance(constant, str):
                        found.add(constant)
        return found

    # -- the units -------------------------------------------------------------------------------------------------

    def _units(self) -> Iterator[Unit]:
        """Every unit of every module, nested functions included."""
        for module in self.modules.values():
            pending: list[Unit] = [module.top, *module.functions.values()]
            pending += [method for info in module.classes.values() for method in info.methods.values()]
            while pending:
                unit: Unit = pending.pop(0)
                yield unit
                pending += unit.nested.values()

    def _facts_of(self, unit: Unit) -> list[Fact]:
        """What `unit` asks of the catalog and shows, itself or through what it calls."""
        if unit in self._facts:
            return self._facts[unit]
        if unit in self._running:
            return []
        self._running.add(unit)
        facts: list[Fact] = []
        for call in unit.calls:
            facts += self._call_facts(call, unit)
        for target, value in unit.attribute_writes:
            facts += self._attribute_slots(target, value, unit)
        self._running.discard(unit)
        self._facts[unit] = _unique(facts)
        return self._facts[unit]

    def _call_facts(self, call: ast.Call, unit: Unit) -> list[Fact]:
        """What one call asks of the catalog or shows, directly or through the function it calls."""
        target: Target = self._resolve(call.func, unit)
        if isinstance(target, tuple):
            return list(self._request(call, target, unit))

        facts: list[Fact] = []
        component: str | None = self._component(call, target, unit)
        if component is not None:
            facts += self._slots(call, component, COMPONENT_LIMITS[component], unit)
        elif isinstance(call.func, ast.Attribute) and call.func.attr in METHOD_LIMITS and target is None:
            facts += self._slots(call, call.func.attr, METHOD_LIMITS[call.func.attr], unit)

        callee: Unit | None = self._callee(target)
        if callee is not None:
            self._called.add(callee)
            open_facts: list[Fact] = [fact for fact in self._facts_of(callee) if _fact_is_open(fact)]
            if open_facts:
                binding: Binding = self._binding(call, callee, unit)
                for fact in open_facts:
                    if isinstance(fact, Key):
                        facts += _bind_key(fact, binding)
                    else:
                        facts += [replace(fact, value=value) for value in _bind_value(fact.value, binding)]
        return facts

    def _request(self, call: ast.Call, translator: tuple[str, str], unit: Unit) -> list[Key]:
        """The requests of one call of `translate`, `lookup` or `cmd`."""
        position: int = TRANSLATORS[translator]
        expression: ast.expr | None = _argument(call, position, "key")
        if expression is None:
            return []
        formatted: bool = translator[1] == "translate"

        variables: set[str] = set()
        known: bool = True
        forwards: str | None = None
        counted: bool | Param = False
        if formatted:
            count: ast.expr | None = _argument(call, position + 1, "count")
            if count is not None:
                counted = self._count(count, unit)
            for keyword in call.keywords:
                if keyword.arg is None:
                    if isinstance(keyword.value, ast.Name) and keyword.value.id == unit.vararg_keywords:
                        forwards = keyword.value.id
                    else:
                        known = False
                elif keyword.arg != "count":  # (`language` and `key` are positional-only: as keywords they are variables)
                    variables.add(keyword.arg)

        origin: str = f"{unit.module.path}:{call.lineno}"
        return [
            Key(parts, origin, formatted, frozenset(variables), known, forwards, counted)
            for parts in self._guarded(self._value(expression, unit) or _UNKNOWN, call, unit)
        ]

    @staticmethod
    def _count(expression: ast.expr, unit: Unit) -> bool | Param:
        """Whether a `count` argument is one: False for None, a `Param` if the caller decides."""
        if isinstance(expression, ast.Constant) and expression.value is None:
            return False
        if isinstance(expression, ast.Name) and expression.id not in unit.assignments and expression.id in _optional(unit):
            return Param(expression.id)
        return True

    def _binding(self, call: ast.Call, callee: Unit, unit: Unit) -> Binding:
        """What `call` passes to the parameters of `callee`."""
        assert callee.node is not None
        arguments: ast.arguments = callee.node.args
        positional: list[ast.arg] = [*arguments.posonlyargs, *arguments.args]
        defaults: dict[str, ast.expr] = {
            arg.arg: default for arg, default in zip(positional[::-1], arguments.defaults[::-1], strict=False)
        }
        for keyword_only, fallback in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
            if fallback is not None:
                defaults[keyword_only.arg] = fallback
        names: list[str] = [arg.arg for arg in positional]
        static: bool = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in callee.node.decorator_list)
        if callee.owner is not None and callee.parent is None and not static:
            names = names[1:]  # (`self` is not passed)

        passed: dict[str, ast.expr] = {}
        for name, argument in zip(names, call.args, strict=False):
            if isinstance(argument, ast.Starred):
                break
            passed[name] = argument
        extra: set[str] = set()
        extra_known: bool = True
        extra_forwards: str | None = None
        for keyword in call.keywords:
            if keyword.arg is None:
                if isinstance(keyword.value, ast.Name) and keyword.value.id == unit.vararg_keywords:
                    extra_forwards = keyword.value.id
                else:
                    extra_known = False
            elif keyword.arg in [arg.arg for arg in (*arguments.args, *arguments.kwonlyargs)]:
                passed[keyword.arg] = keyword.value
            else:
                extra.add(keyword.arg)

        values: dict[str, list[Value]] = {}
        for name in callee.params:
            if name in passed:
                values[name] = self._guarded(self._value(passed[name], unit) or _UNKNOWN, call, unit)
            elif name in defaults:
                values[name] = self._value(defaults[name], callee.module.top) or _UNKNOWN
        counts: dict[str, bool | Param] = {name: self._count(expression, unit) for name, expression in passed.items()}
        origin: str = f"{unit.module.path}:{call.lineno}"
        return Binding(values, counts, frozenset(extra), extra_known, extra_forwards, callee.vararg_keywords, origin)

    def _guarded(self, values: list[Value], call: ast.Call, unit: Unit) -> list[Value]:
        """`values` with what the `if`s around `call` rule out noted on the parameters they compare."""
        for name, expression in unit.guards.get(call, []):
            ruled_out: frozenset[str] = frozenset(
                text for value in self._value(expression, unit) if (text := literal(value)) is not None
            )
            values = [
                tuple(
                    replace(part, excluded=part.excluded | ruled_out)
                    if isinstance(part, Param) and part.name == name
                    else part
                    for part in value
                )
                for value in values
            ]
        return values

    # -- names -----------------------------------------------------------------------------------------------------

    def _imported(self, module_name: str, name: str | None, seen: frozenset[tuple[str, str]] = frozenset()) -> Target:
        """What `from module_name import name` (or `import module_name`) brings."""
        if name is None:
            return External(module_name)
        if (module_name, name) in TRANSLATORS:
            return module_name, name
        module: Module | None = self.modules.get(module_name)
        if module is None:
            return External(f"{module_name}.{name}")
        if name in module.functions:
            return module.functions[name]
        if name in module.classes:
            return module.classes[name]
        if name in module.imports and (module_name, name) not in seen:
            return self._imported(*module.imports[name], seen=seen | {(module_name, name)})
        return External(f"{module_name}.{name}")

    def _resolve(self, expression: ast.expr, unit: Unit) -> Target:
        """What a called (or subclassed) expression is."""
        if isinstance(expression, ast.Name):
            scope: Unit | None = unit
            while scope is not None:
                if expression.id in scope.nested:
                    return scope.nested[expression.id]
                scope = scope.parent
            module: Module = unit.module
            if expression.id in module.functions:
                return module.functions[expression.id]
            if expression.id in module.classes:
                return module.classes[expression.id]
            if expression.id in module.imports:
                return self._imported(*module.imports[expression.id])
            return None

        if not isinstance(expression, ast.Attribute):
            return None
        if isinstance(expression.value, ast.Name) and expression.value.id in ("self", "cls") and unit.owner is not None:
            return self._method(unit.owner, expression.attr)
        if _is_super(expression.value) and unit.owner is not None:  # (None: the method is one of discord.py's)
            inherited = (base for base in self._bases(unit.owner) if isinstance(base, ClassInfo))
            return next((base.methods[expression.attr] for base in inherited if expression.attr in base.methods), None)

        base: Target = self._resolve(expression.value, unit)
        if base is None:  # (an object: its annotation may tell which class its method is one of)
            base = self._type_of(expression.value, unit)
        if isinstance(base, ClassInfo):
            return self._method(base, expression.attr)
        if isinstance(base, External):
            module_name: str = base.name
            if module_name in self.modules:
                return self._imported(module_name, expression.attr)
            return External(f"{module_name}.{expression.attr}")
        return None

    def _type_of(self, expression: ast.expr, unit: Unit) -> ClassInfo | None:
        """The class of the project an object is annotated with: a parameter, or an attribute of a typed object."""
        if isinstance(expression, ast.Name):
            if expression.id == "self":
                return unit.owner
            scope: Unit | None = unit
            while scope is not None:
                if scope.node is not None:
                    arguments: ast.arguments = scope.node.args
                    for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
                        if arg.arg == expression.id:
                            return self._annotated(arg.annotation, scope.module)
                scope = scope.parent
            return None

        if not isinstance(expression, ast.Attribute):
            return None
        holder: ClassInfo | None = self._type_of(expression.value, unit)
        if holder is None:
            return None
        for owner in (holder, *self._bases(holder)):
            if not isinstance(owner, ClassInfo):
                continue
            for statement in owner.node.body:  # (`attribute: Type`, as dataclasses have it)
                if (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and statement.target.id == expression.attr
                ):
                    return self._annotated(statement.annotation, owner.module)
            for method in owner.methods.values():  # (`self.attribute = parameter`)
                for target, value in method.attribute_writes:
                    if target.attr == expression.attr and isinstance(value, ast.Name) and value.id in method.params:
                        found: ClassInfo | None = self._type_of(value, method)
                        if found is not None:
                            return found
        return None

    def _enum_values(self, info: ClassInfo) -> tuple[str, ...]:
        """The values of the members of an enum, as far as they are strings; empty if the class is no enum."""
        if not any(isinstance(base, External) and base.name.startswith("enum.") for base in self._bases(info)):
            return ()
        values: list[str] = []
        for statement in info.node.body:
            if not isinstance(statement, ast.Assign):
                continue
            target = statement.targets[0]
            if not isinstance(target, ast.Name):
                continue
            value: ast.expr = statement.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                values.append(value.value)
            elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "auto":
                values.append(target.id.lower())  # (as `StrEnum` does it)
        return tuple(values)

    def _annotated(self, annotation: ast.expr | None, module: Module) -> ClassInfo | None:
        """The first class of the project an annotation names (`Menu`, `"Menu"`, `Menu | None`)."""
        if annotation is None:
            return None
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            annotation = ast.parse(annotation.value, mode="eval").body
        if isinstance(annotation, ast.BinOp):
            return self._annotated(annotation.left, module) or self._annotated(annotation.right, module)
        target: Target = self._resolve(annotation, module.top)
        return target if isinstance(target, ClassInfo) else None

    def _bases(self, info: ClassInfo, seen: frozenset[ClassInfo] = frozenset()) -> Iterator[ClassInfo | External]:
        """The classes `info` inherits from, nearest first."""
        for base in info.node.bases:
            expression: ast.expr = base.value if isinstance(base, ast.Subscript) else base
            target: Target = self._resolve(expression, info.module.top)
            if isinstance(target, External):
                yield target
            elif isinstance(target, ClassInfo) and target not in seen:
                yield target
                yield from self._bases(target, seen | {info})

    def _method(self, info: ClassInfo, name: str) -> Unit | None:
        """The method `name` of a class or of one it inherits from."""
        for candidate in (info, *self._bases(info)):
            if isinstance(candidate, ClassInfo) and name in candidate.methods:
                return candidate.methods[name]
        return None

    def _callee(self, target: Target) -> Unit | None:
        """The function a call of `target` runs."""
        if isinstance(target, Unit):
            return target
        if isinstance(target, ClassInfo):
            return self._method(target, "__init__")
        return None

    # -- components ------------------------------------------------------------------------------------------------

    @staticmethod
    def _discord_name(target: Target) -> str | None:
        """The name of something imported from discord.py."""
        if isinstance(target, External) and target.name.startswith("discord."):
            return target.name.rsplit(".", 1)[1]
        return None

    def _discord_base(self, info: ClassInfo) -> str | None:
        """The component of discord.py a class of the project is built on."""
        for base in self._bases(info):
            name: str | None = self._discord_name(base) if isinstance(base, External) else None
            if name in COMPONENT_LIMITS:
                return name
        return None

    def _component(self, call: ast.Call, target: Target, unit: Unit) -> str | None:
        """Which component of discord.py a call builds, if any."""
        name: str | None = self._discord_name(target)
        if name is not None:
            return name if name in COMPONENT_LIMITS else None
        if isinstance(target, ClassInfo):
            # A class of its own `__init__` says itself what it shows - its parameters are followed
            return None if "__init__" in target.methods else self._discord_base(target)
        function: ast.expr = call.func
        if (
            target is None  # (else a class of the project takes the arguments)
            and isinstance(function, ast.Attribute)
            and function.attr == "__init__"
            and _is_super(function.value)
            and unit.owner is not None
        ):
            return self._discord_base(unit.owner)
        return None

    def _slots(self, call: ast.Call, component: str, arguments: dict[str, int], unit: Unit) -> list[Slot]:
        """The texts a component is built with."""
        given: list[tuple[str, ast.expr]] = []
        for keyword in call.keywords:
            argument_name: str | None = keyword.arg
            if argument_name is not None and argument_name in arguments:
                given.append((argument_name, keyword.value))
        positional: str | None = POSITIONAL_SLOTS.get(component)
        if positional is not None and call.args:
            given.append((positional, call.args[0]))

        origin: str = f"{unit.module.path}:{call.lineno}"
        replaced: set[str] = self._replaced_after(call, unit)
        return [
            Slot(f"{component}.{argument}", arguments[argument], value, origin, argument not in replaced)
            for argument, expression in given
            for value in self._value(expression, unit)
        ]

    def _decorated_items(self) -> dict[str, str]:
        """The methods that `@button` or `@select` turn into a component: name -> "Button" or "Select"."""
        items: dict[str, str] = {}
        for unit in self._units():
            if unit.node is None:
                continue
            for decorator in unit.node.decorator_list:
                if isinstance(decorator, ast.Call):
                    name: str | None = self._discord_name(self._resolve(decorator.func, unit.module.top))
                    if name in ("button", "select"):
                        items[unit.node.name] = name.capitalize()
        return items

    def _attribute_replacements(self) -> dict[str, set[str]]:
        """Decorated item -> what of it is assigned anew somewhere, e.g. {"back_button": {"label"}}."""
        replaced: dict[str, set[str]] = {}
        for unit in self._units():
            for target, _ in unit.attribute_writes:
                if isinstance(target.value, ast.Attribute):
                    replaced.setdefault(target.value.attr, set()).add(target.attr)
        return replaced

    def _replaced_after(self, call: ast.Call, unit: Unit) -> set[str]:
        """What of a decorator's component is replaced before it is shown."""
        for info in unit.module.classes.values():
            for name, method in info.methods.items():
                if method.node is not None and call in method.node.decorator_list:
                    return self._replaced.get(name, set())
        return set()

    def _attribute_slots(self, target: ast.Attribute, value: ast.expr, unit: Unit) -> list[Slot]:
        """`self.send_button.label = ...` and the like."""
        if target.attr not in ("label", "placeholder"):
            return []
        component: str | None = self._kind_of(target.value, unit)
        if component is None or target.attr not in COMPONENT_LIMITS[component]:
            return []
        limit: int = COMPONENT_LIMITS[component][target.attr]
        origin: str = f"{unit.module.path}:{target.lineno}"
        return [Slot(f"{component}.{target.attr}", limit, parts, origin) for parts in self._value(value, unit)]

    def _kind_of(self, expression: ast.expr, unit: Unit) -> str | None:
        """The component an expression holds, where the source tells."""
        sources: list[ast.expr] = []
        if isinstance(expression, ast.Name):
            sources = unit.assignments.get(expression.id, [])
        elif isinstance(expression, ast.Attribute):
            if expression.attr in self._decorated:
                return self._decorated[expression.attr]
            sources = [value for target, value in unit.attribute_writes if target.attr == expression.attr]
        for source in sources:
            if isinstance(source, ast.Call):
                name: str | None = self._discord_name(self._resolve(source.func, unit))
                if name in COMPONENT_LIMITS:
                    return name
        return None

    # -- values ----------------------------------------------------------------------------------------------------

    def _value(
        self, expression: ast.expr, unit: Unit, depth: int = 0, seen: frozenset[tuple[Unit, str]] = frozenset()
    ) -> list[Value]:
        """What a text expression may be. Empty for None (there is no text then)."""
        if depth > MAX_DEPTH:
            return list(_UNKNOWN)
        depth += 1

        if isinstance(expression, ast.Constant):
            constant: object = expression.value
            if constant is None:
                return []
            if not isinstance(constant, str):
                return list(_UNKNOWN)
            written: Value = (Written(constant),)
            return [written]
        if isinstance(expression, ast.JoinedStr):
            choices: list[list[Value]] = []
            for piece in expression.values:
                if isinstance(piece, ast.FormattedValue):
                    plain: bool = piece.format_spec is None and piece.conversion == -1
                    choices.append(self._value(piece.value, unit, depth, seen) if plain else _UNKNOWN)
                else:
                    choices.append(self._value(piece, unit, depth, seen))
            return _combine(choices)
        if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Add):
            return _combine([self._value(side, unit, depth, seen) for side in (expression.left, expression.right)])
        if isinstance(expression, ast.IfExp):
            branches = (expression.body, expression.orelse)
            return _unique([value for branch in branches for value in self._value(branch, unit, depth, seen)])
        if isinstance(expression, ast.BoolOp) and isinstance(expression.op, ast.Or):
            return _unique([value for part in expression.values for value in self._value(part, unit, depth, seen)])
        if isinstance(expression, ast.NamedExpr):
            return self._value(expression.value, unit, depth, seen)
        if isinstance(expression, ast.Name):
            return self._name(expression.id, unit, depth, seen)
        if isinstance(expression, ast.Attribute) and expression.attr == "value":
            enumeration: ClassInfo | None = self._type_of(expression.value, unit)
            values: tuple[str, ...] = self._enum_values(enumeration) if enumeration is not None else ()
            if enumeration is None or not values:
                return list(_UNKNOWN)
            member: Value = (Member(enumeration.node.name, values),)
            return [member]
        if isinstance(expression, ast.Subscript):
            if isinstance(expression.slice, ast.Slice):
                return self._value(expression.value, unit, depth, seen)  # (cut short is still too long as a text)
            return self._mapping_values(expression.value, unit, depth, seen)
        if isinstance(expression, ast.Call):
            return self._returned(expression, unit, depth, seen)
        return list(_UNKNOWN)

    def _returned(self, call: ast.Call, unit: Unit, depth: int, seen: frozenset[tuple[Unit, str]]) -> list[Value]:
        """What a called function may return."""
        target: Target = self._resolve(call.func, unit)
        if isinstance(target, tuple):
            return _as_values(self._request(call, target, unit))
        if isinstance(call.func, ast.Attribute) and target is None:
            if call.func.attr in _PASSED_THROUGH:
                received: list[Value] = self._value(call.func.value, unit, depth, seen)
                translated: bool = all(any(isinstance(part, Key) for part in value) for value in received)
                return received if translated else list(_UNKNOWN)
            if call.func.attr == "get":
                return self._mapping_values(call.func.value, unit, depth, seen)
        if not isinstance(target, Unit) or target in self._returning or not target.returns:
            return list(_UNKNOWN)

        self._returning.add(target)
        returned: list[Value] = [value for result in target.returns for value in self._value(result, target, depth, seen)]
        self._returning.discard(target)
        if not any(_is_open(value) for value in returned):
            return _unique(returned) or list(_UNKNOWN)
        binding: Binding = self._binding(call, target, unit)
        bound: list[Value] = [result for value in returned for result in _bind_value(value, binding)]
        return _unique(bound)[:MAX_ALTERNATIVES] or list(_UNKNOWN)

    def _name(self, name: str, unit: Unit, depth: int, seen: frozenset[tuple[Unit, str]]) -> list[Value]:
        """What a name may hold, looked up in the function, the ones around it and the module."""
        scope: Unit | None = unit
        while scope is not None:
            sources: list[ast.expr] = scope.assignments.get(name, [])
            is_param: bool = name in scope.params
            if sources or is_param:
                if (scope, name) in seen:
                    return list(_UNKNOWN)
                values: list[Value] = []
                if is_param:
                    # (the parameter of an outer function is nothing the caller of this one could fill in)
                    values.append((Param(name),) if scope is unit else (WILD,))
                for source in sources:
                    values += _named(self._value(source, scope, depth, seen | {(scope, name)}))
                return _unique(values)[:MAX_ALTERNATIVES]
            scope = scope.parent

        module: Module = unit.module
        if name in module.top.assignments:
            return self._name(name, module.top, depth, seen)
        if name in module.imports:
            source_module, original = module.imports[name]
            if original is not None and source_module in self.modules:
                other: Module = self.modules[source_module]
                if original in other.top.assignments or original in other.imports:
                    return self._name(original, other.top, depth, seen)
        return list(_UNKNOWN)

    def _mapping_values(
        self, expression: ast.expr, unit: Unit, depth: int, seen: frozenset[tuple[Unit, str]]
    ) -> list[Value]:
        """The values of a dict written in the source, for `MAPPING[...]` and `MAPPING.get(...)`."""
        for _ in range(MAX_DEPTH):  # (follow the name to the `{...}` it stands for)
            if not isinstance(expression, ast.Name):
                break
            sources: list[ast.expr] = unit.assignments.get(expression.id) or unit.module.top.assignments.get(
                expression.id, []
            )
            if not sources and expression.id in unit.module.imports:
                source_module, original = unit.module.imports[expression.id]
                if original is not None and source_module in self.modules:
                    unit = self.modules[source_module].top
                    sources = unit.assignments.get(original, [])
            if len(sources) != 1:
                break
            expression = sources[0]
        if not isinstance(expression, ast.Dict):
            return list(_UNKNOWN)
        return _named(_unique([result for value in expression.values for result in self._value(value, unit, depth, seen)]))


def pattern(parts: Value, *, across_dots: bool) -> re.Pattern[str] | None:
    """The keys a request may mean, or None if the source says next to nothing about them.

    Args:
        parts (Value): The parts of the key.
        across_dots (bool): Whether a part known only at runtime may stand for several key segments. True finds more
            keys (to never call one missing or dead by mistake), False fewer (to never blame the wrong one).

    Returns:
        re.Pattern[str] | None: A pattern to `fullmatch` keys against.
    """
    if sum(len(part.replace(".", "")) for part in parts if isinstance(part, str)) < 3:
        return None
    wildcard: str = ".+" if across_dots else "[^.]+"
    return re.compile("".join(re.escape(part) if isinstance(part, str) else wildcard for part in parts))


def literal(parts: Value) -> str | None:
    """The key as written, if no part of it depends on the runtime."""
    return "".join(part for part in parts if isinstance(part, str)) if all(isinstance(p, str) for p in parts) else None
