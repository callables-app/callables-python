import functools
import inspect
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from callables.connections import Connection
from callables.schema import file_fields, input_model, input_schema, output_kind, returns_one_file


GROUP_NAME = re.compile(r"^[a-z][a-z0-9_-]*$")
# Commands the CLI already has; a group can't share a name with them (`call <group> <action>`)
RESERVED_GROUP_NAMES = {"check", "local", "manifest", "docs", "init", "run", "help"}


class Group:
    """A set of related actions, like a Typer sub-app: `call <group> <action>` locally, and one section of the
    project in the web app. Secrets and connections listed here are given to every action in the group.

        backups = Group("backups", title="Database backups", secrets=["SPACES_KEY"])

        @backups.deploy(title="Back up now")
        def run(env: Literal["prod", "staging"] = "prod") -> str: ...
    """

    def __init__(self, name: str, *, title: str | None = None, description: str = "",
                 secrets: list[str] | None = None, connections: list[Connection] | None = None):
        if not GROUP_NAME.match(name):
            raise ValueError(f"Group name '{name}' must be lowercase letters, digits, '-' or '_', starting with a "
                             "letter (it's typed as `call <group> <action>`)")
        if name in RESERVED_GROUP_NAMES:
            raise ValueError(f"'{name}' is a built-in command, so it can't be a group name")
        self.name = name
        self.title = title or name.replace("_", " ").replace("-", " ").capitalize()
        self.description = description
        self.secrets = list(secrets or [])
        self.connections = _connection_list(connections, f"Group '{name}'")

    def deploy(self, func: Callable[..., Any] | None = None, **options: Any):
        """`@deploy` for an action in this group; takes the same options. Its full name is `<group>.<name>`."""
        return deploy(func, _group=self, **options)

    def command(self, func: Callable[..., Any] | None = None, **options: Any):
        """`@command` for a local-only action in this group: `call <group> <action>`, never deployed."""
        return command(func, _group=self, **options)

    def manifest_entry(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description}

    def __repr__(self) -> str:
        return f"Group({self.name!r})"


class Next:
    """A follow-up action offered with a function's result. On each row of a table (or the single record), its inputs
    are filled in from that row: fields with the same name as the action's inputs match automatically; map others by
    name. When the function returns a file (`-> File`) and the action takes one, the file is passed along.

        @users.deploy(title="Find user", next=[make_admin, Next(set_plan, label="Change plan", user_id="id")])
        def search(query: str) -> list[dict]: ...

        @deploy(title="1. Find prospects", next=[verify_websites])   # verify_websites(sheet: File)
        def find_prospects(town: str) -> File: ...

    `action` is a deployed function, or its name (`"make_admin"`, or `"users.make_admin"` from another group).
    """

    def __init__(self, action: Callable[..., Any] | str, label: str | None = None, **inputs: str):
        self.action = action
        self.label = label
        self.inputs = inputs  # the action's input name -> the result field that fills it

    def resolve(self, source: "DeployedFunction") -> dict[str, Any]:
        """Needs the whole registry, so it runs when the manifest is built, not at decoration time."""
        target = getattr(self.action, "__callables__", None)
        if target is None:
            names = [self.action, f"{source.group.name}.{self.action}" if source.group else None]
            target = next((registry[n] for n in names if n in registry), None)
        if target is None:
            raise ValueError(f"next: there's no deployed action named {self.action!r}")
        if target.local_only and not source.local_only:
            raise ValueError(f"next: {target.name} is a local @command, so it isn't deployed and can't be offered here")
        params = list(inspect.signature(target.func).parameters)
        unknown = [name for name in self.inputs if name not in params]
        if unknown:
            raise ValueError(f"next: {target.name} has no input named {', '.join(unknown)}")
        # A row's values can't fill a file input; the file this function returns can
        schema = input_schema(target.func)
        files = file_fields(schema)
        mapped = [name for name in self.inputs if name in files]
        if mapped:
            raise ValueError(f"next: {target.name}'s {', '.join(mapped)} takes a file, which a result field can't "
                             "fill. Return the file (-> File) and it's passed along")
        entry: dict[str, Any] = {"action": target.name, "label": self.label or target.title,
                                 "inputs": {name: self.inputs.get(name, name) for name in params if name not in files}}
        if files and returns_one_file(source.func):
            # The only file input, or else the only required one (an optional extra file stays for people to add)
            required = [name for name in files if name in schema.get("required", [])]
            choice = files if len(files) == 1 else required
            if len(choice) != 1:
                raise ValueError(f"next: {target.name} takes several files ({', '.join(files)}), so it isn't clear "
                                 "which one gets the file this function returns")
            entry["file_input"] = choice[0]
        return entry


