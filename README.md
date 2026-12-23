# OpenLambda

Una piattaforma in stile AWS Lambda che gira sul proprio computer. Ogni funzione è una cartella con del codice Python; il motore la esegue in un processo separato a ogni chiamata HTTP.

## Avvio

Serve Docker.

```bash
docker compose up -d --build --wait
docker compose exec openlambda openlambda pubblica somma
curl -d '{"a": 2, "b": 3}' localhost:8080/somma
```

Su Linux, se il proprio utente non ha numero 1000, avviare con `OPENLAMBDA_UID=$(id -u) OPENLAMBDA_GID=$(id -g)`.

## Creare una funzione

```
dati/funzioni/<nome>/
  bozza/
    handler.py        codice (obbligatorio)
    funzione.yaml     impostazioni
    requisiti.txt     librerie
  ambiente.env        variabili e segreti, una riga NOME=valore ciascuno
```

Il nome usa lettere minuscole, cifre e trattini. `api`, `catene`, `console` e `salute` sono riservati.

```python
from openlambda import DatiNonValidi, Risposta

def handler(event, context):
    if "nome" not in event.parametri:
        raise DatiNonValidi("manca il parametro nome")   # 422
    context.log.info("saluto in corso")
    return Risposta("<h1>Ciao</h1>", "text/html", 200, {"X-Prova": "1"})
```

| `event` | Contenuto |
| --- | --- |
| `metodo`, `percorso` | `GET`, `/a/b` (la parte dopo il nome, vuota se manca) |
| `parametri` | Parametri dell'indirizzo e del modulo; se ripetuti, una lista |
| `intestazioni` | Nomi in minuscolo |
| `corpo`, `testo`, `json()` | Byte, testo, JSON; se illeggibile, 422 |
| `file["campo"]` | `.percorso` su disco, `.nome` originale, `.tipo` |

I file temporanei (`tempfile`) vengono cancellati a fine chiamata. Thread e processi ancora attivi quando `handler` restituisce il risultato vengono chiusi: se il loro lavoro serve, va atteso prima.

`context` contiene `cartella`, `env` e `log`. Una funzione può restituire testo, byte, `None` (204), qualsiasi valore convertibile in JSON oppure una `Risposta`.

Impostazioni di `funzione.yaml`, con i valori iniziali:

```yaml
linguaggio: python
timeout: 30          # secondi
memoria: 512         # MB
richiesta_max: 20    # MB
metodi: [GET, POST]
```

`openlambda pubblica <nome>` copia la bozza in una nuova versione, attiva dalla chiamata successiva. Le modifiche ad `ambiente.env` valgono subito.

## Funzioni incluse

| Funzione | Esempio |
| --- | --- |
| `somma` | `curl -d '{"a": 2, "b": 3}' localhost:8080/somma` |
| `ridimensiona` | `curl -F file=@foto.jpg -F larghezza=800 localhost:8080/ridimensiona -o piccola.jpg` |
| `titolo-pagina` | `curl "localhost:8080/titolo-pagina?url=https://example.com"` |

## Limiti da conoscere

- Le funzioni non sono protette l'una dall'altra: eseguire solo codice proprio.
- Il servizio risponde solo da questo computer e rifiuta le richieste che partono da altre pagine web, comprese quelle su altre porte di `localhost`.
- Il limite di memoria vale per ogni processo, non per la somma dei processi figli, e solo su Linux (quindi sempre nel container).
- Il registro (`dati/registro.db`) conserva 30 giorni di esiti e log. Non contiene richieste e risposte, salvo ciò che la funzione stessa scrive nel log o in un messaggio d'errore.

## Sviluppo

```bash
uv run pytest                                                                     # sul computer
docker build --target test -t openlambda-test . && docker run --rm --init openlambda-test   # come in produzione
```
