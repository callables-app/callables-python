# Writing Callables automations

Callables turns Python functions into web forms that non-technical teammates run. A developer decorates a function with `@deploy` and pushes the repo. The platform builds it and shows each function as a form, generated from the type hints, with run history. People can also schedule runs from the web app.

This guide matches the installed SDK version. The full docs, including setup, secrets, connections, schedules, sharing and limits, are at https://callables.app/docs. Every page is also served as Markdown: add `.md` to its URL (for example https://callables.app/docs/inputs.md), or read https://callables.app/llms.txt for an index.

The person running an automation can't see the code, a traceback or a terminal. Everything they see comes from the decorator, the docstring, the parameter names and types, and the return value. Write for them.

## The loop

1. Write or change a function decorated with `@deploy`.
2. `call check` (or `call check --json`) lists every problem a deploy would hit, with a fix for each. Exit code 1 means the deploy would fail.
3. `call local <name> -i key=value --json` runs the function on this machine, with the same input validation as the platform (`call local --help` lists the functions and their inputs). A grouped function's name always includes its group: `call local gmail.recent_senders`, or `call gmail recent_senders` as a command. It loads the project's `.env` first, so it finds the secrets the platform would give it.
4. Push. The platform builds and deploys on push.

Run `call check` before every push. If any module fails to import, nothing is published.

### First-time setup

1. Install the CLI into the project's virtualenv: `pip install callables`. Keep it out of `requirements.txt`, because the platform adds its own copy.
2. The project must be a GitHub repo, unless it's uploaded as a .zip or an assistant deploys it through the MCP server (see Deploying without git). Callables deploys a repo and branch, not a local folder. Commit and push it first, with `.env`, key files and data kept out by `.gitignore`.
3. In the web app, open **New project**. Pick the repo and branch (install the GitHub App when asked), then **Connect and deploy**. The first deploy starts right away.
4. Set the secrets your functions declare on the project page. Each secret belongs to that one project. After that, every push to the branch deploys.

### Deploying without git

