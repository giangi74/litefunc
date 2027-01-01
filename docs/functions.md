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
    variables/<name>.yaml  groups of variables: several names in order, variables: [common, live]
  deployments/<name>/
    active                 number of the active version
    paused.json            suspended scheduled functions, if any
    debug.json             functions with debugging turned on, if any
    versions/<number>.yaml each version's functions, chains and variables name
  templates/<name>/        your templates: draft/, tests/ and info.json with the description
  tokens.json              names, permissions and hashes of the tokens
  settings.json            server settings changed in the console
  actions/                 activity log, which token did what: one file per month
  calls.db                 call log, written by the console
  engines/main/            what the engine writes: its state, the schedules, the calls to add to the log and the debug recordings
```

Names use lowercase letters, digits and hyphens. Git stores drafts, tests, chains and templates; variables, versions, deployments and tokens stay only on this computer: to keep them safe, back up the `data/` folder. The guide explains how to do it, and how to restore it, under **Make a backup**.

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

The last three return 422, with the reason, if the value is missing or wrong.

`context` holds `folder`, `env`, `log` and information about the call: `test`, `attempt`, `last_attempt`, `call`, `schedule`, `due`, `previous`, `function`, `version` and `deployment`. A function can return text, bytes, `None` (204), any value that can be converted to JSON, including dates, or a `Response`; `raise InvalidData("reason")` returns 422, and `raise Failure("reason", 502)` returns the given code. The full description, with examples, is in the console: **Guide**, then **The litefunc module**.

Settings in `function.yaml`, with their defaults:

```yaml
language: python
timeout: 30          # seconds
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # labels for filtering the list in the console
```

Four entries are optional:

```yaml
public: true                 # without it, the function responds only to callers with a token
schedule:                    # without it, the function responds to HTTP calls
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5", params: { customer: 42 } }
    - { cron: "*/15 * * * *" }
retry:                       # without it, there are no retries
  attempts: 3                # retries, from 1 to 10
  wait: 10                   # seconds, from 0 to 3600
  policy: doubling           # the wait doubles every time, up to one hour; with fixed it stays the same
variables:                   # the ones it needs: the console checks that they are there
  names: [SMTP_HOST, SMTP_USER]
  strict: true               # without it, you only get a warning
```

- A cron expression has five fields: minute, hour, day of the month, month, day of the week (0 or 7 is Sunday). Write it in quotes: without them, a leading asterisk has a different meaning in YAML. If both the day of the month and the day of the week are given, it is enough for one of them to match.
- Parameters arrive in `event.params`, always as text. They are part of the function and end up in Git: passwords belong in the variables.
- A scheduled function does not respond at its address, not even with `public: true`, but it can be used in a chain. Chains cannot be scheduled.
- `context.due` is the scheduled start time and `context.previous` the previous scheduled start for the same time: the period to work on lies between the two, and is the same in every attempt. `context.last_attempt` tells you whether this is the last one.
- `variables` is a check, not a restriction: the function receives all the variables anyway. With `strict`, a deployment version cannot be created or activated if one of them is missing or empty, and nobody can remove it while the function is online. Calls are never blocked.
- A function is retried after an exception, a timeout or an interrupted process, but not after `InvalidData`, `Failure` with a code from 400 to 499, or a `Response` with an error code. Every attempt starts from scratch, with the original request, and also repeats whatever had already succeeded. The caller waits for the outcome of the last one.

Each function runs in its own small container, created inside the LiteFunc container. It sees only its code, its libraries, its variables and the files of the call, not other projects, and not even the other functions in its own project. The guide explains how this works, and how to tell whether it is active, under **Function isolation**.

You can write only to temporary files (`tempfile`), which are deleted when the call ends: writing next to the code fails with “Read-only file system”. There is no folder for keeping data between calls. Threads and processes still running when `handler` returns are stopped: if you need their work, wait for them to finish.

## Libraries

In `requirements.txt`, write one library per line. For **Run** the name alone is enough; to publish you need the exact version, for example `requests==2.32.5`. If it is missing, you cannot publish, and the error suggests the line to write. `-r`, `-e`, paths and addresses cannot be published either.

Each version is stored with the full list of its libraries, including their dependencies: if the environment is recreated, the same ones are installed. Two functions in the same deployment can use different versions of a library.

Each project downloads and keeps its own libraries: if two projects use pandas, it is stored twice. Libraries are installed in a container like the one functions run in, which sees only the function's folder and that project's libraries. This is why:

- To use your own library, add it to the draft as a prebuilt file (`.whl`), uploaded from the console with **Files**: for example in a `wheels` folder, with the lines `--find-links wheels` and `mylibrary==1.0`. A folder of source code usually cannot be installed, because that location is read-only.
- To use a private library index, set `uv` variables on the service, for example `UV_INDEX`, in `environment` in `compose.yaml` or in `env` in the Nomad job. `~/.netrc` and your personal `uv` settings are not read, and `UV_CACHE_DIR` has no effect. A file named by a `UV_…` variable or by `SSL_CERT_FILE` is visible only if it is under `/etc` or `/usr` in the container.
- Be careful: anyone who writes functions, in any project, can read what you put in those variables and under `/etc`. If a password is needed, use one that only allows downloads.

## Chains

A chain runs several functions in sequence with a single call: what one returns becomes the request of the next, whatever the content. It is a `data/projects/<project>/chains/<name>.yaml` file, which you can also create and run from the console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST -H "X-LiteFunc-Token: $TOKEN" localhost:8080/<deployment>/<name>
```

- A chain does not say which versions to use: it uses those of the deployment, which must therefore include all its functions. A test run uses the drafts, or the versions chosen in the Test tab. `methods` has no effect, because it applies only to direct calls.
- The deployment keeps a copy of the chain. To use later changes, create a new version and choose **current in the project** next to the chain: by default, the copy from the active version is selected.
- With `public: true` next to `steps`, the chain responds to anyone. Only the chain's own setting counts: its functions stay protected at their own addresses. Write exactly `true`: other words, such as `yes`, are an error.
- The first function receives the whole request, attachments included; the others receive only the previous result, with its type, and their own `params`, which arrive as text.
- If a function returns `Stop(…)`, the next ones do not run and that result is the response of the chain, without an error.
- If a function fails, or returns a code outside 200-299, the chain stops. For callers whose token has `call`, the error names the step: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Timeout, memory, request size and retries apply to each step, with the settings of its function: only the failed step is repeated, not the ones before it.

## Zip files

To move a function to another instance, open it, press **More** and then **Download zip**; in the other console press **Upload zip**. The function goes into the open project. The zip contains the saved draft, the tests and the latest published version, ready to be included in a deployment. Libraries are not in the zip: they are installed on the first call, which needs Internet access. Variables are never included: they belong to the project. When downloading you can choose to add the execution logs, in `logs/calls.csv`, and the version history: they are there for analysis and are never uploaded back.

To prepare a zip by hand, start from **Download the template** in the upload dialog: you need one folder per function, laid out as in `data/projects/<project>/functions/`. Before uploading, the console shows what will happen. Existing functions are left unchanged. Limits: 50 MB for the zip; 200 MB and 5000 files once extracted, not counting logs and previous versions.

A zip contains code that will run: upload only zips you trust.
