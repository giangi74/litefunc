<div align="center">

<img src="src/litefunc/static/logo.svg" width="120" alt="">

# LiteFunc

**Light functions. Your server.**

[Italiano](README.it.md)

</div>

Lightweight Python functions on your own server, or on your own computer. Each function is a folder with Python code; the engine runs it in a separate process for every HTTP call, or on a schedule. A web console lets you write, test and publish functions, organized into projects. A deployment determines which versions are online, and you can roll back at any time. A function responds only to callers with a token, or to anyone if you make it public. The console and the error messages are available in English and Italian.

<img src="docs/images/console.png" alt="The console: the code of a function, and the result of a test run">

| ![The page for activating a deployment version](docs/images/activation.png) | ![A chain of two functions, and the result of a test run](docs/images/chain.png) |
| --- | --- |
| Before a version goes online, a page shows what will change | A chain runs several functions in sequence |
| ![The dashboard, with the calls from the last 24 hours](docs/images/dashboard.png) | ![The token list, with their permissions](docs/images/tokens.png) |
| Calls, errors and durations for all projects | Each token defines what it can do, and where |

## Getting started

You need Docker and Git. Download the project and start it:

```bash
git clone https://github.com/giangi74/litefunc.git
cd litefunc
docker compose up -d --wait
```

> [!NOTE]
> **On Linux, if your user ID is not 1000** (run `id -u` to see it), do this first. If you have already run `docker compose up`, run it again afterwards:
>
> - **Any number except 0**: write your user and group IDs to the `.env` file, next to `compose.yaml`. Every `docker compose up` needs them, including later ones:
>
>   ```bash
>   printf 'LITEFUNC_UID=%s\nLITEFUNC_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
>   ```
>
> - **0**, the root user: LiteFunc cannot isolate functions when it runs as root. Leave it running as user 1000, don't create `.env`, and make that user the owner of the data folder: `sudo chown -R 1000:1000 data`.

Two programs start. The **engine**, on port 8080, handles the calls and starts the scheduled functions. The **console**, on port 8081, is the web page you work in. The engine does not depend on the console: if the console stops or is busy, the functions keep responding.

The first time, Docker downloads the prebuilt image, for Intel, AMD and ARM processors. If you changed the code, add `--build`: the image is built from this folder.

Create a management token, your key to the console:

```bash
docker compose exec console litefunc token create laptop
```

It can do everything and lasts 90 days. The secret, which starts with `lf_`, is shown only once: copy it, open <http://localhost:8081/console> and paste it there. You can run the command again at any time, for example if you lose the token or it expires.

Run it exactly as shown: `docker compose exec` runs as the service's user, and the engine's container has read-only access to the data. If another user, such as root, creates the token, the service cannot read the token file, and every request with a token gets a 500 until `data/tokens.json` and `data/tokens.lock` belong to the right user again.

Then open **Monitor**: under **Function isolation** it should say **Active**. This means that each function sees only its own files, and not the secrets of other projects. On Ubuntu 23.10 and later, you need to change a server setting first. The guide explains which one, and what to do in other cases, under **Function isolation**.

## The first call

The project `examples` contains two commented functions to get you started. To put them online:

1. In the console, open the `examples` project, then open `hello` and press **Publish**: this creates version 1. Do the same with `text-stats`.
2. Next to **Deployments** press **+**, type the name `demo`, choose version 1 of both and press **Create version**.
3. In the version's row press **Activate**, then confirm with **Activate v1** in the page that opens.
4. In the menu, under **Server**, press **Tokens**, then **New token**. Type a name, tick `call` in the `examples` row, press **Create token** and copy the secret.

`hello` is public, because its `function.yaml` has `public: true`, so it responds to anyone. `text-stats` is not: it requires a token, even from this computer. Replace `lf_...` with your secret:

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
export TOKEN=lf_...
curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

## How it works

| What | Purpose |
| --- | --- |
| **Project** | Holds functions, chains and variables. Two projects can have functions with the same name |
| **Function** | Responds to an HTTP call or starts on a schedule. It has a draft, which you edit and run, and numbered versions that never change |
| **Chain** | Runs several functions in sequence. It has no versions |
| **Variables** | Passwords and settings, outside the code. A group combines several sets of them |
| **Deployment** | A list of exact versions. It responds at `/<deployment>/<function or chain>` and starts the scheduled functions; the name is unique across all projects |
| **Token** | The key for a person using the console, or for a program: it defines what they can do, where and until when |

Publishing a function, or editing a chain, does not change what callers get. To change that, create a new version of the deployment, which starts as a copy of the active one: test it while the previous version is still online, then activate it. Deployment versions never change either: to roll back, just activate an earlier one.

A deployment stores the version numbers of the functions and a copy of the chains' text, not the code: this is why a function in use cannot be deleted. For variables it stores only the name, so you can still edit them: a new value takes effect on the next call, even for existing versions. Before saving, the console warns you and tells you which deployments are affected.

Every response has an `x-call-id` header with the call ID. Callers whose token has the `call` permission also get `x-version` and `x-deployment`, for example `demo/2`.

## Before you rely on it

- Isolation separates the files and the secrets of each project, but it is not enough to run untrusted code.
- LiteFunc does not check that there is HTTPS in front of it: without it, tokens are sent unencrypted. By default, the ports are only open on this computer. To open them to others, see [From another computer](docs/proxy.md).

For the rest, see [Known limits](docs/limits.md).

## Documentation

With LiteFunc running, the **Guide** icon (?), at the bottom left of the console, explains everything step by step. The repository also has these pages:

- [Tokens and public functions](docs/tokens.md): who can do what, and where
- [From another computer](docs/proxy.md): HTTPS with a proxy, and a name for each function
- [With Nomad](docs/nomad.md), instead of Docker Compose
- [Console](docs/console.md): what each page and each button does
- [Functions](docs/functions.md): code, settings, schedules, libraries, chains and zip files
- [Known limits](docs/limits.md)
- [Development](docs/development.md): tests, languages and new versions

## Updates

Read [`CHANGELOG.md`](CHANGELOG.md) to see what has changed and what you need to do by hand. Make a backup, as described in the guide under [Make a backup](http://localhost:8081/console/guide/en.html#backup). Then, in the LiteFunc folder:

```bash
git pull &&
  docker compose pull &&
  docker compose up -d --wait
```

`git pull` also updates `compose.yaml`, which sometimes changes together with the image. If something cannot be downloaded, the other commands do not run and the previous version keeps running. If you changed the code or the `Dockerfile`, use `docker compose build --pull` instead of `docker compose pull`. If you use Nomad, see [With Nomad](docs/nomad.md).

To pin a version, replace `latest` with its number in `compose.yaml`. The list is on the [image page](https://github.com/giangi74/litefunc/pkgs/container/litefunc).

## License

LiteFunc is released under the [MIT](LICENSE) license, except for `docker/seccomp.json`, which comes from [moby/profiles](https://github.com/moby/profiles) and is under the [Apache 2.0](docker/LICENSE.seccomp) license.

## How this project was made

LiteFunc is 100% designed by me (a human 🙂) and 100% implemented by AI. The ideas, the requirements and every decision are mine. The code, the automated tests and the documentation were written by an AI, [Claude Code](https://claude.com/claude-code), under my direction. I did much of the hands-on testing myself and reviewed some key parts of the code.

Keep this in mind, and read [Before you rely on it](#before-you-rely-on-it).
