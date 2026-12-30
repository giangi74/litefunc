[LiteFunc](../README.md) · [Italiano](development.it.md)

# Development

```bash
uv run pytest                                                                                # on your computer
docker build --target test -t litefunc-test .
docker run --rm --init --cap-drop ALL --security-opt no-new-privileges:true --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined litefunc-test    # as in production
```

The options are those of `compose.yaml`: without them the tests of the isolation fail. On your computer they are skipped instead, because outside the container the functions are not isolated.

To use the console without Docker you need the Monaco editor, which the Docker image downloads by itself:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve      # the engine, port 8080
uv run litefunc console    # the console, port 8081, in another terminal
```

With the editor and Google Chrome installed, `uv run pytest` also tests the console in a real browser; otherwise it skips those tests.

## Languages

The texts of the console and the error messages are in `src/litefunc/static/locales/`, one file per language. To add one, copy `en.json` to the code of the new language in lowercase (for example `fr.json` or `pt-br.json`), translate the values leaving placeholders such as `{name}` unchanged, and run `uv run pytest tests/test_i18n.py`, which reports missing or wrong texts. The guide stays in English until you also translate `static/guide/en.html` and `module-en.html` into two new files (for example `fr.html` and `module-fr.html`) and name the first in `guide.file`. With Docker, then rebuild the image: `docker compose up -d --build --wait`.

Direct calls to the functions get errors in the language given by `Accept-Language`; without it, in Italian. The terminal follows `LANG`: with Docker, `docker compose exec -e LANG=en console litefunc publish <project>/<function>`. Messages written inside a function stay as they are.

## Docker's list

`docker/seccomp.json` is the list of what Docker lets a container ask of Linux. LiteFunc applies it by itself, and now and then it has to be brought in line with Docker's:

1. Replace it with the latest `seccomp/default.json` of [github.com/moby/profiles](https://github.com/moby/profiles), unchanged.
2. Write the number of the commit it comes from at the beginning of `docker/filters.py`.
3. Compare the two versions of the file. Building the image stops if it finds an action, a comparison, a processor or a call that it does not know, but not at a new kind of condition.
4. Build the image again with `docker build --progress=plain --target test -t litefunc-test .`: among the messages there is how many instructions each filter is made of, which you do not see without `--progress=plain`. Then run the tests in the container.

## Version

The version, at the bottom of the console menu, is only in `pyproject.toml`. Before 1.0:

- the second number grows (0.3 → 0.4) when there is something new or something existing changes: `uv version --bump minor`;
- the third one grows (0.3.0 → 0.3.1) for fixes only: `uv version --bump patch`.

The same number goes in `litefunc.nomad.hcl`, and in `CHANGELOG.md` in place of “To be released”, with the date. After the commit, a tag with the same number publishes the image:

```bash
git tag -a v0.10.0 -m "LiteFunc 0.10.0"
git push origin main v0.10.0
```

GitHub runs the tests in the container, on Intel/AMD and on ARM, and only if they all pass it puts the image in `ghcr.io/giangi74/litefunc`, under the number and as `latest`. The browser tests are still to be run on the computer. To try without publishing, in the **Actions** page of GitHub choose **Image** and press **Run workflow**. The job is described in `.github/workflows/image.yml`.

1.0 will come when `event`, `context`, `function.yaml` and the zip format are stable: from then on, the first number grows whenever a function already written could stop working. This number has nothing to do with the versions of the published functions.
