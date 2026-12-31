<div align="center">

<img src="src/litefunc/static/logo.svg" width="120" alt="">

# LiteFunc

**Light functions. Your server.**

[Italiano](README.it.md)

</div>

Lightweight Python functions on your own server, or on your own computer. Each function is a folder with Python code; the engine runs it in a separate process for every HTTP call, or at the times you choose. A web console lets you write, try and publish functions, gathered in projects. A deployment decides which versions answer, and you can go back at any time. A function answers whoever has a token, or anyone if you declare it public. The console and the error messages are in Italian and English.

<img src="docs/images/console.png" alt="The console: the code of a function, and the result of a trial">

| ![The page that activates a version of a deployment](docs/images/activation.png) | ![A chain of two functions, and the result of a trial](docs/images/chain.png) |
| --- | --- |
| Before a version answers, a page says what changes | A chain runs several functions in a row |
| ![The dashboard of a project, with the calls of the last 24 hours](docs/images/dashboard.png) | ![The list of the tokens, with their permissions](docs/images/tokens.png) |
| Calls, errors and durations of a project | Each token says what it can do, and where |

## Getting started

You need Docker and Git. Download the project:

```bash
git clone https://github.com/giangi74/litefunc.git
cd litefunc
```

On Linux also look at the number of your user, with `id -u`:

- **1000**: there is nothing else to do.
- **0**, that is root: as root LiteFunc cannot isolate the functions. Let it run as user 1000, without writing `.env`, and give that user the data folder: `sudo chown -R 1000:1000 data`.
- **Another number**: write the numbers of your user in the file `.env`, next to `compose.yaml`. Every `docker compose up` needs them, also those you will run later:

  ```bash
  printf 'LITEFUNC_UID=%s\nLITEFUNC_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
  ```

Then start it:

```bash
docker compose up -d --wait
```

Two programs start. The **engine**, on port 8080, answers the calls and starts the schedules. The **console**, on 8081, is the page you work from. The engine does not depend on the console: if that stops, or is busy, the functions answer all the same.

The first time, Docker downloads the ready-made image, for Intel, AMD and ARM processors. If you changed the code, add `--build`: the image is built from this folder.

Create your key to get in, a management token:

```bash
docker compose exec console litefunc token create laptop
```

It can do everything and lasts 90 days. The secret, which starts with `lf_`, is shown only now: copy it, open <http://localhost:8081/console> and paste it there. You can run the command again whenever you like, for example if the token is lost or has expired.

Run it exactly like this: `docker compose exec` uses the user of the service, and in the container of the engine the data can only be read. If another user creates it, for example root, the service cannot read the file of the tokens, and whoever sends a token gets 500 until `data/tokens.json` and `data/tokens.lock` belong to the right user again.

Then open **Monitor**: under **Function isolation** it must say **Active**. It means that each function sees only its own files, and not the secrets of the other projects. On Ubuntu, from version 23.10, a setting of the server is needed first. Which one, and what to do in the other cases, is in the guide, under **Function isolation**.

## The first call

The project `examples` contains two commented functions to start from. To make them answer:

1. In the console, with the project `examples` open, open `hello` and press **Publish**: this creates version 0001. Do the same with `text-stats`.
2. Next to **Deployments** press **+**, type the name `demo`, choose version 0001 of both and press **Create version**.
3. In the row of the version press **Activate**, then confirm with **Activate 0001** in the page that opens.
4. In the menu, under **Server**, press **Tokens**, then **New token**. Type a name, tick `call` in the row of `examples`, press **Create token** and copy the secret.

`hello` is public, because its `function.yaml` has `public: true`, and answers anyone. `text-stats` is not: it wants the token, even from this same computer. In place of `lf_...` put the secret:

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
export TOKEN=lf_...
curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

## How it works

| What | What it is for |
| --- | --- |
| **Project** | Holds functions, chains and variables. Two projects can have functions with the same name |
| **Function** | Answers an HTTP call or starts on a schedule. It has a draft, which you edit and run, and numbered versions that never change |
| **Chain** | Runs several functions in a row. It has no versions |
| **Variables** | Passwords and settings, outside the code. A group puts several of them together |
| **Deployment** | A list of exact versions. It answers at `/<deployment>/<function or chain>` and starts the scheduled functions; the name is unique among all the projects |
| **Token** | The key of whoever opens the console, or of a program: it says what it can do, where and until when |

Publishing a function, or editing a chain, does not change what callers get. For that you create a new version of the deployment, which starts with the choices of the active one: you try it while the earlier one still answers, then you activate it. The versions of a deployment never change either, and to go back you just activate an earlier one.

A deployment keeps the version numbers of the functions and a copy of the text of the chains, not of the code: this is why a function in use cannot be deleted. Of the variables it keeps only the name, and they can still be edited: a new value applies from the next call, for the versions already created too. Before saving, the console warns you and says which deployments change.

Every response has the header `x-call-id`, the number of the call. Whoever sends a token with `call` also gets `x-version` and `x-deployment`, for example `demo/0002`.

## Before you rely on it

- The isolation separates the files and the secrets of the projects, but it is not enough to run code written by strangers.
- LiteFunc does not check that there is HTTPS in front of it: without it, the tokens travel in clear. At first the ports are open only on this computer. To open them to others, follow [From another computer](docs/proxy.md).

The others are in [Known limits](docs/limits.md).

## Documentation

With LiteFunc running, the **Guide** icon (?), at the bottom left of the console, explains everything step by step. These pages are here instead:

- [Tokens and public functions](docs/tokens.md): who can do what, and where
- [From another computer](docs/proxy.md): HTTPS with a proxy, and a name for each function
- [With Nomad](docs/nomad.md), in place of Docker Compose
- [Console](docs/console.md): what each page and each button does
- [Functions](docs/functions.md): code, settings, schedules, libraries, chains and zip files
- [Known limits](docs/limits.md)
- [Development](docs/development.md): tests, languages and new versions

## Updates

Read in [`CHANGELOG.md`](CHANGELOG.md) what changes and what must be done by hand. Make a backup, as the guide says under [Make a backup](http://localhost:8081/console/guide/en.html#backup). Then, in the folder of LiteFunc:

```bash
git pull &&
  docker compose pull &&
  docker compose up -d --wait
```

`git pull` also updates `compose.yaml`, which sometimes changes together with the image. If something cannot be downloaded, the other commands do not run and the earlier version stays on. If you changed the code or the `Dockerfile`, use `docker compose build --pull` in place of `docker compose pull`. With Nomad see [With Nomad](docs/nomad.md).

To stay on an exact version, write its number in place of `latest` in `compose.yaml`. The list is in the [page of the images](https://github.com/giangi74/litefunc/pkgs/container/litefunc).

## License

LiteFunc is under the [MIT](LICENSE) license. The exception is `docker/seccomp.json`, which comes from [moby/profiles](https://github.com/moby/profiles) and is under the [Apache 2.0](docker/LICENSE.seccomp) license.
