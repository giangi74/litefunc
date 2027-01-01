[LiteFunc](../README.md) · [Italiano](development.it.md)

# Development

```bash
uv run pytest                                                                                # on your computer
docker build --target test -t litefunc-test .
docker run --rm --init --cap-drop ALL --security-opt no-new-privileges:true --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined litefunc-test    # as in production
```

The options are the same as in `compose.yaml`: without them the isolation tests fail. On your computer those tests are skipped instead, because outside the container functions are not isolated.

To use the console without Docker you need the Monaco editor, which the Docker image downloads for you:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve      # the engine, port 8080
uv run litefunc console    # the console, port 8081, in another terminal
```

With the editor and Google Chrome installed, `uv run pytest` also tests the console in a real browser; otherwise it skips those tests.

## Languages

The console texts and the error messages are in `src/litefunc/static/locales/`, one file per language. To add a language, copy `en.json` to a file named after its code, in lowercase (for example `fr.json` or `pt-br.json`), translate the values, leaving placeholders such as `{name}` unchanged, and run `uv run pytest tests/test_i18n.py`, which reports missing or wrong texts. The guide stays in English until you also translate `static/guide/en.html` and `module-en.html` into two new files (for example `fr.html` and `module-fr.html`) and set the first one in `guide.file`. With Docker, then rebuild the image: `docker compose up -d --build --wait`.

Direct calls to functions get errors in the language requested with `Accept-Language`. Without it, they get the one chosen in **Settings and maintenance**, which is English at first. The terminal follows `LANG`, or else uses English: with Docker, `docker compose exec -e LANG=it console litefunc publish <project>/<function>`. Messages written inside a function are not translated.

## Docker's list

`docker/seccomp.json` is the list of what Docker allows a container to ask of Linux. LiteFunc applies it itself, so from time to time it has to be brought in line with Docker's:

1. Replace it with the latest `seccomp/default.json` of [github.com/moby/profiles](https://github.com/moby/profiles), unchanged.
2. Write the hash of the commit it comes from at the beginning of `docker/filters.py`.
3. Compare the two versions of the file. The image build stops if it finds an action, a comparison, a processor or a call that it does not know, but not if it finds a new kind of condition.
4. Rebuild the image with `docker build --progress=plain --target test -t litefunc-test .`: the output shows how many instructions each filter has, which you do not see without `--progress=plain`. Then run the tests in the container.

## Version

The version, shown at the bottom of the console menu, is set only in `pyproject.toml`. Before 1.0:

- the second number increases (0.3 → 0.4) when something is added or existing behavior changes: `uv version --bump minor`;
- the third one increases (0.3.0 → 0.3.1) for fixes only: `uv version --bump patch`.

Put the same number in `litefunc.nomad.hcl`, and in `CHANGELOG.md` replace “To be released” with the number and the date. After the commit, a tag with the same number publishes the image:

```bash
git tag -a v0.10.0 -m "LiteFunc 0.10.0"
git push origin main v0.10.0
```

GitHub runs the tests in the container, on Intel/AMD and on ARM, and pushes the image to `ghcr.io/giangi74/litefunc` only if they all pass, tagged with the number and as `latest`. The browser tests still have to be run on your computer. For a dry run without publishing, choose **Image** on the **Actions** page of GitHub and press **Run workflow**. The job is described in `.github/workflows/image.yml`.

Version 1.0 will come when `event`, `context`, `function.yaml` and the zip format are stable: from then on, the first number increases whenever an existing function could stop working. This number has nothing to do with the versions of published functions.
