[LiteFunc](../README.md) · [Italiano](functions.it.md)

# Functions

```
data/
  projects/<project>/
    functions/<name>/
      draft/
        handler.py         code (required)
        function.yaml      settings
        requirements.txt   libraries
      tests/               sample requests saved by the console
      versions/            published copies, each with the full list of its libraries
      stash/               drafts set aside
    chains/<name>.yaml     chains
    variables/<name>.env   variables and secrets, one NAME=value per line
    variables/<name>.yaml  groups of variables: several names one after the other, variables: [common, live]
  deployments/<name>/
    active                 number of the active version
    paused.json            suspended scheduled functions, if any
    debug.json             functions whose debug is on, if any
    versions/<number>.yaml functions, chains and name of the variables of each version
  templates/<name>/        your templates: draft/, tests/ and info.json with the description
  tokens.json              names, permissions and hashes of the tokens
  settings.json            settings of the server changed in the console
  actions/                 log of the actions, which token did what: a file for each month
  calls.db                 log of the calls, written by the console
  engines/main/            what the engine writes: its state, the schedules, the calls to take to the log and the recordings of the debug
```

Names use lowercase letters, digits and hyphens. Git keeps drafts, tests, chains and templates; variables, versions, deployments and tokens stay only on this computer: to keep them, make a backup of the `data/` folder. The steps, also to restore it, are in the guide, under **Make a backup**.

```python
from litefunc import Response

def handler(event, context):
    name = event.param("name")   # 422 if missing
    context.log.info("greeting")
    return Response(f"Hello {name}", "text/plain", 200, {"X-Test": "1"})
```

| `event` | Content |
| --- | --- |
| `method`, `path` | `GET`, `/a/b` (the part after the name, empty if missing) |
| `params` | Query and form parameters; a list when repeated |
| `headers` | Lowercase names |
| `body`, `text`, `json()` | Bytes, text, JSON; 422 if unreadable |
| `files["field"]` | `.path` on disk, original `.name`, `.type` |
| `param("name", int, 1)` | A parameter converted to `str`, `int`, `float`, `bool` or `date`; required without a default |
| `json(name=str)` | The body, if it is an object with those fields of those types |
| `file("field")` | The only file of that field |

The last three answer 422, with the reason, if the value is missing or wrong.

`context` holds `folder`, `env`, `log` and what concerns the call: `test`, `attempt`, `last_attempt`, `call`, `schedule`, `due`, `previous`, `function`, `version` and `deployment`. A function can return text, bytes, `None` (204), any value that converts to JSON, dates included, or a `Response`; `raise InvalidData("reason")` answers 422, `raise Failure("reason", 502)` with the given code. The full description, with examples, is in the console: **Guide**, then **The litefunc module**.

Settings in `function.yaml`, with their defaults:

```yaml
language: python
timeout: 30          # seconds
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # labels to filter the list in the console
```

Four entries are optional:

```yaml
public: true                 # without it, it answers only those who have a token
schedule:                    # without it, the function answers HTTP calls
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5", params: { customer: 42 } }
    - { cron: "*/15 * * * *" }
retry:                       # without it, there are no new attempts
  attempts: 3                # new attempts, from 1 to 10
  wait: 10                   # seconds, from 0 to 3600
  policy: doubling           # the wait doubles every time, up to one hour; with fixed it is always the same
variables:                   # those it needs: the console checks that they are there
  names: [SMTP_HOST, SMTP_USER]
  strict: true               # without it, there is only a warning
```

- A cron expression has five fields: minute, hour, day of the month, month, day of the week (0 or 7 is Sunday). Write it in quotes: without them, an initial asterisk has another meaning in YAML. If both the day of the month and the day of the week are given, one of the two is enough.
- The parameters arrive in `event.params`, always as text. They are part of the function and end up in Git: passwords belong in the variables.
- A scheduled function does not answer at its address, not even with `public: true`, but it can be used in a chain. Chains do not start on a schedule.
- `context.due` is the planned moment of the start and `context.previous` the planned start before it, of the same time: between the two is the period to work on, the same in every attempt. `context.last_attempt` says whether it is the last one.
- `variables` is a check, not a limit: the function receives all of them anyway. With `strict` a version of the deployment is not created and not activated if its variables lack one of them, or have it empty, and nobody can remove it while the function is in service. Calls are never stopped.
- There is a new attempt after an exception, when time is up or when a process is interrupted; not after `InvalidData`, `Failure` with a code from 400 to 499 or a `Response` with an error code. Every attempt starts from the beginning, with the request as it was at first, and repeats what had already succeeded too. The caller waits for the outcome of the last one.

