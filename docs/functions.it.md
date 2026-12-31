[LiteFunc](../README.it.md) · [English](functions.md)

# Funzioni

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
    variables/<nome>.env   variabili e segreti, una riga NOME=valore ciascuno
    variables/<nome>.yaml  gruppi di variabili: più nomi uno dopo l'altro, variables: [common, live]
  deployments/<nome>/
    active                 numero della versione attiva
    paused.json            funzioni a orario sospese, se ce ne sono
    debug.json             funzioni con il debug acceso, se ce ne sono
    versions/<numero>.yaml funzioni, catene e nome delle variabili di ogni versione
  templates/<nome>/        i tuoi modelli: draft/, tests/ e info.json con la descrizione
  tokens.json              nomi, permessi e impronte dei token
  settings.json            impostazioni del server cambiate dalla console
  actions/                 registro delle azioni, quale token ha fatto che cosa: un file per ogni mese
  calls.db                 registro delle chiamate, scritto dalla console
  engines/main/            ciò che scrive il motore: il suo stato, gli orari, le chiamate da portare nel registro e le registrazioni del debug
```

I nomi usano lettere minuscole, cifre e trattini. Git tiene bozze, test, catene e modelli; variabili, versioni, deployment e token restano solo su questo computer: per conservarli fai un backup della cartella `data/`. I passi, anche per ripristinarlo, sono nella guida, alla voce **Fare un backup**.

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

`context` contiene `folder`, `env`, `log` e ciò che riguarda la chiamata: `test`, `attempt`, `last_attempt`, `call`, `schedule`, `due`, `previous`, `function`, `version` e `deployment`. Una funzione può restituire testo, byte, `None` (204), qualsiasi valore convertibile in JSON, date comprese, oppure una `Response`; `raise InvalidData("motivo")` risponde 422, `raise Failure("motivo", 502)` con il codice indicato. La descrizione completa, con esempi, è nella console: **Guida**, poi **Il modulo litefunc**.

Impostazioni di `function.yaml`, con i valori iniziali:

```yaml
language: python
timeout: 30          # secondi
memory: 512          # MB
max_request: 20      # MB
methods: [GET, POST]
tags: []             # etichette per filtrare la lista nella console
```

Quattro voci sono facoltative:

```yaml
public: true                 # senza, risponde solo a chi ha un token
schedule:                    # senza, la funzione risponde alle chiamate HTTP
  timezone: Europe/Rome
  times:
    - { cron: "0 7 * * 1-5", params: { customer: 42 } }
    - { cron: "*/15 * * * *" }
retry:                       # senza, non si riprova
  attempts: 3                # nuovi tentativi, da 1 a 10
  wait: 10                   # secondi, da 0 a 3600
  policy: doubling           # l'attesa raddoppia ogni volta, fino a un'ora; con fixed è sempre uguale
variables:                   # quelle che servono: la console controlla che ci siano
  names: [SMTP_HOST, SMTP_USER]
  strict: true               # senza, avvisa soltanto