@dataclass
class DeployedFunction:
    """What @deploy recorded about a function; `registry` maps full names (`group.action` or `action`) to these."""

    func: Callable[..., Any]
    name: str
    title: str
    description: str
    secrets: list[str] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)
    schedule: str | None = None
    timeout: int = 300
    group: Group | None = None
    action: str = ""  # the name within its group; the same as name when there's no group
    next: list[Next] = field(default_factory=list)
    local_only: bool = False  # made by @command: runs from the CLI, never deployed
    steps: list[str] = field(default_factory=list)  # the stages each run goes through, shown as a checklist

    @property
    def all_secrets(self) -> list[str]:
        """The group's secrets, then the action's own, without repeats."""
        return list(dict.fromkeys([*(self.group.secrets if self.group else []), *self.secrets]))

    @property
    def all_connections(self) -> list[Connection]:
        """The group's connections, then the action's own, without repeats."""
        both = [*(self.group.connections if self.group else []), *self.connections]
        return list({c.name: c for c in both}.values())

    @property
    def entrypoint(self) -> str:
        return f"{self.func.__module__}:{self.func.__qualname__}"

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "entrypoint": self.entrypoint,
            "title": self.title,
            "description": self.description,
            "input_schema": input_schema(self.func),
            "output_kind": output_kind(self.func),
            "secrets": self.all_secrets,
            "connections": [c.name for c in self.all_connections],
            "schedule": self.schedule,
            "timeout": self.timeout,
            "group": self.group.manifest_entry() if self.group else None,
            "action": self.action,
            "next": [n.resolve(self) for n in self.next],
            **({"local_only": True} if self.local_only else {}),
            **({"steps": self.steps} if self.steps else {}),
        }

    def call(self, inputs: dict[str, Any]) -> Any:
        """Validate raw JSON inputs against the signature (coercing dates, enums, models) and call."""
        validated = input_model(self.func).model_validate(inputs)
        kwargs = {name: getattr(validated, name) for name in validated.__class__.model_fields}
        return self.func(**kwargs)


def _connection_list(items: list[Connection] | None, where: str) -> list[Connection]:
    for item in items or []:
        if not isinstance(item, Connection):
            raise TypeError(f"{where}: connections takes Connection objects, not {item!r}. "
                            "Define it with Connection('name', provider=...) and pass the object")
    return list(items or [])


def _step_list(items: list[str] | None, where: str) -> list[str]:
    steps = list(items or [])
    if isinstance(items, str) or not all(isinstance(s, str) and s.strip() for s in steps):
        raise TypeError(f"{where}: steps takes a list of step names, e.g. steps=[\"Download\", \"Render PDF\"]")
    steps = [" ".join(s.split()) for s in steps]
    repeated = sorted({s for s in steps if steps.count(s) > 1})
    if repeated:
        raise ValueError(f"{where}: step {repeated[0]!r} is listed twice; each step needs its own name")
    too_long = [s for s in steps if len(s) > 200]
    if too_long:
        raise ValueError(f"{where}: step names must be 200 characters or fewer")
    return steps


# Every @deploy in an imported module lands here; `call manifest` reads it.
registry: dict[str, DeployedFunction] = {}


