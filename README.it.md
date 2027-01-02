<div align="center">

<img src="src/litefunc/static/logo.svg" width="120" alt="">

# LiteFunc

**Le tue funzioni, il tuo server**

[English](README.md)

</div>

Funzioni Python leggere sul proprio server o sul proprio computer. Ogni funzione è una cartella con del codice Python; il motore la esegue in un processo separato a ogni chiamata HTTP oppure agli orari scelti. Una console web permette di scrivere, provare e pubblicare le funzioni, raccolte in progetti. Un deployment decide quali versioni rispondono. Si può tornare indietro in ogni momento. Una funzione risponde a chi ha un token oppure a chiunque se la dichiari pubblica.

<img src="docs/images/console.png" alt="La console: il codice di una funzione e l'esito di una prova">

| ![La pagina che attiva una versione di un deployment](docs/images/activation.png) | ![Una catena di due funzioni e l'esito di una prova](docs/images/chain.png) |
| --- | --- |
| Prima che una versione risponda, una pagina dice che cosa cambia | Una catena esegue più funzioni in fila |
| ![La dashboard, con le chiamate delle ultime 24 ore](docs/images/dashboard.png) | ![L'elenco dei token, con i loro permessi](docs/images/tokens.png) |
| Chiamate, errori e durate di tutti i progetti | Ogni token dice che cosa può fare e dove |

## Avvio

Servono Docker e Git. Scarica il progetto e avvialo:

```bash
git clone https://github.com/giangi74/litefunc.git
cd litefunc
docker compose up -d --wait
```

> [!NOTE]
> **Su Linux, se il numero del tuo utente non è 1000** (lo dice `id -u`), fai prima questo. Se hai già lanciato `docker compose up`, poi lancialo di nuovo:
>
> - **Un numero diverso da 0**: scrivi i numeri del tuo utente e del tuo gruppo nel file `.env`, accanto a `compose.yaml`. Servono a ogni `docker compose up`, anche a quelli che farai dopo:
>
>   ```bash
>   printf 'LITEFUNC_UID=%s\nLITEFUNC_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
>   ```
>
> - **0** (root): come root LiteFunc non può isolare le funzioni. Lascia che giri come utente 1000, senza scrivere `.env`. Poi dai a lui la cartella dei dati: `sudo chown -R 1000:1000 data`.

Partono due programmi. Il **motore**, sulla porta 8080, risponde alle chiamate e fa partire gli orari. La **console**, sulla 8081, è la pagina da cui si lavora. Il motore non dipende dalla console: se lei si ferma o è occupata, le funzioni rispondono lo stesso.

La prima volta Docker scarica l'immagine già pronta, per processori Intel, AMD e ARM. Se hai modificato il codice, aggiungi `--build`: l'immagine si costruisce da questa cartella.

Crea la tua chiave per entrare, un token di gestione:

```bash
docker compose exec console litefunc token create portatile
```

Può fare tutto e dura 90 giorni. Il segreto, che inizia con `lf_`, si vede solo adesso: copialo, apri <http://localhost:8081/console> e incollalo lì. Il comando si può ripetere quando si vuole, per esempio se il token è perso o scaduto.

Lancialo proprio così: `docker compose exec` usa l'utente del servizio. Nel container del motore i dati si possono solo leggere. Creato da un altro utente, per esempio root, il file dei token non è leggibile dal servizio: chi presenta un token riceve 500 finché `data/tokens.json` e `data/tokens.lock` non tornano dell'utente giusto.

Apri poi **Monitor**: alla voce **Isolamento delle funzioni** deve dire **Attivo**. Vuol dire che ogni funzione vede solo i propri file e non i segreti degli altri progetti. Su Ubuntu, dalla versione 23.10, serve prima un'impostazione del server. Quale sia e che cosa fare negli altri casi è scritto nella guida, alla voce **Isolamento delle funzioni**.

## La prima chiamata

Il progetto `examples` contiene due funzioni commentate da cui partire. Per farle rispondere:

1. Nella console, con il progetto `examples` aperto, apri `hello` e premi **Pubblica**: nasce la versione 1. Fai lo stesso con `text-stats`.
2. Accanto a **Deployment** premi **+**, scrivi il nome `demo`, scegli la versione 1 di entrambe e premi **Crea versione**.
3. Nella riga della versione premi **Attiva**, poi conferma con **Attiva la v1** nella pagina che si apre.
4. Nel menu, sotto **Server**, premi **Token**, poi **Nuovo token**. Scrivi un nome, spunta `call` nella riga di `examples`, premi **Crea token** e copia il segreto.

`hello` è pubblica e risponde a chiunque: nel suo `function.yaml` c'è `public: true`. `text-stats` no: vuole il token, anche da questo stesso computer. Al posto di `lf_...` metti il segreto:

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
export TOKEN=lf_...
curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

## Come funziona

| Che cosa | A che cosa serve |
| --- | --- |
| **Progetto** | Raccoglie funzioni, catene e variabili. Due progetti possono avere funzioni con lo stesso nome |
| **Funzione** | Risponde a una chiamata HTTP o parte a orario. Ha una bozza che si modifica e si prova. Le versioni numerate invece non cambiano più |
| **Catena** | Esegue più funzioni in fila. Non ha versioni |
| **Variabili** | Password e impostazioni, fuori dal codice. Un gruppo ne mette insieme più d'una |
| **Deployment** | Un elenco di versioni precise. Risponde a `/<deployment>/<funzione o catena>` e fa partire le funzioni a orario; il nome è unico fra tutti i progetti |
| **Token** | La chiave di chi apre la console o di un programma: dice che cosa può fare, dove e fino a quando |

Pubblicare una funzione o modificare una catena non cambia ciò che risponde a chi chiama. Per quello si crea una nuova versione del deployment, che nasce con le scelte di quella attiva: la si prova mentre risponde ancora la precedente e poi la si attiva. Anche le versioni di un deployment non cambiano più: per tornare indietro basta riattivarne una.

Un deployment conserva i numeri di versione delle funzioni e una copia del testo delle catene, non del codice: per questo una funzione in uso non si può eliminare. Delle variabili conserva solo il nome. Restano modificabili: un valore nuovo vale dalla chiamata successiva, anche per le versioni già create. Prima di salvare, la console avvisa e dice quali deployment cambiano.

Ogni risposta ha l'intestazione `x-call-id`, il numero della chiamata. Chi presenta un token con `call` riceve anche `x-version` e `x-deployment`, per esempio `demo/2`.

## Prima di usarlo davvero

- L'isolamento separa i file e i segreti dei progetti ma non basta per eseguire codice di sconosciuti.
- LiteFunc non controlla che davanti ci sia HTTPS: senza, i token viaggiano in chiaro. All'inizio le porte sono aperte solo su questo computer. Per aprirle ad altri segui [Da un altro computer](docs/proxy.it.md).

Gli altri sono in [Limiti da conoscere](docs/limits.it.md).

## Documentazione

Con LiteFunc acceso, l'icona **Guida** (?), in basso a sinistra nella console, spiega tutto passo per passo. Qui invece ci sono queste pagine:

- [Token e funzioni pubbliche](docs/tokens.it.md): chi può fare che cosa e dove
- [Da un altro computer](docs/proxy.it.md): HTTPS con un proxy e un nome per ogni funzione
- [Con Nomad](docs/nomad.it.md), al posto di Docker Compose
- [Console](docs/console.it.md): che cosa fa ogni pagina e ogni pulsante
- [Funzioni](docs/functions.it.md): codice, impostazioni, orari, librerie, catene e zip
- [Limiti da conoscere](docs/limits.it.md)
- [Sviluppo](docs/development.it.md): test, lingue e versioni nuove

## Aggiornamenti

Leggi in [`CHANGELOG.md`](CHANGELOG.md) che cosa cambia e che cosa va fatto a mano. Fai un backup come dice la guida alla voce [Fare un backup](http://localhost:8081/console/guide/it.html#backup). Poi, nella cartella di LiteFunc:

```bash
git pull &&
  docker compose pull &&
  docker compose up -d --wait
```

`git pull` aggiorna anche `compose.yaml`, che a volte cambia insieme all'immagine. Se qualcosa non si scarica, gli altri comandi non partono e la versione di prima resta accesa. Se hai modificato il codice o il `Dockerfile`, al posto di `docker compose pull` usa `docker compose build --pull`. Con Nomad vedi [Con Nomad](docs/nomad.it.md).

Per restare su una versione precisa, in `compose.yaml` scrivi il suo numero al posto di `latest`. L'elenco è nella [pagina delle immagini](https://github.com/giangi74/litefunc/pkgs/container/litefunc).

## Com'è nato questo progetto

LiteFunc è progettato al 100% da me (un umano 🙂) e realizzato al 100% dall'AI. Le idee, i requisiti e ogni decisione sono miei. Codice, test automatici e documentazione li ha scritti un'AI, [Claude Code](https://claude.com/claude-code), sotto la mia guida. Molte delle prove sul campo le ho fatte io e ho rivisto alcune parti salienti del codice.

Tienine conto e leggi [Prima di usarlo davvero](#prima-di-usarlo-davvero).

## Licenza

LiteFunc ha la licenza [MIT](LICENSE). Fa eccezione `docker/seccomp.json`, che viene da [moby/profiles](https://github.com/moby/profiles) e ha la licenza [Apache 2.0](docker/LICENSE.seccomp).
