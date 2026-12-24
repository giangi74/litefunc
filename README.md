# OpenLambda

[Italiano](#italiano) · [English](#english)

## Italiano

Una piattaforma in stile AWS Lambda che gira sul proprio computer. Ogni funzione è una cartella con del codice Python; il motore la esegue in un processo separato a ogni chiamata HTTP. Una console web permette di scrivere, provare e pubblicare le funzioni.

### Avvio

Serve Docker.

```bash
docker compose up -d --build --wait
```

Apri <http://localhost:8080/console> e scegli la password. Per cambiarla, cancella `data/console.json` e ricarica la pagina.

Su Linux, se il proprio utente non ha numero 1000, avviare con `OPENLAMBDA_UID=$(id -u) OPENLAMBDA_GID=$(id -g)`.

### Console

L'icona **Guida** (?), in basso a sinistra, spiega le basi passo per passo, comprese le altre icone. Il menu a sinistra si può ridurre a una colonna di icone; passando il mouse su un'icona se ne legge il nome.

- **Prova** salva ed esegue la bozza: la versione in uso non cambia.
- **Pubblica** crea una versione numerata di codice, file e impostazioni, attiva dalla chiamata successiva.
- **Ripristina**, nella scheda Versioni, riattiva una versione precedente senza cancellare le altre.
- **Porta in bozza**, nella stessa scheda, copia una versione nella bozza senza pubblicare nulla. La bozza di prima finisce **Da parte**, da dove si può riprendere; si può metterne da parte una copia anche a mano.
- **Duplica** copia una funzione (bozza, test e variabili, senza versioni) o una catena con un altro nome.
- **Elimina** cancella per sempre la funzione o la catena aperta. Una funzione usata da una catena non si può eliminare. Le chiamate già registrate restano fino a 30 giorni, anche se crei un'altra funzione con lo stesso nome.
- I **tag**, facoltativi, si scrivono nella scheda Impostazioni e filtrano la lista delle funzioni. Valgono appena salvati, senza pubblicare.
- **Dashboard** mostra chiamate, errori e durate delle ultime 24 ore o degli ultimi 7 o 30 giorni, per ogni funzione e catena che esiste ancora. Non contiene le chiamate rifiutate prima di partire, per esempio per un metodo non ammesso.
- **Monitor** mostra CPU e memoria usate dal container nell'ultima ora, funzioni comprese, e lo spazio su disco. I grafici ripartono a ogni riavvio; senza Docker c'è solo lo spazio su disco.
- La scheda **Log** mostra per ogni chiamata durata, tempo di CPU e picco di memoria. Il picco è quello del processo più grande, non la somma; per una catena è quello del passo più pesante, mentre la CPU è la somma dei passi. Un trattino indica un valore sconosciuto: chiamate precedenti a questa novità, o processi terminati di colpo.
- Le bozze sono file normali: si possono modificare anche con un altro editor. Se un file cambia mentre è aperto nella console con modifiche non salvate, un avviso chiede quale copia tenere.
- `Ctrl`/`Cmd`+`S` salva, `Ctrl`/`Cmd`+`Invio` prova.
- La lingua è quella del browser, se è italiano o inglese; si cambia dal menu in basso a sinistra.

Dal terminale si pubblica con `docker compose exec openlambda openlambda publish <nome>`.

### Funzioni

```
data/functions/<nome>/
  draft/
    handler.py         codice (obbligatorio)
    function.yaml      impostazioni
    requirements.txt   librerie
  tests/               richieste di esempio salvate dalla console
  versions/            copie pubblicate
  stash/               bozze messe da parte
  variables.env        variabili e segreti, una riga NOME=valore ciascuno
```

Il nome usa lettere minuscole, cifre e trattini. `api`, `chains`, `console` e `health` sono riservati.

```python
from openlambda import InvalidData, Response

def handler(event, context):
    if "name" not in event.params:
        raise InvalidData("manca il parametro name")   # 422
    context.log.info("saluto in corso")
    return Response("<h1>Ciao</h1>", "text/html", 200, {"X-Test": "1"})
```

| `event` | Contenuto |
| --- | --- |
| `method`, `path` | `GET`, `/a/b` (la parte dopo il nome, vuota se manca) |
| `params` | Parametri dell'indirizzo e del modulo; se ripetuti, una lista |
| `headers` | Nomi in minuscolo |
| `body`, `text`, `json()` | Byte, testo, JSON; se illeggibile, 422 |
| `files["campo"]` | `.path` su disco, `.name` originale, `.type` |

`context` contiene `folder`, `env` e `log`. Una funzione può restituire testo, byte, `None` (204), qualsiasi valore convertibile in JSON oppure una `Response`. La descrizione completa, con esempi, è nella console: **Guida**, poi **Il modulo openlambda**.

Impostazioni di `function.yaml`, con i valori iniziali:

```yaml
language: python
timeout: 30          # secondi
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # etichette per filtrare la lista nella console
```

I file temporanei (`tempfile`) vengono cancellati a fine chiamata. Thread e processi ancora attivi quando `handler` restituisce il risultato vengono chiusi: se il loro lavoro serve, va atteso prima.

### Funzioni incluse

Vanno pubblicate una volta, dalla console o dal terminale.

| Funzione | Esempio |
| --- | --- |
| `sum` | `curl -d '{"a": 2, "b": 3}' localhost:8080/sum` |
| `resize` | `curl -F file=@foto.jpg -F width=800 localhost:8080/resize -o piccola.jpg` |
| `page-title` | `curl "localhost:8080/page-title?url=https://example.com"` |

### Catene

Una catena esegue più funzioni in fila con una sola chiamata: ciò che restituisce una diventa la richiesta della successiva, qualunque sia il contenuto. È un file `data/chains/<nome>.yaml`, che si crea e si prova anche dalla console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST localhost:8080/chains/<nome>
```

- Ogni funzione deve essere pubblicata; `methods` non conta, perché riguarda solo le chiamate dirette. La catena invece non ha bozza: ciò che salvi vale subito.
- La prima funzione riceve la richiesta completa, allegati compresi; le altre solo il risultato precedente, con il suo tipo, e i propri `params`, che arrivano come testo.
- Se una funzione fallisce, o risponde con un codice diverso da 200-299, la catena si ferma. L'errore indica il passo: `{"error": {"code": 422, "message": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Tempo massimo, memoria e dimensione della richiesta valgono per ogni passo, secondo le impostazioni della sua funzione.

### Zip

Per spostare una funzione su un'altra istanza, aprila e premi **Scarica zip**; nell'altra console premi **Carica zip**. Lo zip contiene la bozza salvata, i test e la versione pubblicata, che dopo il caricamento risponde subito. Le librerie non sono nello zip: si installano alla prima chiamata, e lì serve Internet. Allo scarico si può scegliere di aggiungere:

- i valori delle variabili d'ambiente: senza, lo zip contiene solo i nomi, da completare; con, chi lo apre può leggere le password;
- i log di esecuzione, in `logs/calls.csv`, e lo storico delle versioni: servono per l'analisi e non vengono mai ricaricati.

Per preparare uno zip a mano, parti da **Scarica il modello** nella finestra di caricamento: serve una cartella per funzione, disposta come in `data/functions/`. Prima di caricare, la console mostra che cosa succederà. Una funzione che esiste già non viene toccata. Limiti: 50 MB lo zip; 200 MB e 5000 file una volta estratto, esclusi log e versioni precedenti.

Uno zip contiene codice che verrà eseguito: carica solo quelli di cui ti fidi.

### Limiti da conoscere

- Le funzioni non sono protette l'una dall'altra: eseguire solo codice proprio.
- Il servizio risponde solo da questo computer e rifiuta le richieste che partono da altre pagine web, comprese quelle su altre porte di `localhost`.
- Le pagine HTML prodotte dalle funzioni sono isolate con `Content-Security-Policy: sandbox`, perché condividono l'indirizzo con la console: i loro script non possono chiamare il servizio. Una funzione che serve un'applicazione web completa può indicare la propria `Content-Security-Policy`, ma allora i suoi script possono usare la console a nome di chi è entrato.
- Il limite di memoria vale per ogni processo, non per la somma dei processi figli, e solo su Linux (quindi sempre nel container).
- Il registro (`data/calls.db`) conserva 30 giorni di esiti, consumi e log. Non contiene richieste e risposte, salvo ciò che la funzione stessa scrive nel log o in un messaggio d'errore. Le richieste di esempio salvate dalla console restano invece in `tests/`, file compresi.

### Lingue

I testi della console e i messaggi d'errore sono in `src/openlambda/static/locales/`, un file per lingua. Per aggiungerne una, copia `en.json` con il codice della nuova lingua in minuscolo (per esempio `fr.json` o `pt-br.json`), traduci i valori lasciando invariati i segnaposto come `{name}` e lancia `uv run pytest tests/test_i18n.py`, che segnala testi mancanti o errati. La guida resta in inglese finché non traduci anche `static/guide/en.html` e `module-en.html` in due nuovi file (per esempio `fr.html` e `module-fr.html`) e indichi il primo in `guide.file`. Con Docker, ricostruisci poi l'immagine con il comando di avvio.

Le chiamate dirette alle funzioni ricevono gli errori nella lingua indicata da `Accept-Language`; senza, in italiano. Il terminale segue `LANG`. I messaggi scritti dentro una funzione restano come sono.

### Sviluppo

```bash
uv run pytest                                                                                # sul computer
docker build --target test -t openlambda-test . && docker run --rm --init openlambda-test    # come in produzione
```

Per usare la console senza Docker serve l'editor Monaco, che l'immagine Docker scarica da sola:

```bash
mkdir -p src/openlambda/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/openlambda/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run openlambda serve
```

Con l'editor e Google Chrome installati, `uv run pytest` prova la console anche in un browser vero; altrimenti salta quei test.

#### Versione

La versione, in fondo al menu della console, sta solo in `pyproject.toml`. Prima della 1.0:

- cresce il secondo numero (0.3 → 0.4) quando arriva una novità o cambia qualcosa di esistente: `uv version --bump minor`;
- cresce il terzo (0.3.0 → 0.3.1) per sole correzioni: `uv version --bump patch`.

La 1.0 arriverà quando `event`, `context`, `function.yaml` e il formato degli zip saranno stabili: da lì, cresce il primo numero ogni volta che una funzione già scritta potrebbe smettere di andare. Questo numero non c'entra con le versioni delle funzioni pubblicate.

## English

An AWS Lambda-style platform that runs on your own computer. Each function is a folder with Python code; the engine runs it in a separate process for every HTTP call. A web console lets you write, try and publish functions. The console and the error messages are in Italian and English.

### Getting started

You need Docker.

```bash
docker compose up -d --build --wait
```

Open <http://localhost:8080/console> and choose the password. To change it, delete `data/console.json` and reload the page.

On Linux, if your user is not number 1000, start it with `OPENLAMBDA_UID=$(id -u) OPENLAMBDA_GID=$(id -g)`.

### Console

The **Guide** icon (?), at the bottom left, explains the basics step by step, the other icons included. The menu on the left can be reduced to a column of icons; move the mouse over an icon to read its name.

- **Run** saves and runs the draft: the version in use does not change.
- **Publish** creates a numbered version of code, files and settings, active from the next call.
- **Restore**, in the Versions tab, reactivates an earlier version without deleting the others.
- **Bring into draft**, in the same tab, copies a version into the draft without publishing anything. The earlier draft goes to **Set aside**, where you can take it back; you can also set a copy aside yourself.
- **Duplicate** copies a function (draft, tests and variables, without versions) or a chain under another name.
- **Delete** removes the open function or chain for good. A function used by a chain cannot be deleted. Calls already logged stay for up to 30 days, even if you create another function with the same name.
- **Tags**, optional, are written in the Settings tab and filter the list of functions. They apply as soon as you save, without publishing.
- **Dashboard** shows calls, errors and durations of the last 24 hours, 7 or 30 days, for each function and chain that still exists. It does not include calls rejected before starting, for example because of a method that is not allowed.
- **Monitor** shows the CPU and memory used by the container in the last hour, functions included, and the disk space. The charts start again at every restart; without Docker there is only the disk space.
- The **Log** tab shows duration, CPU time and memory peak of each call. The peak is that of the largest process, not the sum; for a chain it is that of the heaviest step, while the CPU is the sum of the steps. A dash means that the value is unknown: calls made before this feature, or processes that ended abruptly.
- Drafts are ordinary files: you can edit them with another editor too. If a file changes while it is open in the console with unsaved edits, a dialog asks which copy to keep.
- `Ctrl`/`Cmd`+`S` saves, `Ctrl`/`Cmd`+`Enter` runs.
- The language is the one of the browser, if it is Italian or English; change it from the menu at the bottom left.

From the terminal, publish with `docker compose exec openlambda openlambda publish <name>`.

### Functions

```
data/functions/<name>/
  draft/
    handler.py         code (required)
    function.yaml      settings
    requirements.txt   libraries
  tests/               sample requests saved by the console
  versions/            published copies
  stash/               drafts set aside
  variables.env        variables and secrets, one NAME=value per line
```

Names use lowercase letters, digits and hyphens. `api`, `chains`, `console` and `health` are reserved.

```python
from openlambda import InvalidData, Response

def handler(event, context):
    if "name" not in event.params:
        raise InvalidData("the name parameter is missing")   # 422
    context.log.info("greeting")
    return Response("<h1>Hello</h1>", "text/html", 200, {"X-Test": "1"})
```

| `event` | Content |
| --- | --- |
| `method`, `path` | `GET`, `/a/b` (the part after the name, empty if missing) |
| `params` | Query and form parameters; a list when repeated |
| `headers` | Lowercase names |
| `body`, `text`, `json()` | Bytes, text, JSON; 422 if unreadable |
| `files["field"]` | `.path` on disk, original `.name`, `.type` |

`context` holds `folder`, `env` and `log`. A function can return text, bytes, `None` (204), any value that converts to JSON, or a `Response`. The full description, with examples, is in the console: **Guide**, then **The openlambda module**.

Settings in `function.yaml`, with their defaults:

```yaml
language: python
timeout: 30          # seconds
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # labels to filter the list in the console
```

Temporary files (`tempfile`) are deleted when the call ends. Threads and processes still running when `handler` returns are stopped: if you need their work, wait for it first.

### Included functions

Publish them once, from the console or the terminal.

| Function | Example |
| --- | --- |
| `sum` | `curl -d '{"a": 2, "b": 3}' localhost:8080/sum` |
| `resize` | `curl -F file=@photo.jpg -F width=800 localhost:8080/resize -o small.jpg` |
| `page-title` | `curl "localhost:8080/page-title?url=https://example.com"` |

### Chains

A chain runs several functions in a row with a single call: what one returns becomes the request of the next, whatever the content. It is a `data/chains/<name>.yaml` file, which you can also create and try from the console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST localhost:8080/chains/<name>
```

- Every function must be published; `methods` does not matter, because it concerns direct calls only. The chain itself has no draft: what you save applies at once.
- The first function receives the whole request, attachments included; the others only the previous result, with its type, and their own `params`, which arrive as text.
- If a function fails, or answers with a code outside 200-299, the chain stops. The error names the step: `{"error": {"code": 422, "message": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Timeout, memory and request size apply to each step, with the settings of its function.

### Zip files

To move a function to another instance, open it and press **Download zip**; in the other console press **Upload zip**. The zip contains the saved draft, the tests and the published version, which answers right after the upload. Libraries are not in the zip: they are installed at the first call, which needs the Internet. When downloading you can choose to add:

- the values of the environment variables: without them the zip contains only the names, to fill in; with them, whoever opens it can read the passwords;
- the execution logs, in `logs/calls.csv`, and the version history: they are there for analysis and are never uploaded back.

To prepare a zip by hand, start from **Download the template** in the upload dialog: it needs one folder per function, laid out as in `data/functions/`. Before uploading, the console shows what will happen. A function that already exists is not touched. Limits: 50 MB for the zip; 200 MB and 5000 files once extracted, not counting logs and earlier versions.

A zip contains code that will run: upload only those you trust.

### Known limits

- Functions are not protected from each other: run only your own code.
- The service answers only from this computer and rejects requests coming from other web pages, including those on other `localhost` ports.
- HTML pages produced by functions are isolated with `Content-Security-Policy: sandbox`, because they share their address with the console: their scripts cannot call the service. A function that serves a complete web app can set its own `Content-Security-Policy`, but then its scripts can use the console on behalf of whoever is logged in.
- The memory limit applies to each process, not to the sum of its children, and only on Linux (so always in the container).
- The call log (`data/calls.db`) keeps 30 days of outcomes, usage and messages. It does not contain requests and responses, except what the function itself writes to the log or to an error message. Sample requests saved by the console do stay in `tests/`, files included.

### Languages

The texts of the console and the error messages are in `src/openlambda/static/locales/`, one file per language. To add one, copy `en.json` to the code of the new language in lowercase (for example `fr.json` or `pt-br.json`), translate the values leaving placeholders such as `{name}` unchanged, and run `uv run pytest tests/test_i18n.py`, which reports missing or wrong texts. The guide stays in English until you also translate `static/guide/en.html` and `module-en.html` into two new files (for example `fr.html` and `module-fr.html`) and name the first in `guide.file`. With Docker, then rebuild the image with the start command.

Direct calls to the functions get errors in the language given by `Accept-Language`; without it, in Italian. The terminal follows `LANG`: with Docker, `docker compose exec -e LANG=en openlambda openlambda publish <name>`. Messages written inside a function stay as they are.

### Development

```bash
uv run pytest                                                                                # on your computer
docker build --target test -t openlambda-test . && docker run --rm --init openlambda-test    # as in production
```

To use the console without Docker you need the Monaco editor, which the Docker image downloads by itself:

```bash
mkdir -p src/openlambda/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/openlambda/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run openlambda serve
```

With the editor and Google Chrome installed, `uv run pytest` also tests the console in a real browser; otherwise it skips those tests.

#### Version

The version, at the bottom of the console menu, is only in `pyproject.toml`. Before 1.0:

- the second number grows (0.3 → 0.4) when there is something new or something existing changes: `uv version --bump minor`;
- the third one grows (0.3.0 → 0.3.1) for fixes only: `uv version --bump patch`.

1.0 will come when `event`, `context`, `function.yaml` and the zip format are stable: from then on, the first number grows whenever a function already written could stop working. This number has nothing to do with the versions of the published functions.