def deploy(
    func: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    secrets: list[str] | None = None,
    connections: list[Connection] | None = None,
    schedule: str | None = None,
    timeout: int = 300,
    next: list[Next | Callable[..., Any] | str] | None = None,  # noqa: A002 (reads best as @deploy(next=[...]))
    steps: list[str] | None = None,
    _group: Group | None = None,
    _local_only: bool = False,
):
    """Deploy a function to Callables: teammates run it from a web form generated from its type hints.

    Works bare (`@deploy`) or with options (`@deploy(title="Weekly report", secrets=["CRM_TOKEN"])`).

    Args:
        name: Identity on the platform (defaults to the function name). Changing it creates a new
            automation, so pass the old name here if you rename the Python function.
        title: Heading people see (defaults to the name as a sentence, e.g. "Weekly report").
        description: One line shown on the card (defaults to the docstring's first paragraph).
        secrets: Environment variable names to inject at run time; values are set in the web app.
            Read them inside the function with `os.environ["NAME"]`.
        connections: `Connection` objects for accounts each person connects themselves (their Gmail, their
            Slack). Read `conn.token` inside the function: it's for the person running it.
        schedule: Cron expression in UTC (e.g. "0 9 * * MON"). Every input needs a default.
            Usually unnecessary: anyone can schedule a function from the web app.
        timeout: Seconds before the run is stopped (default 300, platform maximum 900).
        next: Actions people can take next, offered with the result: deployed functions, their names, or
            `Next(...)` for a label or field mapping. On table rows (or a single record) inputs are filled from the
            row; a returned file (`-> File`) goes to the action's file input. Builds step-by-step flows.
        steps: The stages each run goes through, in order. The callable's page lists them before it runs, and each
            run shows them as a checklist that ticks off as `with progress.step("...")` blocks finish.

    Inputs: str, int, float, bool, date, datetime, Literal[...]/Enum (dropdown), list[...], X | None,
    Pydantic models and File (upload). Defaults make a field optional.

    Results by return annotation: str -> Markdown, list[dict] -> table, dict/model -> key-value list,
    File/list[File] -> downloads, None -> "Done".

    To organise related functions, deploy them through a `Group` instead: `@backups.deploy(...)`.
    For a tool that only runs on your machine, use `@command` instead.

    Run `call docs` for the full guide and `call check` before pushing.
    """

    def wrap(f: Callable[..., Any]) -> Callable[..., Any]:
        action = name or f.__name__
        fn_name = f"{_group.name}.{action}" if _group else action
        doc = inspect.getdoc(f) or ""
        deployed = DeployedFunction(
            func=f,
            name=fn_name,
            title=title or action.replace("_", " ").capitalize(),
            description=description or doc.split("\n\n")[0],
            secrets=list(secrets or []),
            connections=_connection_list(connections, fn_name),
            schedule=schedule,
            timeout=timeout,
            group=_group,
            action=action,
            next=[n if isinstance(n, Next) else Next(n) for n in (next or [])],
            local_only=_local_only,
            steps=_step_list(steps, fn_name),
        )
        existing = registry.get(fn_name)
        if existing and existing.entrypoint != deployed.entrypoint:
            raise ValueError(
                f"Two functions are deployed as '{fn_name}': {existing.entrypoint} and {deployed.entrypoint}. "
                "Pass name='...' to one of them."
            )
        registry[fn_name] = deployed

        @functools.wraps(f)
        def wrapper(*args, **kwargs):
            return f(*args, **kwargs)

        wrapper.__callables__ = deployed
        return wrapper

    return wrap(func) if func is not None else wrap


def command(
    func: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    title: str | None = None,
    description: str | None = None,
    next: list[Next | Callable[..., Any] | str] | None = None,  # noqa: A002
    _group: Group | None = None,
):
    """A command for your own machine: `call <group> <action> --flags` (or `call <name>`), built from the type
    hints like a deployed action, but never deployed. For tools that read local files, write reports to disk or open
    a browser, so one project needs one CLI and no separate Typer app.

        @audits.command
        def render(slug: str, open_browser: bool = False) -> str: ...

    Takes `name`, `title`, `description` and `next` like `@deploy`. There are no secrets, schedule or timeout:
    it runs in your own environment.
    """
    return deploy(func, name=name, title=title, description=description, next=next, _group=_group, _local_only=True)