Each function runs in a small container of its own, created inside the one of LiteFunc. It sees only its code, its libraries, its variables and the files of the call: not the other projects, and not even the other functions of its own project. How it works, and how to know whether it is active, is in the guide, under **Function isolation**.

You write only in temporary files (`tempfile`), which are deleted when the call ends: next to the code the error is “Read-only file system”. There is no folder to keep data in between one call and the next. Threads and processes still running when `handler` returns are stopped: if you need their work, wait for it first.

## Libraries

In `requirements.txt`, one line per library. For **Run** the name alone is fine; to publish you need the exact version, for example `requests==2.32.5`. If it is missing, publishing is refused and the error suggests the line to write. `-r`, `-e`, paths and addresses cannot be published either.

The version is kept together with the full list, which includes the libraries that those bring along: if the environment is created again, the same ones are installed. In the same deployment two functions can use different versions of a library.

Each project downloads and keeps its own libraries: two projects that use pandas keep it twice. They are installed in a container like the one of the functions, which sees only the folder of the function and the libraries of that project. This is why:

- A library of yours goes in the draft as a ready-made file (`.whl`), which is uploaded from the console with **Files**: for example in a folder `wheels`, with the lines `--find-links wheels` and `mylibrary==1.0`. As a folder of sources it usually cannot be installed, because there you can only read.
- A private index of libraries is given with the variables of `uv` set on the service, for example `UV_INDEX`, in `environment` of `compose.yaml` or in `env` of the Nomad job. `~/.netrc` and the personal settings of `uv` are not read, and `UV_CACHE_DIR` has no effect. A file named by a `UV_…` variable or by `SSL_CERT_FILE` is seen only if it is under `/etc` or `/usr` of the container.
- Careful: what you write in those variables, and under `/etc`, can be read by whoever writes functions, in any project. If a password is needed, use one that only allows downloading.

## Chains

A chain runs several functions in a row with a single call: what one returns becomes the request of the next, whatever the content. It is a `data/projects/<project>/chains/<name>.yaml` file, which you can also create and try from the console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST -H "X-LiteFunc-Token: $TOKEN" localhost:8080/<deployment>/<name>
```

- A chain does not say which versions to use: it uses those of the deployment, which must therefore include all its functions. In a trial it uses the drafts, or the versions chosen in the Test tab. `methods` does not matter, because it concerns direct calls only.
- The deployment keeps a copy of the chain. To use what you save later, create a new version and choose **current in the project** next to the chain: the initial choice is the copy of the active version.
- With `public: true` next to `steps` the chain answers anyone. Only what the chain says counts: its functions stay closed at their own addresses. Write exactly `true`: other words, such as `yes`, are an error.
- The first function receives the whole request, attachments included; the others only the previous result, with its type, and their own `params`, which arrive as text.
- If a function returns `Stop(…)`, the next ones do not run and that result is the response of the chain, without an error.
- If a function fails, or answers with a code outside 200-299, the chain stops. To whoever sends a token with `call` the error names the step: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Timeout, memory, request size and new attempts apply to each step, with the settings of its function: only the failed step is repeated, not those before it.

## Zip files

To move a function to another instance, open it, press **More** and then **Download zip**; in the other console press **Upload zip**. It goes into the open project. The zip contains the saved draft, the tests and the latest published version, to be included in a deployment. Libraries are not in the zip: they are installed at the first call, which needs the Internet. The variables are never there: they belong to the project. When downloading you can choose to add the execution logs, in `logs/calls.csv`, and the version history: they are there for analysis and are never uploaded back.

To prepare a zip by hand, start from **Download the template** in the upload dialog: it needs one folder per function, laid out as in `data/projects/<project>/functions/`. Before uploading, the console shows what will happen. What already exists is not touched. Limits: 50 MB for the zip; 200 MB and 5000 files once extracted, not counting logs and earlier versions.

A zip contains code that will run: upload only those you trust.
