# LiteFunc

**Light functions. Your server.** · **Funzioni leggere. Il tuo server.**

[Italiano](#italiano) · [English](#english)

## Italiano

Funzioni Python leggere sul proprio server, o sul proprio computer. Ogni funzione è una cartella con del codice Python; il motore la esegue in un processo separato a ogni chiamata HTTP, oppure agli orari scelti. Una console web permette di scrivere, provare e pubblicare le funzioni, raccolte in progetti. Un deployment decide quali versioni rispondono, e si può tornare indietro in ogni momento.

### Avvio

Serve Docker.

```bash
docker compose up -d --build --wait
```

Apri <http://localhost:8080/console> e scegli la password. Per cambiarla, cancella `data/console.json` e ricarica la pagina.

Su Linux, se il proprio utente non ha numero 1000, avviare con `LITEFUNC_UID=$(id -u) LITEFUNC_GID=$(id -g)`.

### La prima chiamata

Il progetto `examples` contiene due funzioni commentate da cui partire. Per farle rispondere:

1. Nella console, con il progetto `examples` aperto, apri `hello` e premi **Pubblica**: nasce la versione 0001. Fai lo stesso con `text-stats`.
2. Accanto a **Deployment** premi **+**, scrivi il nome `demo`, scegli la versione 0001 di entrambe e premi **Crea versione**.
3. Nella riga della versione premi **Attiva**, poi conferma con **Attiva la 0001** nella pagina che si apre.

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
curl -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

### Come funziona

| Che cosa | A che cosa serve |
| --- | --- |
| **Progetto** | Raccoglie funzioni, catene e gruppi di variabili. Due progetti possono avere funzioni con lo stesso nome |
| **Funzione** | Risponde a una chiamata HTTP o parte a orario. Ha una bozza, che si modifica e si prova, e versioni numerate che non cambiano più |
| **Catena** | Esegue più funzioni in fila. Non ha versioni |
| **Gruppo di variabili** | Password e impostazioni, fuori dal codice |
| **Deployment** | Un elenco di versioni precise. Risponde a `/<deployment>/<funzione o catena>` e fa partire le funzioni a orario; il nome è unico fra tutti i progetti |

Pubblicare una funzione, o modificare una catena, non cambia ciò che risponde a chi chiama. Per quello si crea una nuova versione del deployment, che nasce con le scelte di quella attiva: la si prova mentre risponde ancora la precedente e poi la si attiva. Anche le versioni di un deployment non cambiano più, e per tornare indietro basta riattivarne una.

Un deployment conserva i numeri di versione delle funzioni e una copia del testo delle catene, non del codice: per questo una funzione in uso non si può eliminare. Delle variabili conserva solo il nome del gruppo, che resta modificabile: un valore nuovo vale dalla chiamata successiva, anche per le versioni già create. Prima di salvare, la console avvisa e dice quali deployment cambiano.

Le risposte hanno le intestazioni `x-call-id`, `x-version` e `x-deployment`, per esempio `demo/0002`.

### Console

L'icona **Guida** (?), in basso a sinistra, spiega le basi passo per passo, comprese le altre icone. Il menu a sinistra si può ridurre a una colonna di icone; passando il mouse su un'icona se ne legge il nome.

- **Home** è la pagina che si apre per prima: per ogni progetto mostra i deployment in servizio, il contenuto e le chiamate con gli errori delle ultime 24 ore. Senza progetti dice da dove cominciare.
- **Prova** salva ed esegue la bozza, con il gruppo di variabili scelto lì accanto, che si salva insieme al test: ciò che risponde a chi chiama non cambia.
- **Pubblica** crea una versione numerata di codice, file, impostazioni e librerie. Per usarla, va inclusa in un deployment.
- **Metti in** *nome del deployment*, nella pagina di una funzione o di una catena, compare quando lì risponde ancora la versione di prima. Prepara una versione del deployment uguale a quella attiva, ma aggiornata, e apre la pagina per attivarla: fino alla conferma, per chi chiama non cambia nulla.
- **Nuova versione**, nella pagina di un deployment, ne prepara un'altra a partire da quella attiva. **Prova** la esegue con i test salvati. **Attiva** apre una pagina che dice che cosa cambia e che cosa controllare, per esempio gli indirizzi che smetteranno di rispondere: la versione risponde solo dopo la conferma.
- **A orario**, nella scheda Impostazioni alla voce **Avvio**, fa partire una funzione da sola, a uno o più orari, ognuno con i suoi parametri. Si scelgono con una maschera semplice o con un'espressione cron.
- **Sospendi**, nella pagina di un deployment, ferma subito una funzione a orario, solo lì, finché non premi **Riprendi**. Intanto un avviso compare nella Home e nelle pagine del progetto, del deployment e della funzione.
- **Riprova**, nella scheda Impostazioni alla voce **Se fallisce**, esegue di nuovo la funzione dopo un errore: quante volte e con quali attese lo scegli tu.
- **Porta in bozza**, nella scheda Versioni di una funzione, copia una versione nella bozza senza pubblicare nulla. La bozza di prima finisce **Da parte**, da dove si può riprendere; si può metterne da parte una copia anche a mano.
- Le **variabili** di un gruppo si scrivono nella scheda **Elenco**, con nome, valore e una descrizione facoltativa; i valori restano nascosti finché non si chiede di vederli. La scheda **Testo** mostra lo stesso gruppo come file `.env`, per incollarne uno intero; la descrizione è il commento dopo il valore, `NOME=valore # descrizione`. Un valore che contiene uno spazio seguito da `#` va tra virgolette; dall'elenco le mette la console. La pagina dice quali deployment e quali test usano il gruppo.
- **Duplica** copia una funzione (bozza e test, senza versioni) o una catena con un altro nome.
- **Elimina** cancella per sempre ciò che è aperto. Ciò che è in uso non si può eliminare: una funzione usata da una catena o da un deployment, un gruppo di variabili usato da un deployment, un progetto che ha dei deployment. Le chiamate già registrate restano fino a 30 giorni, anche se crei un'altra funzione con lo stesso nome.
- I **tag**, facoltativi, si scrivono nella scheda Impostazioni e filtrano la lista delle funzioni. Valgono appena salvati, senza pubblicare.
- **Dashboard** mostra chiamate, errori e durate delle ultime 24 ore o degli ultimi 7 o 30 giorni, per le funzioni e le catene del progetto in ogni deployment. Non contiene le chiamate rifiutate prima di partire, per esempio per un metodo non ammesso. Ogni nuovo tentativo dopo un errore conta come una chiamata.
- **Monitor** mostra CPU e memoria usate dal container nell'ultima ora, funzioni comprese, e lo spazio su disco. I grafici ripartono a ogni riavvio; senza Docker c'è solo lo spazio su disco.
- La scheda **Log** mostra per ogni chiamata durata, tempo di CPU e picco di memoria. Il picco è quello del processo più grande, non la somma; per una catena è quello del passo più pesante, mentre la CPU è la somma dei passi. Un trattino indica un valore sconosciuto: chiamate precedenti a questa novità, o processi terminati di colpo.
- Le bozze sono file normali: si possono modificare anche con un altro editor. Se un file cambia mentre è aperto nella console con modifiche non salvate, un avviso chiede quale copia tenere.
- `Ctrl`/`Cmd`+`S` salva, `Ctrl`/`Cmd`+`Invio` prova.
- La lingua è quella del browser, se è italiano o inglese; si cambia dal menu in basso a sinistra.

Dal terminale si pubblica con `docker compose exec litefunc litefunc publish <progetto>/<funzione>`. I deployment si creano e si attivano solo dalla console.

### Funzioni

```
data/
  projects/<progetto>/
    functions/<nome>/
      draft/
        handler.py         codice (obbligatorio)
        function.yaml      impostazioni
        requirements.txt   librerie
      tests/               richieste di esempio salvate dalla console
      versions/            copie pubblicate, ognuna con l'elenco completo delle sue librerie
      stash/               bozze messe da parte
    chains/<nome>.yaml     catene
    variables/<gruppo>.env variabili e segreti, una riga NOME=valore ciascuno
  deployments/<nome>/
    active                 numero della versione attiva
    paused.json            funzioni a orario sospese, se ce ne sono
    versions/<numero>.yaml funzioni, catene e gruppo di variabili di ogni versione
```

I nomi usano lettere minuscole, cifre e trattini. Per i deployment `api`, `console` e `health` sono riservati. Git tiene bozze, test e catene; variabili, versioni e deployment restano solo su questo computer: per conservarli, copia la cartella `data/`.

```python
from litefunc import Response

def handler(event, context):
    name = event.param("name")   # se manca, 422
    context.log.info("saluto in corso")
    return Response(f"Ciao {name}", "text/plain", 200, {"X-Test": "1"})
```

| `event` | Contenuto |
| --- | --- |
| `method`, `path` | `GET`, `/a/b` (la parte dopo il nome, vuota se manca) |
| `params` | Parametri dell'indirizzo e del modulo; se ripetuti, una lista |
| `headers` | Nomi in minuscolo |
| `body`, `text`, `json()` | Byte, testo, JSON; se illeggibile, 422 |
| `files["campo"]` | `.path` su disco, `.name` originale, `.type` |
| `param("nome", int, 1)` | Un parametro convertito in `str`, `int`, `float`, `bool` o `date`; senza valore predefinito è obbligatorio |
| `json(nome=str)` | Il corpo, se è un oggetto con quei campi di quei tipi |
| `file("campo")` | L'unico file di quel campo |

Gli ultimi tre rispondono 422, con il motivo, se il dato manca o è sbagliato.

`context` contiene `folder`, `env`, `log` e ciò che riguarda la chiamata: `test`, `attempt`, `call`, `schedule`, `function`, `version` e `deployment`. Una funzione può restituire testo, byte, `None` (204), qualsiasi valore convertibile in JSON oppure una `Response`; `raise InvalidData("motivo")` risponde 422, `raise Failure("motivo", 502)` con il codice indicato. La descrizione completa, con esempi, è nella console: **Guida**, poi **Il modulo litefunc**.

Impostazioni di `function.yaml`, con i valori iniziali:

```yaml
language: python
timeout: 30          # secondi
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # etichette per filtrare la lista nella console
```

Due voci sono facoltative:

```yaml
schedule:                    # senza, la funzione risponde alle chiamate HTTP
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5", params: { customer: 42 } }
    - { cron: "*/15 * * * *" }
retry:                       # senza, non si riprova
  attempts: 3                # nuovi tentativi, da 1 a 10
  wait: 10                   # secondi, da 0 a 3600
  policy: doubling           # l'attesa raddoppia ogni volta, fino a un'ora; con fixed è sempre uguale
```

- Un'espressione cron ha cinque campi: minuto, ora, giorno del mese, mese, giorno della settimana (0 o 7 è domenica). Scrivila tra virgolette: senza, un asterisco iniziale ha un altro significato in YAML. Se sono indicati sia il giorno del mese sia quello della settimana, basta che ne valga uno.
- I parametri arrivano in `event.params`, sempre come testo. Fanno parte della funzione e finiscono in Git: le password vanno nel gruppo di variabili.
- Una funzione a orario risponde 404 al suo indirizzo, ma si può usare in una catena. Le catene non partono a orario.
- Si riprova dopo un'eccezione, il tempo scaduto o un processo interrotto; non dopo `InvalidData`, `Failure` con un codice da 400 a 499 o una `Response` con un codice d'errore. Ogni tentativo ricomincia da capo, con la richiesta com'era all'inizio, e ripete anche ciò che era già riuscito. Chi chiama aspetta l'esito dell'ultimo.

I file temporanei (`tempfile`) vengono cancellati a fine chiamata. Thread e processi ancora attivi quando `handler` restituisce il risultato vengono chiusi: se il loro lavoro serve, va atteso prima.

### Librerie

In `requirements.txt`, una riga per libreria. Per **Prova** va bene anche solo il nome; per pubblicare serve la versione esatta, per esempio `requests==2.32.5`. Se manca, la pubblicazione viene rifiutata e l'errore suggerisce la riga da scrivere. Non si pubblicano nemmeno `-r`, `-e`, percorsi e indirizzi.

Insieme alla versione si conserva l'elenco completo, con le librerie che quelle portano con sé: se l'ambiente viene ricreato, si reinstallano le stesse. Nello stesso deployment due funzioni possono usare versioni diverse di una libreria.

### Catene

Una catena esegue più funzioni in fila con una sola chiamata: ciò che restituisce una diventa la richiesta della successiva, qualunque sia il contenuto. È un file `data/projects/<progetto>/chains/<nome>.yaml`, che si crea e si prova anche dalla console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST localhost:8080/<deployment>/<nome>
```

- Una catena non dice quali versioni usare: usa quelle del deployment, che deve quindi includere tutte le sue funzioni. In prova usa le bozze, oppure le versioni scelte nella scheda Test. `methods` non conta, perché riguarda solo le chiamate dirette.
- Il deployment conserva una copia della catena. Per usare ciò che salvi dopo, crea una nuova versione e accanto alla catena scegli **attuale del progetto**: la scelta iniziale è la copia della versione attiva.
- La prima funzione riceve la richiesta completa, allegati compresi; le altre solo il risultato precedente, con il suo tipo, e i propri `params`, che arrivano come testo.
- Se una funzione restituisce `Stop(…)`, le successive non partono e quel risultato è la risposta della catena, senza errore.
- Se una funzione fallisce, o risponde con un codice diverso da 200-299, la catena si ferma. L'errore indica il passo: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Tempo massimo, memoria, dimensione della richiesta e nuovi tentativi valgono per ogni passo, secondo le impostazioni della sua funzione: si ripete solo il passo fallito, non quelli prima.

### Zip

Per spostare una funzione su un'altra istanza, aprila e premi **Scarica zip**; nell'altra console premi **Carica zip**. Arriva nel progetto aperto. Lo zip contiene la bozza salvata, i test e l'ultima versione pubblicata, da includere poi in un deployment. Le librerie non sono nello zip: si installano alla prima chiamata, e lì serve Internet. Le variabili non ci sono mai: appartengono al progetto. Allo scarico si può scegliere di aggiungere i log di esecuzione, in `logs/calls.csv`, e lo storico delle versioni: servono per l'analisi e non vengono mai ricaricati.

Per preparare uno zip a mano, parti da **Scarica il modello** nella finestra di caricamento: serve una cartella per funzione, disposta come in `data/projects/<progetto>/functions/`. Prima di caricare, la console mostra che cosa succederà. Ciò che esiste già non viene toccato. Limiti: 50 MB lo zip; 200 MB e 5000 file una volta estratto, esclusi log e versioni precedenti.

Uno zip contiene codice che verrà eseguito: carica solo quelli di cui ti fidi.

### Se hai dati di una versione senza progetti

`data/functions` e `data/chains` non vengono più letti: all'avvio il terminale lo ricorda. Nulla viene cancellato né spostato da solo. A servizio fermo, dopo aver copiato `data/` altrove:

1. crea `data/projects/<progetto>/` e spostaci dentro le cartelle `functions` e `chains`;
2. copia il contenuto di ogni `variables.env` in un gruppo, cioè in `data/projects/<progetto>/variables/<gruppo>.env`, poi cancella i `variables.env` e i file `active` rimasti nelle funzioni;
3. riavvia, crea un deployment con le versioni che vuoi e attivalo;
4. aggiorna chi chiama: gli indirizzi `/<funzione>` e `/chains/<nome>` ora rispondono 404.

Le versioni pubblicate allora non hanno l'elenco completo delle librerie: se `requirements.txt` non dice la versione esatta, quando l'ambiente viene ricreato può arrivarne una più recente. Per fissarle, pubblica di nuovo.

Si caricano ancora anche gli zip di allora. Le loro variabili non vengono caricate; l'anteprima ne elenca i nomi.

### Limiti da conoscere

- Le funzioni non sono protette l'una dall'altra: eseguire solo codice proprio.
- I deployment non sono isolati: condividono i posti per le chiamate contemporanee e la coda. Uno molto carico rallenta gli altri.
- Le funzioni a orario usano gli stessi posti delle chiamate: molte nello stesso minuto fanno aspettare chi chiama. Nessuna viene rifiutata perché il servizio è occupato.
- Se il servizio è spento all'ora di una partenza, quella partenza non si recupera. Se la precedente dello stesso orario è ancora in corso, si salta e il log lo dice.
- Le chiamate che aspettano un nuovo tentativo lasciano il posto alle altre, e non c'è un limite a quante possono aspettare.
- Quando il servizio si ferma, le chiamate in corso hanno 5 secondi per finire; poi si interrompono, e i tentativi che mancano non si fanno. Se era in corso una funzione a orario, il log dice che è stata interrotta.
- Una funzione a orario presente in due deployment attivi, o su due istanze, parte in ognuno: per fermarne uno c'è **Sospendi**.
- Cambiare un valore in un gruppo di variabili cambia subito i deployment che lo usano, e dalla console non si torna al valore di prima.
- Gli aggiornamenti di sicurezza delle librerie non arrivano da soli: bisogna pubblicare di nuovo la funzione e aggiornare il deployment.
- La versione di Python e i programmi di sistema sono quelli del container, uguali per tutti: ricostruire l'immagine può cambiarli anche per i deployment esistenti.
- Il servizio risponde solo da questo computer e rifiuta le richieste che partono da altre pagine web, comprese quelle su altre porte di `localhost`.
- Le pagine HTML prodotte dalle funzioni sono isolate con `Content-Security-Policy: sandbox`, perché condividono l'indirizzo con la console: i loro script non possono chiamare il servizio. Una funzione che serve un'applicazione web completa può indicare la propria `Content-Security-Policy`, ma allora i suoi script possono usare la console a nome di chi è entrato.
- Il limite di memoria vale per ogni processo, non per la somma dei processi figli, e solo su Linux (quindi sempre nel container).
- Il registro (`data/calls.db`) conserva 30 giorni di esiti, consumi e log. Non contiene richieste e risposte, salvo ciò che la funzione stessa scrive nel log o in un messaggio d'errore. Le richieste di esempio salvate dalla console restano invece in `tests/`, file compresi.

### Lingue

I testi della console e i messaggi d'errore sono in `src/litefunc/static/locales/`, un file per lingua. Per aggiungerne una, copia `en.json` con il codice della nuova lingua in minuscolo (per esempio `fr.json` o `pt-br.json`), traduci i valori lasciando invariati i segnaposto come `{name}` e lancia `uv run pytest tests/test_i18n.py`, che segnala testi mancanti o errati. La guida resta in inglese finché non traduci anche `static/guide/en.html` e `module-en.html` in due nuovi file (per esempio `fr.html` e `module-fr.html`) e indichi il primo in `guide.file`. Con Docker, ricostruisci poi l'immagine con il comando di avvio.

Le chiamate dirette alle funzioni ricevono gli errori nella lingua indicata da `Accept-Language`; senza, in italiano. Il terminale segue `LANG`. I messaggi scritti dentro una funzione restano come sono.

### Sviluppo

```bash
uv run pytest                                                                                # sul computer
docker build --target test -t litefunc-test . && docker run --rm --init litefunc-test    # come in produzione
```

Per usare la console senza Docker serve l'editor Monaco, che l'immagine Docker scarica da sola:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve
```

Con l'editor e Google Chrome installati, `uv run pytest` prova la console anche in un browser vero; altrimenti salta quei test.

#### Versione

La versione, in fondo al menu della console, sta solo in `pyproject.toml`. Prima della 1.0:

- cresce il secondo numero (0.3 → 0.4) quando arriva una novità o cambia qualcosa di esistente: `uv version --bump minor`;
- cresce il terzo (0.3.0 → 0.3.1) per sole correzioni: `uv version --bump patch`.

La 1.0 arriverà quando `event`, `context`, `function.yaml` e il formato degli zip saranno stabili: da lì, cresce il primo numero ogni volta che una funzione già scritta potrebbe smettere di andare. Questo numero non c'entra con le versioni delle funzioni pubblicate.

## English

Lightweight Python functions on your own server, or on your own computer. Each function is a folder with Python code; the engine runs it in a separate process for every HTTP call, or at the times you choose. A web console lets you write, try and publish functions, gathered in projects. A deployment decides which versions answer, and you can go back at any time. The console and the error messages are in Italian and English.

### Getting started

You need Docker.

```bash
docker compose up -d --build --wait
```

Open <http://localhost:8080/console> and choose the password. To change it, delete `data/console.json` and reload the page.

On Linux, if your user is not number 1000, start it with `LITEFUNC_UID=$(id -u) LITEFUNC_GID=$(id -g)`.

### The first call

The project `examples` contains two commented functions to start from. To make them answer:

1. In the console, with the project `examples` open, open `hello` and press **Publish**: this creates version 0001. Do the same with `text-stats`.
2. Next to **Deployments** press **+**, type the name `demo`, choose version 0001 of both and press **Create version**.
3. In the row of the version press **Activate**, then confirm with **Activate 0001** in the page that opens.

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
curl -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

### How it works

| What | What it is for |
| --- | --- |
| **Project** | Holds functions, chains and groups of variables. Two projects can have functions with the same name |
| **Function** | Answers an HTTP call or starts on a schedule. It has a draft, which you edit and run, and numbered versions that never change |
| **Chain** | Runs several functions in a row. It has no versions |
| **Group of variables** | Passwords and settings, outside the code |
| **Deployment** | A list of exact versions. It answers at `/<deployment>/<function or chain>` and starts the scheduled functions; the name is unique among all the projects |

Publishing a function, or editing a chain, does not change what callers get. For that you create a new version of the deployment, which starts with the choices of the active one: you try it while the earlier one still answers, then you activate it. The versions of a deployment never change either, and to go back you just activate an earlier one.

A deployment keeps the version numbers of the functions and a copy of the text of the chains, not of the code: this is why a function in use cannot be deleted. Of the variables it keeps only the name of the group, which can still be edited: a new value applies from the next call, for the versions already created too. Before saving, the console warns you and says which deployments change.

Responses have the headers `x-call-id`, `x-version` and `x-deployment`, for example `demo/0002`.

### Console

The **Guide** icon (?), at the bottom left, explains the basics step by step, the other icons included. The menu on the left can be reduced to a column of icons; move the mouse over an icon to read its name.

- **Home** is the page that opens first: for each project it shows the deployments in service, the contents and the calls with the errors of the last 24 hours. Without projects it says where to start.
- **Run** saves and runs the draft, with the group of variables chosen next to it, which is saved with the test: what callers get does not change.
- **Publish** creates a numbered version of code, files, settings and libraries. To use it, include it in a deployment.
- **Put in** *name of the deployment*, in the page of a function or a chain, appears when the earlier version still answers there. It prepares a version of the deployment equal to the active one, but updated, and opens the page to activate it: until you confirm, nothing changes for callers.
- **New version**, in the page of a deployment, prepares another one starting from the active one. **Run** tries it with the saved tests. **Activate** opens a page that says what changes and what to check, for example the addresses that will stop answering: the version answers only after you confirm.
- **On a schedule**, in the Settings tab under **Start**, makes a function start by itself, at one or more times, each with its own parameters. You choose them with a simple form or with a cron expression.
- **Suspend**, in the page of a deployment, stops a scheduled function at once, only there, until you press **Resume**. Meanwhile a warning appears in the Home and in the pages of the project, of the deployment and of the function.
- **Try again**, in the Settings tab under **If it fails**, runs the function again after an error: how many times and with which waits is up to you.
- **Bring into draft**, in the Versions tab of a function, copies a version into the draft without publishing anything. The earlier draft goes to **Set aside**, where you can take it back; you can also set a copy aside yourself.
- The **variables** of a group are written in the **List** tab, with name, value and an optional description; the values stay hidden until you ask to see them. The **Text** tab shows the same group as a `.env` file, to paste a whole one; the description is the comment after the value, `NAME=value # description`. A value that contains a space followed by `#` goes in quotes; in the list the console adds them. The page says which deployments and which tests use the group.
- **Duplicate** copies a function (draft and tests, without versions) or a chain under another name.
- **Delete** removes what is open for good. What is in use cannot be deleted: a function used by a chain or by a deployment, a group of variables used by a deployment, a project that has deployments. Calls already logged stay for up to 30 days, even if you create another function with the same name.
- **Tags**, optional, are written in the Settings tab and filter the list of functions. They apply as soon as you save, without publishing.
- **Dashboard** shows calls, errors and durations of the last 24 hours, 7 or 30 days, for the functions and the chains of the project in each deployment. It does not include calls rejected before starting, for example because of a method that is not allowed. Every new attempt after an error counts as a call.
- **Monitor** shows the CPU and memory used by the container in the last hour, functions included, and the disk space. The charts start again at every restart; without Docker there is only the disk space.
- The **Log** tab shows duration, CPU time and memory peak of each call. The peak is that of the largest process, not the sum; for a chain it is that of the heaviest step, while the CPU is the sum of the steps. A dash means that the value is unknown: calls made before this feature, or processes that ended abruptly.
- Drafts are ordinary files: you can edit them with another editor too. If a file changes while it is open in the console with unsaved edits, a dialog asks which copy to keep.
- `Ctrl`/`Cmd`+`S` saves, `Ctrl`/`Cmd`+`Enter` runs.
- The language is the one of the browser, if it is Italian or English; change it from the menu at the bottom left.

From the terminal, publish with `docker compose exec litefunc litefunc publish <project>/<function>`. Deployments are created and activated only from the console.

### Functions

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
    variables/<group>.env  variables and secrets, one NAME=value per line
  deployments/<name>/
    active                 number of the active version
    paused.json            suspended scheduled functions, if any
    versions/<number>.yaml functions, chains and group of variables of each version
```

Names use lowercase letters, digits and hyphens. For deployments `api`, `console` and `health` are reserved. Git keeps drafts, tests and chains; variables, versions and deployments stay only on this computer: to keep them, copy the `data/` folder.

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

`context` holds `folder`, `env`, `log` and what concerns the call: `test`, `attempt`, `call`, `schedule`, `function`, `version` and `deployment`. A function can return text, bytes, `None` (204), any value that converts to JSON, or a `Response`; `raise InvalidData("reason")` answers 422, `raise Failure("reason", 502)` with the given code. The full description, with examples, is in the console: **Guide**, then **The litefunc module**.

Settings in `function.yaml`, with their defaults:

```yaml
language: python
timeout: 30          # seconds
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # labels to filter the list in the console
```

Two entries are optional:

```yaml
schedule:                    # without it, the function answers HTTP calls
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5", params: { customer: 42 } }
    - { cron: "*/15 * * * *" }
retry:                       # without it, there are no new attempts
  attempts: 3                # new attempts, from 1 to 10
  wait: 10                   # seconds, from 0 to 3600
  policy: doubling           # the wait doubles every time, up to one hour; with fixed it is always the same
```

- A cron expression has five fields: minute, hour, day of the month, month, day of the week (0 or 7 is Sunday). Write it in quotes: without them, an initial asterisk has another meaning in YAML. If both the day of the month and the day of the week are given, one of the two is enough.
- The parameters arrive in `event.params`, always as text. They are part of the function and end up in Git: passwords belong in the group of variables.
- A scheduled function answers 404 at its address, but it can be used in a chain. Chains do not start on a schedule.
- There is a new attempt after an exception, when time is up or when a process is interrupted; not after `InvalidData`, `Failure` with a code from 400 to 499 or a `Response` with an error code. Every attempt starts from the beginning, with the request as it was at first, and repeats what had already succeeded too. The caller waits for the outcome of the last one.

Temporary files (`tempfile`) are deleted when the call ends. Threads and processes still running when `handler` returns are stopped: if you need their work, wait for it first.

### Libraries

In `requirements.txt`, one line per library. For **Run** the name alone is fine; to publish you need the exact version, for example `requests==2.32.5`. If it is missing, publishing is refused and the error suggests the line to write. `-r`, `-e`, paths and addresses cannot be published either.

The version is kept together with the full list, which includes the libraries that those bring along: if the environment is created again, the same ones are installed. In the same deployment two functions can use different versions of a library.

### Chains

A chain runs several functions in a row with a single call: what one returns becomes the request of the next, whatever the content. It is a `data/projects/<project>/chains/<name>.yaml` file, which you can also create and try from the console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST localhost:8080/<deployment>/<name>
```

- A chain does not say which versions to use: it uses those of the deployment, which must therefore include all its functions. In a trial it uses the drafts, or the versions chosen in the Test tab. `methods` does not matter, because it concerns direct calls only.
- The deployment keeps a copy of the chain. To use what you save later, create a new version and choose **current in the project** next to the chain: the initial choice is the copy of the active version.
- The first function receives the whole request, attachments included; the others only the previous result, with its type, and their own `params`, which arrive as text.
- If a function returns `Stop(…)`, the next ones do not run and that result is the response of the chain, without an error.
- If a function fails, or answers with a code outside 200-299, the chain stops. The error names the step: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Timeout, memory, request size and new attempts apply to each step, with the settings of its function: only the failed step is repeated, not those before it.

### Zip files

To move a function to another instance, open it and press **Download zip**; in the other console press **Upload zip**. It goes into the open project. The zip contains the saved draft, the tests and the latest published version, to be included in a deployment. Libraries are not in the zip: they are installed at the first call, which needs the Internet. The variables are never there: they belong to the project. When downloading you can choose to add the execution logs, in `logs/calls.csv`, and the version history: they are there for analysis and are never uploaded back.

To prepare a zip by hand, start from **Download the template** in the upload dialog: it needs one folder per function, laid out as in `data/projects/<project>/functions/`. Before uploading, the console shows what will happen. What already exists is not touched. Limits: 50 MB for the zip; 200 MB and 5000 files once extracted, not counting logs and earlier versions.

A zip contains code that will run: upload only those you trust.

### If you have data from a release without projects

`data/functions` and `data/chains` are no longer read: the terminal says so at start. Nothing is deleted or moved by itself. With the service stopped, after copying `data/` elsewhere:

1. create `data/projects/<project>/` and move the folders `functions` and `chains` into it;
2. copy the content of each `variables.env` into a group, that is `data/projects/<project>/variables/<group>.env`, then delete the `variables.env` and `active` files left in the functions;
3. start again, create a deployment with the versions you want and activate it;
4. update whoever calls: the addresses `/<function>` and `/chains/<name>` now answer 404.

Versions published back then do not have the full list of libraries: if `requirements.txt` does not give the exact version, a newer one may arrive when the environment is created again. To pin them, publish again.

Zips of that time can still be uploaded. Their variables are not uploaded; the preview lists their names.

### Known limits

- Functions are not protected from each other: run only your own code.
- Deployments are not isolated: they share the slots for concurrent calls and the queue. A very busy one slows down the others.
- Scheduled functions use the same slots as the calls: many in the same minute make callers wait. None is refused because the service is busy.
- If the service is off when a function should start, that start is not made up for. If the previous one of the same time is still in progress, it is skipped and the log says so.
- Calls waiting for a new attempt leave their place to the others, and there is no limit on how many can wait.
- When the service stops, the calls in progress have 5 seconds to finish; then they are interrupted, and the attempts still to be made are not made. If a scheduled function was running, the log says that it was interrupted.
- A scheduled function that is in two active deployments, or on two instances, starts in each: to stop one there is **Suspend**.
- Changing a value in a group of variables immediately changes the deployments that use it, and the console cannot go back to the earlier value.
- Security updates of the libraries do not arrive by themselves: you have to publish the function again and update the deployment.
- The version of Python and the system programs are those of the container, the same for everyone: building the image again can change them for existing deployments too.
- The service answers only from this computer and rejects requests coming from other web pages, including those on other `localhost` ports.
- HTML pages produced by functions are isolated with `Content-Security-Policy: sandbox`, because they share their address with the console: their scripts cannot call the service. A function that serves a complete web app can set its own `Content-Security-Policy`, but then its scripts can use the console on behalf of whoever is logged in.
- The memory limit applies to each process, not to the sum of its children, and only on Linux (so always in the container).
- The call log (`data/calls.db`) keeps 30 days of outcomes, usage and messages. It does not contain requests and responses, except what the function itself writes to the log or to an error message. Sample requests saved by the console do stay in `tests/`, files included.

### Languages

The texts of the console and the error messages are in `src/litefunc/static/locales/`, one file per language. To add one, copy `en.json` to the code of the new language in lowercase (for example `fr.json` or `pt-br.json`), translate the values leaving placeholders such as `{name}` unchanged, and run `uv run pytest tests/test_i18n.py`, which reports missing or wrong texts. The guide stays in English until you also translate `static/guide/en.html` and `module-en.html` into two new files (for example `fr.html` and `module-fr.html`) and name the first in `guide.file`. With Docker, then rebuild the image with the start command.

Direct calls to the functions get errors in the language given by `Accept-Language`; without it, in Italian. The terminal follows `LANG`: with Docker, `docker compose exec -e LANG=en litefunc litefunc publish <project>/<function>`. Messages written inside a function stay as they are.

### Development

```bash
uv run pytest                                                                                # on your computer
docker build --target test -t litefunc-test . && docker run --rm --init litefunc-test    # as in production
```

To use the console without Docker you need the Monaco editor, which the Docker image downloads by itself:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve
```

With the editor and Google Chrome installed, `uv run pytest` also tests the console in a real browser; otherwise it skips those tests.

#### Version

The version, at the bottom of the console menu, is only in `pyproject.toml`. Before 1.0:

- the second number grows (0.3 → 0.4) when there is something new or something existing changes: `uv version --bump minor`;
- the third one grows (0.3.0 → 0.3.1) for fixes only: `uv version --bump patch`.

1.0 will come when `event`, `context`, `function.yaml` and the zip format are stable: from then on, the first number grows whenever a function already written could stop working. This number has nothing to do with the versions of the published functions.