```

- Un'espressione cron ha cinque campi: minuto, ora, giorno del mese, mese, giorno della settimana (0 o 7 è domenica). Scrivila tra virgolette: senza, un asterisco iniziale ha un altro significato in YAML. Se sono indicati sia il giorno del mese sia quello della settimana, basta che ne valga uno.
- I parametri arrivano in `event.params`, sempre come testo. Fanno parte della funzione e finiscono in Git: le password vanno nelle variabili.
- Una funzione a orario non risponde al suo indirizzo, neanche con `public: true`, ma si può usare in una catena. Le catene non partono a orario.
- `context.due` è il momento previsto della partenza e `context.previous` la partenza prevista prima, dello stesso orario: tra i due c'è il periodo su cui lavorare, uguale in tutti i tentativi. `context.last_attempt` dice se è l'ultimo.
- `variables` è un controllo, non un limite: la funzione le riceve comunque tutte. Con `strict` una versione del deployment non si crea e non si attiva se tra le sue variabili ne manca una, o è vuota, e nessuno può toglierla finché la funzione è in servizio. Le chiamate non vengono mai fermate.
- Si riprova dopo un'eccezione, il tempo scaduto o un processo interrotto; non dopo `InvalidData`, `Failure` con un codice da 400 a 499 o una `Response` con un codice d'errore. Ogni tentativo ricomincia da capo, con la richiesta com'era all'inizio, e ripete anche ciò che era già riuscito. Chi chiama aspetta l'esito dell'ultimo.

Ogni funzione gira in un piccolo container tutto suo, creato dentro quello di LiteFunc. Vede solo il suo codice, le sue librerie, le sue variabili e i file della chiamata: non gli altri progetti, e nemmeno le altre funzioni del suo progetto. Come funziona, e come sapere se è attivo, è nella guida, alla voce **Isolamento delle funzioni**.

Si scrive solo nei file temporanei (`tempfile`), che vengono cancellati a fine chiamata: accanto al codice l'errore è «Read-only file system». Non c'è una cartella per conservare dati tra una chiamata e l'altra. Thread e processi ancora attivi quando `handler` restituisce il risultato vengono chiusi: se il loro lavoro serve, va atteso prima.

## Librerie

In `requirements.txt`, una riga per libreria. Per **Prova** va bene anche solo il nome; per pubblicare serve la versione esatta, per esempio `requests==2.32.5`. Se manca, la pubblicazione viene rifiutata e l'errore suggerisce la riga da scrivere. Non si pubblicano nemmeno `-r`, `-e`, percorsi e indirizzi.

Insieme alla versione si conserva l'elenco completo, con le librerie che quelle portano con sé: se l'ambiente viene ricreato, si reinstallano le stesse. Nello stesso deployment due funzioni possono usare versioni diverse di una libreria.

Ogni progetto scarica e conserva le proprie librerie: due progetti che usano pandas lo tengono due volte. Si installano in un container come quello delle funzioni, che vede solo la cartella della funzione e le librerie di quel progetto. Per questo:

- Una libreria tua va messa nella bozza come file già pronto (`.whl`), che si carica dalla console con **File**: per esempio in una cartella `wheels`, con le righe `--find-links wheels` e `mialibreria==1.0`. Come cartella di sorgenti di solito non si installa, perché lì si può solo leggere.
- Un archivio di librerie privato si indica con le variabili di `uv` date al servizio, per esempio `UV_INDEX`, in `environment` di `compose.yaml` o in `env` del job di Nomad. `~/.netrc` e le impostazioni personali di `uv` non vengono lette, e `UV_CACHE_DIR` non ha effetto. Un file indicato da una variabile `UV_…` o da `SSL_CERT_FILE` si vede solo se è sotto `/etc` o `/usr` del container.
- Attenzione: ciò che scrivi in quelle variabili, e sotto `/etc`, lo può leggere chi scrive funzioni, in ogni progetto. Se serve una password, usane una che permetta solo di scaricare.

## Catene

Una catena esegue più funzioni in fila con una sola chiamata: ciò che restituisce una diventa la richiesta della successiva, qualunque sia il contenuto. È un file `data/projects/<progetto>/chains/<nome>.yaml`, che si crea e si prova anche dalla console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST -H "X-LiteFunc-Token: $TOKEN" localhost:8080/<deployment>/<nome>
```

- Una catena non dice quali versioni usare: usa quelle del deployment, che deve quindi includere tutte le sue funzioni. In prova usa le bozze, oppure le versioni scelte nella scheda Test. `methods` non conta, perché riguarda solo le chiamate dirette.
- Il deployment conserva una copia della catena. Per usare ciò che salvi dopo, crea una nuova versione e accanto alla catena scegli **attuale del progetto**: la scelta iniziale è la copia della versione attiva.
- Con `public: true` accanto a `steps` la catena risponde a chiunque. Conta solo ciò che dice la catena: le sue funzioni restano chiuse al loro indirizzo. Scrivi proprio `true`: altre parole, come `yes`, sono un errore.
- La prima funzione riceve la richiesta completa, allegati compresi; le altre solo il risultato precedente, con il suo tipo, e i propri `params`, che arrivano come testo.
- Se una funzione restituisce `Stop(…)`, le successive non partono e quel risultato è la risposta della catena, senza errore.
- Se una funzione fallisce, o risponde con un codice diverso da 200-299, la catena si ferma. A chi presenta un token con `call` l'errore indica il passo: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Tempo massimo, memoria, dimensione della richiesta e nuovi tentativi valgono per ogni passo, secondo le impostazioni della sua funzione: si ripete solo il passo fallito, non quelli prima.

## Zip

Per spostare una funzione su un'altra istanza, aprila, premi **Altro** e poi **Scarica zip**; nell'altra console premi **Carica zip**. Arriva nel progetto aperto. Lo zip contiene la bozza salvata, i test e l'ultima versione pubblicata, da includere poi in un deployment. Le librerie non sono nello zip: si installano alla prima chiamata, e lì serve Internet. Le variabili non ci sono mai: appartengono al progetto. Allo scarico si può scegliere di aggiungere i log di esecuzione, in `logs/calls.csv`, e lo storico delle versioni: servono per l'analisi e non vengono mai ricaricati.

Per preparare uno zip a mano, parti da **Scarica il modello** nella finestra di caricamento: serve una cartella per funzione, disposta come in `data/projects/<progetto>/functions/`. Prima di caricare, la console mostra che cosa succederà. Ciò che esiste già non viene toccato. Limiti: 50 MB lo zip; 200 MB e 5000 file una volta estratto, esclusi log e versioni precedenti.

Uno zip contiene codice che verrà eseguito: carica solo quelli di cui ti fidi.
