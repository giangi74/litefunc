[LiteFunc](../README.it.md) · [English](development.md)

# Sviluppo

```bash
uv run pytest                                                                                # sul computer
docker build --target test -t litefunc-test .
docker run --rm --init --cap-drop ALL --security-opt no-new-privileges:true --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined litefunc-test    # come in produzione
```

Le opzioni sono quelle di `compose.yaml`: senza, i test dell'isolamento falliscono. Sul computer invece si saltano perché fuori dal container le funzioni non sono isolate.

Per usare la console senza Docker serve l'editor Monaco, che l'immagine Docker scarica da sola:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve      # il motore, porta 8080
uv run litefunc console    # la console, porta 8081, in un altro terminale
```

Con l'editor e Google Chrome installati, `uv run pytest` prova la console anche in un browser vero; altrimenti salta quei test.

## Lingue

I testi della console e i messaggi d'errore sono in `src/litefunc/static/locales/`, un file per lingua. Per aggiungerne una, copia `en.json` con il codice della nuova lingua in minuscolo (per esempio `fr.json` o `pt-br.json`), traduci i valori lasciando invariati i segnaposto come `{name}` e lancia `uv run pytest tests/test_i18n.py`, che segnala testi mancanti o errati. La guida resta in inglese finché non traduci anche `static/guide/en.html` e `module-en.html` in due nuovi file (per esempio `fr.html` e `module-fr.html`) e indichi il primo in `guide.file`. Con Docker, ricostruisci poi l'immagine: `docker compose up -d --build --wait`.

Le chiamate dirette alle funzioni ricevono gli errori nella lingua indicata da `Accept-Language`. Senza, in quella scelta in **Impostazioni e manutenzione**: all'inizio è l'inglese. Il terminale segue `LANG`, altrimenti risponde in inglese. Con Docker: `docker compose exec -e LANG=it console litefunc publish <progetto>/<funzione>`. I messaggi scritti dentro una funzione restano come sono.

## L'elenco di Docker

`docker/seccomp.json` è l'elenco di ciò che Docker permette a un container di chiedere a Linux. LiteFunc lo applica da sé. Ogni tanto va riallineato a quello di Docker:

1. Sostituiscilo con l'ultimo `seccomp/default.json` di [github.com/moby/profiles](https://github.com/moby/profiles), senza modifiche.
2. Scrivi il numero del commit da cui viene all'inizio di `docker/filters.py`.
3. Confronta le due versioni del file. La costruzione dell'immagine si ferma se trova un'azione, un confronto, un processore o una chiamata che non conosce. Non si ferma davanti a un nuovo tipo di condizione.
4. Ricostruisci l'immagine con `docker build --progress=plain --target test -t litefunc-test .`: tra i messaggi c'è di quante istruzioni è fatto ogni filtro, che senza `--progress=plain` non si vede. Poi lancia i test nel container.

## Versione

La versione, in fondo al menu della console, sta solo in `pyproject.toml`. Prima della 1.0:

- cresce il secondo numero (0.3 → 0.4) quando arriva una novità o cambia qualcosa di esistente: `uv version --bump minor`;
- cresce il terzo (0.3.0 → 0.3.1) per sole correzioni: `uv version --bump patch`.

Lo stesso numero va in `litefunc.nomad.hcl` e in `CHANGELOG.md` al posto di «Da pubblicare», con la data. Dopo il commit, un tag con lo stesso numero pubblica l'immagine:

```bash
git tag -a v0.10.0 -m "LiteFunc 0.10.0"
git push origin main v0.10.0
```

GitHub lancia i test nel container, su Intel/AMD e su ARM. Solo se passano tutti mette l'immagine in `ghcr.io/giangi74/litefunc`, con il numero e come `latest`. I test nel browser restano da fare sul computer. Per provare senza pubblicare, nella pagina **Actions** di GitHub scegli **Image** e premi **Run workflow**. Il lavoro è descritto in `.github/workflows/image.yml`.

La 1.0 arriverà quando `event`, `context`, `function.yaml` e il formato degli zip saranno stabili: da lì, cresce il primo numero ogni volta che una funzione già scritta potrebbe smettere di andare. Questo numero non c'entra con le versioni delle funzioni pubblicate.