A project can also be uploaded as a .zip of its folder from **New project** in the web app, or deployed by an assistant connected to the Callables MCP server (https://callables.app/docs/mcp). The assistant sends the project's files with `deploy_files`, follows the build with `get_deploy`, runs the function with `run_callable` and checks recent runs with `list_runs`. Each upload replaces the project's text files, so send every file each time. `.env` files are never uploaded. The person sets secrets on the project's page in the web app; never ask for keys in the chat.

## Anatomy

```python
from datetime import date
from typing import Literal

from callables import deploy


@deploy(title="Closed deals", secrets=["CRM_TOKEN"], timeout=120)
def closed_deals(region: Literal["NA", "EMEA", "APAC"] = "NA", since: date | None = None,
                 min_value: int = 0) -> list[dict]:
    """Deals closed in a region, newest first.

    Pulls from the CRM; amounts are in USD.
    """
    ...
```

- `name`: the function's identity on the platform. It defaults to the function name. **Renaming it creates a new automation**, and the old one's history and schedules stay behind. Pass `name="..."` to keep the identity if you rename the Python function.
- `title`: the card and page heading. It defaults to the name, turned into a sentence.
- `description`: the first paragraph of the docstring is the default. Write one plain-language sentence about what it does for the person.
- `secrets`: names of environment variables, which builders set on the project in the web app (each secret belongs to one project; there are no workspace-wide ones). Read them with `os.environ["CRM_TOKEN"]`. Never hard-code credentials and never take them as inputs. A declared secret that nobody has set doesn't block the run: the variable is simply missing, and builders see a "missing secrets" warning. For an optional secret, declare it and read it with `os.environ.get(...)`. Locally, `call local` and `call <group> <action>` load `.env` from the build folder, then the folder you run from, then the top of the git repo (handy when one repo holds several projects), without overriding variables already set in your shell. The platform never reads `.env`. Each secret is a single value, so a key file such as a `.pem` goes in as the file's contents, and the code reads it from the variable.
- `connections`: `Connection` objects for accounts each person connects themselves, such as their Gmail. See Connections below.
- `timeout`: in seconds. The default is 300 and the maximum is 900.
- `schedule`: a cron expression in UTC, for schedules owned by the code. Only use it when the user asks for one. Anyone can add a schedule in the web app, so you usually don't need it.
- `steps`: the stages each run goes through, in order, e.g. `steps=["Download data", "Render PDF", "Email report"]`. See Progress below.

## Groups: organise related functions

A project (one repo) can hold many functions. Put related ones in a `Group`, like a Typer sub-app. People see them as one section of the project in the web app, and you run them as `call <group> <action>`.

```python
from typing import Literal

from callables import Group

backups = Group("backups", title="Database backups", description="Postgres dumps to object storage",
                secrets=["SPACES_KEY", "SPACES_SECRET"])   # given to every action in the group


@backups.deploy(title="Back up now", secrets=["DATABASE_URL"])
def run(env: Literal["prod", "staging"] = "prod", keep: int = 7) -> str:
    ...


@backups.deploy(title="List backups")
def list_all(days: int = 30) -> list[dict]:
    ...
```

```bash
call backups --help       # the group's actions
call backups run --help   # flags, from the type hints
call backups run --env staging --keep 3
```

- A group name is lowercase letters, digits, `-` or `_`, and can't be a built-in command (`check`, `local`, ...). Define each group once and import it wherever you need it.
- An action's full name is `<group>.<name>`, e.g. `backups.run`. Use that with `call local`.
- A function's name is its identity on the platform. Moving an existing function into a group gives it a new name, so it starts with fresh run history and sharing settings.
- A plain `@deploy` still works. Those functions appear in the project without a section, and run as `call <name> --flags`.

### Local commands

Some tools only make sense on your own machine: they read local files, write reports to disk or open a browser. Write them with `@command` (or `@group.command`) instead of `@deploy`, so the project has one CLI and no separate Typer app:

```python
from callables import Group

audits = Group("audits", title="Audits")


@audits.command
def render(slug: str, open_browser: bool = False) -> str:
    ...
```

- They run as `call audits render --slug x` and with `call local`, with flags from the type hints, like any action. `call check` lists them as "(local only)".
- They're never deployed: the platform doesn't see them and nobody can run them from the web app. `@command` takes `name`, `title`, `description` and `next`, but no `secrets`, `schedule` or `timeout`, because it runs in your own environment (`call` loads the project's `.env` for it). A deployed action's `next=` can't point at one.
- Their module is still imported when the platform builds, so keep imports that only work locally inside the function.
- Return the result instead of printing it. The CLI prints what you return (a table as aligned columns in a terminal, JSON when piped), so printing it as well shows it twice. Keep prints for progress.
- To deploy one later, change `@command` to `@deploy`. It keeps its name.

## Flows: what to do next with a result

Chain actions into step-by-step flows with `next=`. The next actions are offered with every result. On a table result, each row (or a single dict/model result) offers them with their inputs filled in from that row. When the function returns a file, the file is passed to the next action's file input. Every step is still an ordinary action: it can be run on its own, scheduled or shared separately.

```python
from typing import Literal

from callables import Group, Next

users = Group("users", title="Users")


@users.deploy(title="Make admin")
def make_admin(user_id: int) -> str: ...


@users.deploy(title="Subscription requirement")
def set_subscription(user_id: int, required: Literal["Required", "Not required"]) -> str: ...


@users.deploy(title="Find user", next=[make_admin, Next(set_subscription, label="Change subscription", user_id="id")])
def search(query: str) -> list[dict]:
    return [{"id": 42, "user_id": 42, "name": "Ann Lee", "email": "ann@example.com"}]
```

- An action's inputs are filled from result fields with the same name. `Next(action, user_id="id")` maps a field with a different name, and `label=` changes the button text.
- `next` takes deployed functions, or names (`"make_admin"`, or `"users.make_admin"` for another group's action) when the action is defined further down.
- **Files:** when a function returns one file (`-> File`) and the next action takes a file, that file goes to the action's file input: its only one, or its only required one. Files saved with `save_file` aren't passed along. A row's values can't fill a file input, and `call check` warns when a next action needs a file that nothing hands it.

  ```python
  @deploy(title="2. Verify websites")
  def verify_websites(sheet: Annotated[File, accept(".csv")], max_businesses: int = 200) -> File: ...


  @deploy(title="1. Find prospects", next=[verify_websites])
  def find_prospects(town: str) -> File:
      ...
      return File("/tmp/prospects.csv", name="prospects.csv")
  ```

- In the web app, each result row gets a button per next action. It opens that action's form with the row's values filled in, and the new run links back to the one it came from. Other results get one Next button per action under the result, and a passed-along file is already attached to the form.
- In a terminal, `call users search --query ann` lists the rows (if the result has any), asks which one and what to do next, prompts for the inputs the row didn't fill, and runs it. Press Enter to stop. Scripts and `--json` get plain output with no prompts.
- People only see next actions they're allowed to run.
- If a result tells people to run another step ("Next: upload this to step 2"), use `next=` instead of writing it in the text. Text isn't clickable, and `next=` carries the file or row values along.

## Connections: act on the person's own account

Use a connection when each person should use their own account (their Gmail, calendar, Slack, GitHub). Use secrets when every run should share one account.

```python
from callables import Connection, deploy

google = Connection("google", provider="google", scopes=["gmail.modify", "calendar.readonly"])


@deploy(title="Triage my inbox", connections=[google])
def triage_inbox() -> str:
    headers = {"Authorization": f"Bearer {google.token}"}
    ...
```

- The developer brings the OAuth app. Create it in the service's console with the redirect URI `https://callables.app/connections/callback`. Its client ID and secret are project secrets: by default `<NAME>_CLIENT_ID` and `<NAME>_CLIENT_SECRET` (`GOOGLE_CLIENT_ID` for a connection named `google`), or name them with `client_id=Secret("MS_CLIENT_ID")` and `client_secret=Secret("MS_CLIENT_SECRET")`. Several connections can share one app's secrets. `call check` lists what each connection reads.
- Never write an app's details in code. `Secret("NAME")` names a project secret on Callables, and an environment variable (or `.env`) locally. It's a reference, not a read: Callables reads connection settings at build time, before secrets exist, and signs people in without running your code.
- Any `{placeholder}` in a connection's URLs or `authorize_params` is filled from `values`, so any service works without an SDK change: `Secret("NAME")` for a value that's the same for everyone (`Secret("NAME", default="...")` makes it optional), `Ask("prompt")` for one each person types when they connect (their Shopify store; the Connect button shows a text box, and `call connect` asks in the terminal), or a plain string for a constant. Every placeholder must be filled, and every value must match a placeholder, or the connection fails at import with the fix.
- Presets: `google`, `microsoft`, `slack`, `github`, `notion`. Presets accept short scope names (`"gmail.modify"`) and handle the service's quirks, such as asking for offline access. Microsoft's URLs contain `{tenant}`, `"common"` by default; a single-tenant app passes its Directory (tenant) ID: `values={"tenant": Secret("MS_TENANT_ID")}`.
- Any other OAuth 2.0 service: pass `authorize_url`, `token_url` and `scopes` instead of `provider`. Options for services that differ: `authorize_params`, `token_endpoint_auth_method="client_secret_basic"`, `token_request_format="json"`, `scope_separator=","`, `scope_param`, `pkce=True`, `token_path`, `userinfo_url`, `account_field`, `revoke_url`. For example `Connection("okta", authorize_url="https://{domain}/oauth2/v1/authorize", token_url="https://{domain}/oauth2/v1/token", values={"domain": Secret("OKTA_DOMAIN")})`.
- During a run: `.token` (valid for the whole run), `.account`, `.scopes_granted`, `.extra`. A module-level object is safe because every run is its own process, for one person. The token is also in `<NAME>_ACCESS_TOKEN`. Read `.token` inside the function, never at module level, and never print it.
- Each person connects once per project, on the service's own consent screen, the first time they open a function that needs it. A run uses the connection of the person who started it, or of the person who made the schedule, never anyone else's. If they haven't connected, the run doesn't start.
- The connection's name is its identity. Renaming it makes everyone connect again. Use one connection per service per project with every scope the project needs.
- `Group(..., connections=[google])` declares a connection for every action in a group.
- Locally, run `call connect` once (it shows the project's connections and their state in a menu: arrow keys or a number to pick; `call connect <name>` goes straight to one): it signs you in through the browser with your own OAuth app (put the connection's secrets in `.env`, and add `http://localhost:8765/callback` as a redirect URI on the app), keeps the tokens in your user config folder, and `call local` refreshes them. `call disconnect <name>` forgets them. A `<NAME>_ACCESS_TOKEN` you set yourself (shell or `.env`) wins, for CI or a token from elsewhere. Builders try the deployed flow from the project page's Connections card.
- Ask for the narrowest scopes that work. Never take tokens, passwords or account emails as form inputs.
- Full reference: https://callables.app/docs/connections

## Inputs: type hints become the form

| Type hint | Form field |
|---|---|
| `str` | text box |
| `int`, `float` | number |
| `bool` | checkbox |
| `date`, `datetime` | date or date-time picker |
| `Literal["a", "b"]` or an `Enum` | dropdown |
| `list[str]` and so on | list editor |
| `X \| None = None` | optional field |
| a Pydantic model | grouped sub-form |
| `File`, or `Annotated[File, accept(".csv")]` | file upload |

- A default value makes the field optional and prefills it. A parameter without a default is required.
- Parameter names become labels: `min_value` shows as "Min value". Choose names that read well.
- Prefer `Literal[...]` over free text whenever the valid values are known.
- Not supported: `*args`, `**kwargs`, `Callable` or arbitrary classes. `call check` names the offending parameter.
- Avoid `dict` inputs. They show as a raw JSON box, so use a Pydantic model instead.
- Inputs are validated and coerced before your function runs. A `date` arrives as a `datetime.date`, and a model arrives as an instance.

## Results: the return type picks the display

| Return annotation | Shown as |
|---|---|
| `-> str` | Markdown (headings, lists, links and tables work) |
| `-> list[dict]`, a list of models, or a DataFrame | a table with CSV download |
| `-> dict` or a Pydantic model | a key-value list |
| `-> File` or `-> list[File]` | download buttons |
| `-> None` | "Done" |
| missing or anything else | raw JSON (avoid this) |

Always annotate the return type. Keep table rows flat (scalar values) and use readable keys, because the keys become column headers.

## Files

```python
from typing import Annotated

from callables import File, accept, deploy, save_file


@deploy(title="Clean up a contact list")
def clean_contacts(sheet: Annotated[File, accept(".csv")]) -> File:
    """Removes duplicate rows and fixes capitalisation."""
    rows = sheet.read_text().splitlines()            # also: .read_bytes(), .open(), .path, .name, .size
    save_file(f"{len(rows)} rows in".encode(), name="summary.txt")   # an extra download
    out = "/tmp/clean.csv"
    ...
    return File(out, name=f"clean-{sheet.name}")
```

- A `File` parameter is an upload field. Use `accept(...)` to limit the file types.
- Returning `File` gives the person a download. `save_file(path_or_bytes, name=...)` adds more downloads alongside any return value. It needs `name=` when you pass bytes.
- Locally, pass a file with `-i sheet=@path/to/file.csv`. Outputs land in `./callables-output/`.
- Limits: 100 MB per upload, and 100 MB and 20 files of output per run. Files are deleted after 24 hours.
- Functions with file inputs can't be scheduled.

## Progress: show what a long run is doing

People watch a run's page while it works. For anything that takes more than a few seconds, tell them what's happening:

```python
from callables import deploy, progress


@deploy(title="Weekly report", steps=["Download data", "Render PDF", "Email report"])
def weekly_report(send: bool = True) -> str:
    with progress.step("Download data"):
        for account in progress.iter(accounts, "Fetching accounts", unit="accounts"):
            ...
    with progress.step("Render PDF"):
        ...
    if not send:
        progress.skip("Email report", reason="send was off")
    else:
        with progress.step("Email report"):
            ...
    return "Sent"
```

- `progress(text, done=None, total=None, unit=None)`: the run's main status line, with a bar when you pass counts. Without `total` it shows a running count ("120 so far"). With one, the bar fills and the page estimates the time left. `unit` labels the count: "120 / 400 invoices".
- `progress.iter(items, text, total=None, unit=None)`: loop with a bar. It counts each item when the loop body is done with it and takes the total from `len()`. This is usually all you need.
- `progress.bar(text, total=None, unit=None, parent=None)`: a separate bar, for work running at the same time (threads, async tasks). It has `.update(done=, text=, total=)`, `.advance(n=1)` (safe to call from many threads, so workers can share one bar) and `.close()`. Use it as `with progress.bar(...) as bar:` and it closes itself. For a pool of workers, prefer one shared bar that each worker advances over one bar per worker: the page shows a handful of bars at most.
- `progress.step(name, id=None)`: a `with` block that's one item of the run's checklist: running, then done, or failed if the block raises (the exception carries on as usual). Each step is timed. Steps can run at the same time, and bars can nest under one with `parent=step`.
- `steps=[...]` in `@deploy`: the checklist, shown on the callable's page before it runs and on each run with every item waiting. A step matches a declared one by name; pass `id="Render PDF"` when the label you show differs. Steps that aren't declared still show up where they happen. Without `steps`, the callable's page shows the steps the last successful run went through, as "Usually: …". `call check` warns about step names in your code that aren't in the list.
- `progress.plan([...])`: replaces the declared steps for this run, when the stages depend on the inputs.
- `progress.skip(name, reason=None)`: marks a planned step skipped, with a reason people see. Steps that never ran are marked for you when the run ends: skipped if it succeeded, not reached if it failed.
- Locally, all of these print plain lines to stderr (`[progress] Fetching accounts (3/40 accounts)`, `[step] ✓ Render PDF (2.1s)`), so the code runs the same way anywhere. Updates are rate-limited, so calling them in a tight loop is fine.
- Steps are for a handful of named stages. Anything that repeats per item (one per file, one per row) is a bar, not a step.

## Alerts: tell people when something happens

```python
from callables import alert

alert("Stripe balance below $100", detail=f"Balance is ${balance}", level="warning", key="low-balance")
```

- `alert(title, detail=None, level="info", key=None)` notifies the person the run runs as: whoever started it, or for a scheduled run the person it runs as. It arrives on their phone (the mobile app) and in the web app while the run is still going, and shows on the run's page. Your code says what happened; it never chooses who hears about it or how.
- `level` is `"info"`, `"warning"` or `"error"`. `title` is the lock-screen text (200 characters max); `detail` is shown when it's opened (2,000 max).
- `key` deduplicates: alerts with the same key from the same callable are sent at most once an hour, and repeats only add to a count. Use it for anything a frequent schedule would otherwise send every run.
- A run sends at most 5 alerts; any more are grouped into one "and N more". Secrets are removed from alert text, as from logs.
- `alert()` is for telling the people who run the automation that something happened. To message a Slack channel or a customer, use that service from your code (a connection or an API key) instead.

## Progress and alerts from other languages

Each call above prints one line to stdout that starts with a marker, followed by JSON. Any program can print the same lines (keep each under 10,000 characters, one per write):

```
__CALLABLES_PROGRESS__{"id": "main", "kind": "bar", "text": "Fetching", "done": 3, "total": 10, "unit": "files", "state": "running"}
__CALLABLES_PROGRESS__{"id": "step:Render PDF", "kind": "step", "text": "Render PDF", "state": "done"}
__CALLABLES_PROGRESS__{"kind": "plan", "steps": ["Download data", "Render PDF"]}
__CALLABLES_ALERT__{"title": "Balance low", "detail": "...", "level": "warning", "key": "low-balance"}
```

Each progress line is the whole current state of the item with that `id`. `kind` is `bar` or `step`, and `parent` nests it under another item's `id`. A bar's `state` is `running` or `closed`; a step's is `running`, `done`, `failed` or `skipped` (with an optional `reason`).

## Runtime environment

- Each run gets a fresh sandbox on Debian 13 (trixie). It runs as a non-root user and has internet access.
- **Python version:** taken from `.python-version` (e.g. `3.13`), else the newest version your `pyproject.toml` `requires-python` allows, else 3.12. Supported: 3.11 to 3.14.
- **Python dependencies** come from `requirements.txt` at the repo root, or from `[project].dependencies` in `pyproject.toml`. **Don't list `callables`.** The platform installs its own matching copy.
- **Automations in a subfolder:** by default the whole repo is built. To build only one folder, add `callables.toml` at the repo root containing `root = "automations"` (or `[tool.callables] root = "automations"` in `pyproject.toml`). Then only that folder goes into the image, and its own `requirements.txt`, `apt.txt` and `.python-version` are used. Code in it can't import from the rest of the repo. `call check`, `local` and `manifest` use the same folder when run from the repo root.
- **Several projects from one repo:** one repo can back several projects, one per folder. Set **Folder** when creating the project in the web app, or change it later on the project page, which redeploys (it takes priority over `root` in `callables.toml`), and each folder builds with its own `requirements.txt`, `apt.txt` and `.python-version`. A push rebuilds only the projects whose folder changed. Each project has its own secrets and counts toward the plan's project limit. Locally, pass `--root automations/email` to `call check`, `local` and `manifest`.
- **Sharing code between folders (`include`):** a folder built on its own can't import from the rest of the repo, unless it lists the folders it needs in its own `callables.toml`: `include = ["shared", "google/gmail"]` (paths from the top of the repo). The build then holds the folder and those folders at their repo paths, so imports work exactly as when the whole repo is built: `from google.gmail.gmail_api import Gmail`, and the folder's own modules by their full path (`recipes.seo.report`). Callables in an included folder deploy too. Dependencies, `apt.txt` and `.python-version` come from the folder itself, and dependencies must be in its `requirements.txt`. A push that changes an included folder rebuilds the project. `call check --root recipes/seo` reports any import from a folder that isn't included.
- **Writable space:** your home directory (`~`), and `/tmp`, which is limited to 256 MB. Your code in `/app` is read-only. Every run starts fresh, so nothing persists between runs. Keep state in your own database or storage.
- **Running downloaded binaries:** `/tmp` doesn't allow running programs, so a binary downloaded there fails with `Permission denied`. Put it under `~` and `chmod +x` it. Better still, install the tool with `apt.txt` (below).
- Every module that imports `callables` and mentions `deploy` is imported at build time. Keep import-time code cheap and free of side effects: no network calls, and no reading secrets at module level. Read secrets inside the function.
- `print()` output and `logging` show as the run's logs. Tracebacks are shown only to builders, never to the person running the automation.

## System packages

When a function shells out to a command-line tool (a converter, a database client, a headless browser), list the Debian packages it needs in `apt.txt` at the repo root:

```
# apt.txt: one package per line
ffmpeg
poppler-utils
```

- Names only, no versions. You get the version Debian 13 (trixie) ships, which stays the same apart from security fixes. If the tool talks to an outside service, check that this version works with it.
- Packages are installed without their "recommended" extras. If a tool is missing something (fonts, for example), list that package too.
- They're installed once per change to `apt.txt`, not on every push.
- `call local` uses the tools on your own machine, so install them there too to test.

## Memory and CPU

You don't size anything. A run can use memory and CPU up to your organisation's plan limit, and usage is billed on what the run actually used, not on the limit. Builders see each run's peak memory and CPU time on its page.

If a run goes over the memory limit, it fails with an error that says so. Fix it by using less memory (process files in chunks, stream instead of loading everything, free large objects you're done with), or move to a bigger plan. Child processes count toward the same limit.

Each plan includes an amount of usage per billing period. On a trial or the Free plan, reaching it cancels queued and running runs, and new runs and schedules wait until the next period or until the workspace picks a plan. Paid plans keep running and are billed for the extra usage.

## Errors people will see

Raise exceptions with messages written for the person running the automation. They see `ValueError: No deals found for EMEA since 2026-01-01`, so make it say what to change. For bad input, raise `ValueError` with a message about that field.

## Commands

- `call check [--json]`: problems a deploy would hit, with fixes. Exit code 1 on errors.
- `call <group> <action> [--flags]` (or `call <function> [--flags]`): run a function like a CLI command. Each input is a flag (`days` becomes `--days`, a bool becomes `--dry-run/--no-dry-run`, a list takes several values). Add `--help` to see them. Loads the project's `.env` first, like `call local`.
- `call local <name> [-i key=value ...] [--json]`: run a function on this machine, after loading the project's `.env` (variables already set win). Values are parsed as JSON when possible, and `@path` passes a file. `--json` prints one JSON object on stdout (`ok`, `value`, `files`, `error`, `field_errors`), and the function's own prints go to stderr.
- `call connect [name]` / `call disconnect [name]`: with no name, a menu of the project's connections and their local state; sign in to a connection's service on this machine (or forget it), so `call local` runs with your own account. `--port` changes the local redirect port, `--no-browser` prints the link.
- `call manifest`: the full JSON the platform reads, including each input's JSON Schema. Local `@command`s are left out.
- `call docs`: prints this guide.
- `call init`: an example automation plus agent instructions (`.claude/skills/callables/SKILL.md` and an `AGENTS.md` section). Run it again after upgrading the SDK to refresh the instructions.
