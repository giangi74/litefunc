<div align="center">

<img src="src/litefunc/static/logo.svg" width="120" alt="">

# LiteFunc

**Light functions. Your server.** · **Funzioni leggere. Il tuo server.**

[Italiano](#italiano) · [English](#english)

</div>

## Italiano

Funzioni Python leggere sul proprio server, o sul proprio computer. Ogni funzione è una cartella con del codice Python; il motore la esegue in un processo separato a ogni chiamata HTTP, oppure agli orari scelti. Una console web permette di scrivere, provare e pubblicare le funzioni, raccolte in progetti. Un deployment decide quali versioni rispondono, e si può tornare indietro in ogni momento. Una funzione risponde a chi ha un token, oppure a chiunque se la dichiari pubblica.

### Avvio

Servono Docker e Git. Scarica il progetto:

```bash
git clone https://github.com/giangi74/litefunc.git
cd litefunc
```

Su Linux guarda anche il numero del tuo utente, con `id -u`:

- **1000**: non devi fare altro.
- **0**, cioè root: come root LiteFunc non può isolare le funzioni. Lascia che giri come utente 1000, senza scrivere `.env`, e dai a lui la cartella dei dati: `sudo chown -R 1000:1000 data`.
- **Un altro numero**: scrivi i numeri del tuo utente nel file `.env`, accanto a `compose.yaml`. Servono a ogni `docker compose up`, anche a quelli che farai dopo:

  ```bash
  printf 'LITEFUNC_UID=%s\nLITEFUNC_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
  ```

Poi avvia:

```bash
docker compose up -d --wait
```

La prima volta Docker scarica l'immagine già pronta, per processori Intel, AMD e ARM. Se hai modificato il codice, aggiungi `--build`: l'immagine si costruisce da questa cartella.

Apri <http://localhost:8080/console> e scegli la password. Si cambia nella pagina **Impostazioni e manutenzione**; se l'hai dimenticata, cancella `data/console.json` e ricarica la pagina.

Apri poi **Monitor**: alla voce **Isolamento delle funzioni** deve dire **Attivo**. Vuol dire che ogni funzione vede solo i propri file, e non i segreti degli altri progetti. Su Ubuntu, dalla versione 23.10, serve prima un'impostazione del server. Quale, e che cosa fare negli altri casi, è nella guida, alla voce **Isolamento delle funzioni**.

La password vale solo dal computer su cui gira LiteFunc. Per tutto il resto servono i token, cioè chiavi con dei permessi e una scadenza. Il primo si può creare dal terminale:

```bash
docker compose exec litefunc litefunc token create portatile
```

Nasce un token di gestione, che può fare tutto e dura 90 giorni. Il segreto, che inizia con `lf_`, si vede solo adesso: copialo. Il comando si può ripetere quando si vuole, per esempio se si è perso l'ultimo token.

Lancialo proprio così: `docker compose exec` usa l'utente del servizio. Creato da un altro utente, per esempio root, il file dei token non è leggibile dal servizio, e dove serve un token chi lo presenta riceve 500 finché `data/tokens.json` e `data/tokens.lock` non tornano dell'utente giusto.

### La prima chiamata

Il progetto `examples` contiene due funzioni commentate da cui partire. Per farle rispondere:

1. Nella console, con il progetto `examples` aperto, apri `hello` e premi **Pubblica**: nasce la versione 0001. Fai lo stesso con `text-stats`.
2. Accanto a **Deployment** premi **+**, scrivi il nome `demo`, scegli la versione 0001 di entrambe e premi **Crea versione**.
3. Nella riga della versione premi **Attiva**, poi conferma con **Attiva la 0001** nella pagina che si apre.
4. Nel menu, sotto **Server**, premi **Token**, poi **Nuovo token**. Scrivi un nome, spunta `call` nella riga di `examples`, premi **Crea token** e copia il segreto.

`hello` è pubblica, perché nel suo `function.yaml` c'è `public: true`, e risponde a chiunque. `text-stats` no: vuole il token, anche da questo stesso computer. Al posto di `lf_...` metti il segreto:

```bash
curl "localhost:8080/demo/hello?name=Ada"                                       # {"message": "Hello, Ada!"}
export TOKEN=lf_...
curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
```

### Come funziona

| Che cosa | A che cosa serve |
| --- | --- |
| **Progetto** | Raccoglie funzioni, catene e gruppi di variabili. Due progetti possono avere funzioni con lo stesso nome |
| **Funzione** | Risponde a una chiamata HTTP o parte a orario. Ha una bozza, che si modifica e si prova, e versioni numerate che non cambiano più |
| **Catena** | Esegue più funzioni in fila. Non ha versioni |
| **Gruppo di variabili** | Password e impostazioni, fuori dal codice |
| **Deployment** | Un elenco di versioni precise. Risponde a `/<deployment>/<funzione o catena>` e fa partire le funzioni a orario; il nome è unico fra tutti i progetti |
| **Token** | La chiave di un programma, o di chi arriva da un altro computer: dice che cosa può fare, dove e fino a quando |

Pubblicare una funzione, o modificare una catena, non cambia ciò che risponde a chi chiama. Per quello si crea una nuova versione del deployment, che nasce con le scelte di quella attiva: la si prova mentre risponde ancora la precedente e poi la si attiva. Anche le versioni di un deployment non cambiano più, e per tornare indietro basta riattivarne una.

Un deployment conserva i numeri di versione delle funzioni e una copia del testo delle catene, non del codice: per questo una funzione in uso non si può eliminare. Delle variabili conserva solo il nome del gruppo, che resta modificabile: un valore nuovo vale dalla chiamata successiva, anche per le versioni già create. Prima di salvare, la console avvisa e dice quali deployment cambiano.

Ogni risposta ha l'intestazione `x-call-id`, il numero della chiamata. Chi presenta un token con `call` riceve anche `x-version` e `x-deployment`, per esempio `demo/0002`.

### Token e funzioni pubbliche

Un token si crea e si revoca nella pagina **Token** della console, e si manda nell'intestazione `X-LiteFunc-Token`. Può avere sei permessi:

| Permesso | Permette di | È un vero limite? |
| --- | --- | --- |
| `call` | Chiamare le funzioni e le catene in servizio | Sì |
| `read` | Leggere codice, test, versioni, deployment, log e statistiche; mai i valori delle variabili | Sì |
| `deploy` | Pubblicare la bozza che c'è già; creare, provare e attivare versioni dei deployment | Sì, ma esegue il codice scritto da altri con le variabili del deployment: se quel codice le restituisce o le scrive nel log, si leggono |
| `secrets` | Leggere e modificare i gruppi di variabili | Sì, se l'isolamento delle funzioni è attivo. Chi cambia le variabili può far eseguire comandi, ma solo dentro quel progetto |
| `write` | Modificare, provare ed eliminare funzioni, catene e test; caricare zip; eliminare deployment | Sì, se l'isolamento delle funzioni è attivo. Chi scrive il codice può eseguirlo, e così legge anche le variabili di quel progetto |
| `monitor` | Leggere lo stato di LiteFunc per un sistema di monitoraggio, e nient'altro | Sì. Chi lo ha vede i nomi di progetti, deployment, funzioni e catene |

- Se il Monitor dice che l'isolamento **non** è attivo, `secrets` e `write` portano a tutto, anche se dati su un progetto solo. Se è attivo resta qualche modo per uscire dal progetto: è in [Limiti da conoscere](#limiti-da-conoscere).
- Ogni permesso vale su tutti i progetti, su uno solo o, per `call` e `deploy`, su un solo deployment: `shop/live` e non `shop/prova`. `monitor` vale solo su tutti i progetti.
- `deploy`, `secrets` e `write` comprendono `read` sul progetto. Nessuno comprende `call`. Chi ha `read` su tutti i progetti può già leggere lo stato, anche senza `monitor`.
- Il segreto si vede una volta sola. In `data/tokens.json` c'è solo la sua impronta, da cui non si può risalire al segreto.
- La revoca vale dalla richiesta successiva. Per revocarli tutti insieme, cancella `data/tokens.json`. Cambiare la password non revoca i token.

**Funzioni pubbliche.** Senza un token una funzione risponde 401, anche dal computer su cui gira. Per farla rispondere a chiunque si sceglie **Chiunque** nella scheda Impostazioni, alla voce **Chi può chiamarla**, oppure si scrive `public: true` in `function.yaml` o nel file della catena. Fa parte della versione: vale dopo aver pubblicato e attivato.

**Errori.** Chi presenta un token con `call` vede tutto: eccezione, file, riga e passo della catena. Gli altri ricevono un messaggio generico e il numero della chiamata, che serve a ritrovarla nella scheda Log. I messaggi scritti con `InvalidData` e `Failure`, e quelli di `event.param`, `event.json` ed `event.file`, arrivano invece a chiunque.

Con un token si può comandare tutto LiteFunc anche da uno script, per esempio per mettere in servizio le modifiche: gli indirizzi e un esempio sono nella guida, alla voce **Comandare LiteFunc da un programma**.

**Zabbix.** LiteFunc si può sorvegliare con Zabbix 8.0: avvisa se è spento, se una funzione dà errori o non parte a orario, o se il disco si riempie. Il modello da importare e i passi sono nella guida, alla voce **Collegare Zabbix**.

### Da un altro computer

`compose.yaml` apre la porta 8080 solo sul computer su cui gira LiteFunc. Per arrivarci da fuori serve un proxy, cioè un programma sullo stesso server che riceve le richieste da Internet, si occupa di HTTPS e le passa a LiteFunc. Questa è la configurazione per [Caddy](https://caddyserver.com), che ottiene da sé i certificati, provata con la versione 2.11:

```caddyfile
{
	log {
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
}

litefunc.example.com {
	@console path /console /console/* /api/languages
	@token {
		path /api/*
		header X-LiteFunc-Token *
	}
	handle @console {
		reverse_proxy localhost:8080
	}
	handle @token {
		reverse_proxy localhost:8080
	}
	respond 404
}

functions.example.com {
	@reserved path / /api /api/* /console /console/* /health
	respond @reserved 404
	reverse_proxy localhost:8080
}
```

1. Scegli due nomi e falli puntare al server: uno per la console e le API, uno per le funzioni. Con uno solo, una pagina prodotta da una funzione avrebbe lo stesso indirizzo della console e, se la funzione indica una propria `Content-Security-Policy`, potrebbe prenderne il token.
2. Metti la configurazione nel `Caddyfile`, con i tuoi nomi al posto di `litefunc.example.com` e `functions.example.com`, e ricarica Caddy. Le porte 80 e 443 del server devono essere aperte.
3. Avvia LiteFunc con `LITEFUNC_FUNCTIONS_URL=https://functions.example.com`, sulla stessa riga del comando di avvio o nel file `.env` accanto a `compose.yaml`. È facoltativo: dice solo quale indirizzo la console mostra e copia per le funzioni, non chi può chiamarle. Si può scrivere anche dopo, in **Impostazioni e manutenzione**.
4. Apri `https://litefunc.example.com/console`. Al posto della password chiede un token di gestione, come quello creato all'avvio. La pagina lo ricorda finché non chiudi la scheda; **Esci** lo dimentica, ma non lo revoca.

**La regola da non togliere** è `header X-LiteFunc-Token *`: le API passano solo con un token. Senza, chiunque da fuori potrebbe scegliere la password al posto tuo, o provarle senza limiti. In questa configurazione anche i nomi dei siti fermano chi finge di essere sul server scrivendo `Host: localhost`, perché Caddy risponde solo a quelli.

**Con un altro proxy** i nomi non bastano: Apache e nginx, di norma, passano a LiteFunc `Host: localhost:8080`, e ogni richiesta da fuori sembra partire dal server. Metti la stessa regola nel sito della console e, in quello delle funzioni, rifiuta `/api` e `/console` come fa `@reserved`. Controlla poi che i log non contengano quell'intestazione.

**I token nei log di Caddy.** Il primo blocco li tiene fuori. Senza, Caddy li scrive in chiaro: a ogni richiesta se accendi `log`, e anche da solo quando LiteFunc non risponde. Il blocco deve stare all'inizio, e può essercene uno solo: se il tuo `Caddyfile` ne ha già uno, aggiungi lì la parte `log`, o solo `format filter` se un `log` c'è già.

Quel blocco però non vale per un sito che ha un `log` con delle impostazioni sue, per esempio per scrivere in un file. Lì il filtro va ripetuto:

```
	log {
		output file /var/log/caddy/litefunc.log
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
```

#### Un nome per ogni funzione

Di norma una funzione si chiama con il nome del deployment e il suo, come `https://functions.example.com/demo/hello`. Per darle un nome tutto suo, come `https://hello.example.com/`, aggiungi un sito al proxy: in LiteFunc non cambia nulla. Il nome può essere diverso da quello della funzione, e deve puntare al server: nel DNS un record `*.example.com` li copre tutti.

Con **Caddy**:

```caddyfile
hello.example.com {
	rewrite * /demo/hello{path}
	reverse_proxy localhost:8080
}
```

Se ogni nome è quello della sua funzione, basta un blocco per tutte: elenca i nomi nella prima riga, separati da virgole, e scrivi `rewrite * /demo/{labels.2}{path}`. `{labels.2}` è la terza parola da destra, qui `hello`: con un dominio più lungo, come `hello.shop.example.com`, diventa `{labels.3}`.

Con **nginx**:

```nginx
server {
	listen 443 ssl;
	server_name hello.example.com;
	ssl_certificate /etc/letsencrypt/live/hello.example.com/fullchain.pem;
	ssl_certificate_key /etc/letsencrypt/live/hello.example.com/privkey.pem;
	client_max_body_size 20m;

	location / {
		proxy_pass http://127.0.0.1:8080/demo/hello/;
		proxy_set_header Host $host;
	}
}
```

Con **Apache**, che deve avere i moduli `ssl`, `proxy` e `proxy_http`:

```apache
<VirtualHost *:443>
	ServerName hello.example.com
	SSLEngine on
	SSLCertificateFile /etc/letsencrypt/live/hello.example.com/fullchain.pem
	SSLCertificateKeyFile /etc/letsencrypt/live/hello.example.com/privkey.pem

	ProxyPreserveHost On
	ProxyPass / http://127.0.0.1:8080/demo/hello/
</VirtualHost>
```

Con nginx e Apache la barra dopo `hello`, alla fine dell'indirizzo, serve. I certificati si ottengono a parte, per esempio con [Certbot](https://certbot.eff.org); Caddy invece fa da sé.

- **Il percorso.** `https://hello.example.com/2026` arriva alla funzione con `event.path` uguale a `/2026`. Con il solo nome vale `/`, e non è vuoto.
- **Token, console e API.** Una funzione protetta continua a chiedere il token. Da questi nomi si arriva solo a quella funzione, mai alla console o alle API: la regola `@reserved` qui non serve.
- **Le catene** non accettano nulla dopo il nome, neanche una barra. Con Caddy scrivi `rewrite * /demo/nome-catena`. Con nginx scrivi `location = /` e togli la barra alla fine di `proxy_pass`. Con Apache, al posto di `ProxyPass`, metti `ProxyPassMatch "^/()$" "http://127.0.0.1:8080/demo/nome-catena$1"`: senza le parentesi vuote e `$1` Apache aggiunge la barra.
- **I nomi che non conosce.** Caddy risponde solo ai nomi elencati. nginx e Apache danno gli altri al primo sito che trovano, che può essere quello di una funzione: se vuoi rifiutarli, mettine prima uno che non passa nulla a LiteFunc. Con nginx basta `server { listen 443 ssl default_server; ssl_reject_handshake on; }`.
- **I limiti di nginx.** Senza `client_max_body_size` rifiuta le richieste sopra 1 MB: `20m` è il limite iniziale di una funzione, alzalo se il suo `max_request` è più alto. Aspetta una risposta per 60 secondi: per una funzione più lenta aggiungi `proxy_read_timeout`. Con Apache l'attesa si cambia con `ProxyTimeout`.
- **L'indirizzo lungo** continua a funzionare, ed è quello che la console mostra e copia.

### Con Nomad

[Nomad](https://developer.hashicorp.com/nomad) avvia container su uno o più server. `litefunc.nomad.hcl` è un job di esempio, che fa ciò che `compose.yaml` fa con Docker. Il nome del server, l'immagine, la cartella dei dati, l'indirizzo e la memoria sono esempi: metti i tuoi.

1. Sul server crea la cartella dei dati. Deve essere dell'utente 1000, quello con cui gira il container.

   ```bash
   sudo install -d -o 1000 -g 1000 /srv/litefunc/data
   ```

   Se hai già un LiteFunc con la sua cartella `data/`, copia lì il contenuto e dallo all'utente 1000. Prima però ferma il vecchio: una copia fatta mentre gira può restare a metà, e con tutti e due accesi ogni orario parte due volte. Se è una versione senza isolamento delle funzioni, prima di fermarla segui i primi quattro passi [per chi arriva da lì](#se-arrivi-da-una-versione-senza-isolamento-delle-funzioni). Dalla sua cartella, se è sullo stesso server:

   ```bash
   docker compose stop
   sudo cp -a data/. /srv/litefunc/data/
   sudo chown -R 1000:1000 /srv/litefunc/data
   ```

2. Aggiungi queste righe alla configurazione del client di Nomad su quel server, poi riavvia Nomad. Se i blocchi `client` e `plugin "docker"` ci sono già, metti le righe dentro quelli.

   ```hcl
   client {
     host_network "local" {
       cidr = "127.0.0.1/32"
     }
   }

   plugin "docker" {
     config {
       volumes {
         enabled = true
       }
     }
   }
   ```

   `host_network` dà il nome `local` all'indirizzo 127.0.0.1, che il job usa per la porta. `volumes` permette ai job di usare cartelle del server: vale per tutti i job, non solo per questo.

3. Scegli l'immagine, in `image`. Quella già pronta è `ghcr.io/giangi74/litefunc`, per processori Intel, AMD e ARM: Nomad la scarica da solo. Dopo i due punti scrivi il numero di una [versione pubblicata](https://github.com/giangi74/litefunc/pkgs/container/litefunc), non `latest`: Nomad la scaricherebbe di nuovo a ogni avvio, e la versione potrebbe cambiare senza che tu lo chieda.

   Se hai modificato il codice o il `Dockerfile`, costruiscila tu sul server, con un'etichetta precisa, per esempio la data, e scrivi quella in `image`. `--pull` prende le immagini di partenza più recenti, anche se il server ne ha già di vecchie.

   ```bash
   docker build --pull --target service -t litefunc:2026-12-29 .
   ```

   L'immagine va fatta per il processore del server. Da un Mac con processore Apple, per un server Intel o AMD, si aggiunge `--platform linux/amd64`, e poi la si copia:

   ```bash
   docker build --pull --platform linux/amd64 --target service -t litefunc:2026-12-29 .
   docker save litefunc:2026-12-29 | ssh server docker load
   ```

   Nomad cancella un'immagine pochi minuti dopo che il job si è fermato, e una costruita da te non la ritroverebbe. Aggiungi quindi `gc { image = false }` accanto a `volumes`, nella configurazione del passo 2. Vale per tutti i job: le immagini vecchie, di qualunque job, restano sul server finché non le cancelli a mano.

4. Metti i tuoi valori in `litefunc.nomad.hcl` e avvialo con `nomad job run litefunc.nomad.hcl`.
5. Scegli subito la password. La console con la password si apre solo da `localhost`: da un altro computer ci arrivi con `ssh -L 8080:localhost:8080 server`, poi apri <http://localhost:8080/console>. Guarda anche che il Monitor dica **Attivo**.

Al posto dei comandi di Docker che trovi qui e nella guida:

| Con Docker | Con Nomad |
| --- | --- |
| `docker compose exec litefunc litefunc …` | `nomad alloc exec -job litefunc litefunc …` |
| `docker compose logs litefunc` | `nomad alloc logs -stderr -job litefunc` |
| `docker compose up -d --wait --force-recreate`, per riavviare | `nomad job restart -yes litefunc` |
| `docker compose stop` | `nomad job stop litefunc`, poi aspetta come spiegato qui sotto |
| `docker compose start`, `docker compose up -d --wait` | `nomad job start litefunc` |

I dati sono in `/srv/litefunc/data`, o nella cartella che hai scelto, invece che in `data/`. Le librerie delle funzioni sono in `alloc/data`, una cartella che Nomad crea per il job sul disco del server. Un aggiornamento o un riavvio sullo stesso server le lascia dove sono. Dopo `nomad job stop`, o su un altro server, si installano di nuovo da sole alla prima chiamata di ogni funzione, che sarà più lenta e ha bisogno di Internet.

**Fermarlo**, per esempio per un backup o un ripristino. `nomad job stop` torna prima che il container sia finito: LiteFunc si è fermato quando `nomad job status litefunc`, sotto **Allocations**, dice `complete`. Possono volerci alcuni secondi, e `dead (stopped)`, che compare subito, non basta. Se poi `nomad job start` non trova più il job, usa `nomad job run litefunc.nomad.hcl`.

**Riavviarlo**, per esempio dopo aver cambiato un'impostazione del server. Serve `nomad job restart`: `nomad job run` di un job che non è cambiato non riavvia niente.

**Aggiornarlo.** Fai un backup, scrivi in `image` il numero della versione nuova e lancia `nomad job run litefunc.nomad.hcl`: la vecchia si ferma, poi parte la nuova. Se l'immagine la costruisci tu, dalle ogni volta un'etichetta nuova; quella di prima resta sul server: cancellala con `docker rmi` quando non ti serve più.

Se cambi il job, lascia queste cose come sono:

- **Una copia sola**, `count = 1`, e nessun `canary`. Dati e registro sono file: con due copie insieme ogni orario partirebbe due volte. Così un aggiornamento ferma la vecchia prima di avviare la nuova. Se una seconda parte lo stesso con quella cartella dei dati, si ferma dopo pochi secondi con `database is locked`.
- **Sempre lo stesso server**, quello con la cartella dei dati: lo dice `constraint`.
- **La porta solo su un indirizzo locale.** Da fuori si passa da un proxy con HTTPS sullo stesso server, come in [Da un altro computer](#da-un-altro-computer).
- **`security_opt`, `cap_drop` e `user`**, uguali a `compose.yaml`: senza le tre voci di `security_opt` le funzioni non sono isolate.
- **`init`**: senza, i processi finiti si accumulano a ogni chiamata.
- **`kill_timeout`** più lungo dei 5 secondi che LiteFunc lascia alle chiamate in corso.
- **`memory`** vale per tutto LiteFunc, funzioni comprese: deve bastare per quelle che girano insieme. All'inizio sono 4, ognuna con 512 MB se non hai cambiato le sue impostazioni. Se il server non ha tutta quella memoria libera il job non parte, e Nomad dice `Dimension "memory" exhausted`.

### Console

L'icona **Guida** (?), in basso a sinistra, spiega le basi passo per passo, comprese le altre icone. Nel menu a sinistra c'è in alto ciò che riguarda il progetto aperto; in basso, sotto **Server**, le pagine che valgono per tutti: Monitor, Token, Modelli, Impostazioni e manutenzione. Il menu si può ridurre a una colonna di icone; passando il mouse su un'icona se ne legge il nome.

- **Home** è la pagina che si apre per prima: per ogni progetto mostra i deployment in servizio, il contenuto e le chiamate con gli errori delle ultime 24 ore. Senza progetti dice da dove cominciare.
- **Prova** salva ed esegue la bozza, con il gruppo di variabili scelto accanto al test, che si salva insieme a lui: ciò che risponde a chi chiama non cambia.
- **Pubblica** crea una versione numerata di codice, file, impostazioni e librerie. Per usarla, va inclusa in un deployment.
- **Metti in servizio**, nella pagina di una funzione pubblicata o di una catena che non è in nessun deployment, la mette in uno che scegli o crei lì. Risponde solo dopo la conferma.
- **Metti in** *nome del deployment*, nell'elenco dei deployment che si apre in alto nella pagina di una funzione o di una catena, compare quando lì risponde ancora la versione di prima. Prepara una versione del deployment uguale a quella attiva, ma aggiornata, e apre la pagina per attivarla: fino alla conferma, per chi chiama non cambia nulla.
- **Nuova versione**, nella pagina di un deployment, ne prepara un'altra a partire da quella attiva. **Prova** la esegue con i test salvati. **Attiva** apre una pagina che dice che cosa cambia e che cosa controllare, per esempio gli indirizzi che smetteranno di rispondere e quelli che risponderanno a chiunque: la versione risponde solo dopo la conferma.
- **A orario**, nella scheda Impostazioni alla voce **Avvio**, fa partire una funzione da sola, a uno o più orari, ognuno con i suoi parametri. Si scelgono con una maschera semplice o con un'espressione cron.
- **Sospendi**, nella pagina di un deployment, ferma subito una funzione a orario, solo lì, finché non premi **Riprendi**. Intanto un avviso compare nella Home e nelle pagine del progetto, del deployment e della funzione.
- **Riprova**, nella scheda Impostazioni alla voce **Se fallisce**, esegue di nuovo la funzione dopo un errore: quante volte e con quali attese lo scegli tu.
- **Chi può chiamarla**, nella scheda Impostazioni, decide se la funzione risponde solo a chi ha un token o a chiunque. Accanto al nome, un mondo ricorda quali funzioni e catene sono pubbliche, una chiave quali chiedono un token.
- **Porta in bozza**, nella scheda Versioni di una funzione, copia una versione nella bozza senza pubblicare nulla. La bozza di prima finisce **Da parte**, da dove si può riprendere; si può metterne da parte una copia anche a mano.
- Le **variabili** di un gruppo si scrivono nella scheda **Elenco**, con nome, valore e una descrizione facoltativa. Il lucchetto segna quelle sensibili: il loro valore resta nascosto finché non si chiede di vederlo, gli altri si vedono subito. La scheda **Testo** mostra lo stesso gruppo come file `.env`, per incollarne uno intero, e se ci sono valori sensibili lo fa solo a richiesta; la descrizione è il commento dopo il valore, `NOME=valore # descrizione`, e `# [secret] descrizione` segna una variabile sensibile. Il segno riguarda solo lo schermo: il valore resta in chiaro nel file del gruppo, e una funzione può scriverlo nel log. Un valore che contiene uno spazio seguito da `#` va tra virgolette; dall'elenco le mette la console. La pagina dice quali deployment e quali test usano il gruppo.
- **Duplica**, in **Altro**, copia una funzione (bozza e test, senza versioni) o una catena con un altro nome.
- **Elimina** cancella per sempre ciò che è aperto; per una funzione o una catena è in **Altro**. Ciò che è in uso non si può eliminare: una funzione usata da una catena o da un deployment, un gruppo di variabili usato da un deployment, un progetto che ha dei deployment. Le chiamate già registrate restano fino a 30 giorni, o quanto hai scelto, anche se crei un'altra funzione con lo stesso nome.
- I **tag**, facoltativi, si scrivono nella scheda Impostazioni e filtrano la lista delle funzioni. Valgono appena salvati, senza pubblicare.
- **Dashboard** mostra chiamate, errori e durate delle ultime 24 ore o degli ultimi 7 o 30 giorni, per le funzioni e le catene del progetto in ogni deployment. Non contiene le chiamate rifiutate prima di partire, per esempio per un metodo non ammesso. Ogni nuovo tentativo dopo un errore conta come una chiamata.
- **Monitor** mostra CPU e memoria usate dal container nell'ultima ora, funzioni comprese, lo spazio su disco e se l'isolamento delle funzioni è attivo. I grafici ripartono a ogni riavvio; senza Docker non ci sono, e le funzioni non sono isolate.
- **Token** elenca i token, con i permessi e la scadenza, ne crea di nuovi e li revoca.
- **Modelli** elenca le funzioni già pronte da cui partire: otto di LiteFunc, per esempio per mandare un'email, ricevere un webhook, controllare un sito a orario o leggere un CSV, e le tue. **Salva come modello**, in **Altro** nella pagina di una funzione, ne aggiunge una, senza versioni né valori delle variabili. Solo la console, o un token di gestione, aggiunge ed elimina i modelli; chi può creare funzioni li può usare e leggere.
- **Impostazioni e manutenzione** riguarda tutto il server: nome, lingua dei messaggi, quante chiamate insieme e in coda (all'inizio 4 e 20), per quanto conservare il log (30 giorni, 90 o un anno) e la password. Da lì si sospendono tutti gli orari insieme e si eliminano le librerie che nessuna funzione usa più. Vale subito, senza riavvio.
- La scheda **Log** mostra per ogni chiamata il numero, la durata, il tempo di CPU e il picco di memoria. Con **Solo errori** cerca gli ultimi 100 errori in tutto il registro. Il picco è quello del processo più grande, non la somma; per una catena è quello del passo più pesante, mentre la CPU è la somma dei passi. Un trattino indica un valore sconosciuto: chiamate precedenti a questa novità, o processi terminati di colpo.
- Le bozze sono file normali: si possono modificare anche con un altro editor. Se un file cambia mentre è aperto nella console con modifiche non salvate, un avviso chiede quale copia tenere.
- `Ctrl`/`Cmd`+`S` salva, `Ctrl`/`Cmd`+`Invio` prova.
- La lingua è quella del browser, se è italiano o inglese; si cambia dal menu in basso a sinistra.

Dal terminale si pubblica con `docker compose exec litefunc litefunc publish <progetto>/<funzione>`. I deployment si creano e si attivano dalla console, oppure da uno script con un token.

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
  templates/<nome>/        i tuoi modelli: draft/, tests/ e info.json con la descrizione
  tokens.json              nomi, permessi e impronte dei token
  schedules.json           ultimo controllo degli orari ed esecuzioni in corso
  settings.json            impostazioni del server cambiate dalla console
```

I nomi usano lettere minuscole, cifre e trattini. Per i deployment `api`, `console` e `health` sono riservati. Git tiene bozze, test, catene e modelli; variabili, versioni, deployment e token restano solo su questo computer: per conservarli fai un backup della cartella `data/`. I passi, anche per ripristinarlo, sono nella guida, alla voce **Fare un backup**.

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

Tre voci sono facoltative:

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
```

- Un'espressione cron ha cinque campi: minuto, ora, giorno del mese, mese, giorno della settimana (0 o 7 è domenica). Scrivila tra virgolette: senza, un asterisco iniziale ha un altro significato in YAML. Se sono indicati sia il giorno del mese sia quello della settimana, basta che ne valga uno.
- I parametri arrivano in `event.params`, sempre come testo. Fanno parte della funzione e finiscono in Git: le password vanno nel gruppo di variabili.
- Una funzione a orario non risponde al suo indirizzo, neanche con `public: true`, ma si può usare in una catena. Le catene non partono a orario.
- Si riprova dopo un'eccezione, il tempo scaduto o un processo interrotto; non dopo `InvalidData`, `Failure` con un codice da 400 a 499 o una `Response` con un codice d'errore. Ogni tentativo ricomincia da capo, con la richiesta com'era all'inizio, e ripete anche ciò che era già riuscito. Chi chiama aspetta l'esito dell'ultimo.

Ogni funzione gira in un piccolo container tutto suo, creato dentro quello di LiteFunc. Vede solo il suo codice, le sue librerie, le sue variabili e i file della chiamata: non gli altri progetti, e nemmeno le altre funzioni del suo progetto. Come funziona, e come sapere se è attivo, è nella guida, alla voce **Isolamento delle funzioni**.

Si scrive solo nei file temporanei (`tempfile`), che vengono cancellati a fine chiamata: accanto al codice l'errore è «Read-only file system». Non c'è una cartella per conservare dati tra una chiamata e l'altra. Thread e processi ancora attivi quando `handler` restituisce il risultato vengono chiusi: se il loro lavoro serve, va atteso prima.

### Librerie

In `requirements.txt`, una riga per libreria. Per **Prova** va bene anche solo il nome; per pubblicare serve la versione esatta, per esempio `requests==2.32.5`. Se manca, la pubblicazione viene rifiutata e l'errore suggerisce la riga da scrivere. Non si pubblicano nemmeno `-r`, `-e`, percorsi e indirizzi.

Insieme alla versione si conserva l'elenco completo, con le librerie che quelle portano con sé: se l'ambiente viene ricreato, si reinstallano le stesse. Nello stesso deployment due funzioni possono usare versioni diverse di una libreria.

Ogni progetto scarica e conserva le proprie librerie: due progetti che usano pandas lo tengono due volte. Si installano in un container come quello delle funzioni, che vede solo la cartella della funzione e le librerie di quel progetto. Per questo:

- Una libreria tua va messa nella bozza come file già pronto (`.whl`), per esempio in una cartella `wheels`, con le righe `--find-links wheels` e `mialibreria==1.0`. Come cartella di sorgenti di solito non si installa, perché lì si può solo leggere.
- Un archivio di librerie privato si indica con le variabili di `uv` date al servizio, per esempio `UV_INDEX`, in `environment` di `compose.yaml` o in `env` del job di Nomad. `~/.netrc` e le impostazioni personali di `uv` non vengono lette, e `UV_CACHE_DIR` non ha effetto. Un file indicato da una variabile `UV_…` o da `SSL_CERT_FILE` si vede solo se è sotto `/etc` o `/usr` del container.
- Attenzione: ciò che scrivi in quelle variabili, e sotto `/etc`, lo può leggere chi scrive funzioni, in ogni progetto. Se serve una password, usane una che permetta solo di scaricare.

### Catene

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

### Zip

Per spostare una funzione su un'altra istanza, aprila, premi **Altro** e poi **Scarica zip**; nell'altra console premi **Carica zip**. Arriva nel progetto aperto. Lo zip contiene la bozza salvata, i test e l'ultima versione pubblicata, da includere poi in un deployment. Le librerie non sono nello zip: si installano alla prima chiamata, e lì serve Internet. Le variabili non ci sono mai: appartengono al progetto. Allo scarico si può scegliere di aggiungere i log di esecuzione, in `logs/calls.csv`, e lo storico delle versioni: servono per l'analisi e non vengono mai ricaricati.

Per preparare uno zip a mano, parti da **Scarica il modello** nella finestra di caricamento: serve una cartella per funzione, disposta come in `data/projects/<progetto>/functions/`. Prima di caricare, la console mostra che cosa succederà. Ciò che esiste già non viene toccato. Limiti: 50 MB lo zip; 200 MB e 5000 file una volta estratto, esclusi log e versioni precedenti.

Uno zip contiene codice che verrà eseguito: carica solo quelli di cui ti fidi.

### Aggiornamenti

Fai un backup, come dice la guida alla voce [Fare un backup](http://localhost:8080/console/guide/it.html#backup). Poi, nella cartella di LiteFunc:

```bash
git pull &&
  docker compose pull &&
  docker compose up -d --wait
```

`git pull` aggiorna anche `compose.yaml`, che a volte cambia insieme all'immagine. Se qualcosa non si scarica, gli altri comandi non partono e la versione di prima resta accesa. Se hai modificato il codice o il `Dockerfile`, al posto di `docker compose pull` usa `docker compose build --pull`. Con Nomad vedi [Con Nomad](#con-nomad).

Per restare su una versione precisa, in `compose.yaml` scrivi il suo numero al posto di `latest`. L'elenco è nella [pagina delle immagini](https://github.com/giangi74/litefunc/pkgs/container/litefunc).

#### Se arrivi da una versione senza isolamento delle funzioni

Finora una funzione poteva scrivere ovunque nei dati di LiteFunc, e leggere quelli degli altri progetti. Ora no. I primi quattro passi si fanno con la versione di prima ancora accesa:

1. Fai un backup, come prima di ogni aggiornamento: i passi sono nella guida, alla voce [Fare un backup](http://localhost:8080/console/guide/it.html#backup).
2. Cerca le funzioni che scrivono accanto al proprio codice, o in altre cartelle di LiteFunc: dopo l'aggiornamento riceveranno un errore, «Read-only file system» oppure «No such file or directory». Questo comando elenca ciò che quelle pubblicate hanno già scritto accanto al codice:

   ```bash
   docker compose exec litefunc find /data/projects -path '*/versions/*/*' -type f -perm -u+w
   ```

   - I file di appoggio, che servono solo durante la chiamata, vanno scritti con `tempfile`.
   - I dati che devono restare da una chiamata all'altra, come un contatore, un CSV o un piccolo database SQLite, vanno altrove, per esempio in un database. Con `tempfile` la funzione non darebbe errore, ma li perderebbe alla fine di ogni chiamata.

   Ciò che una funzione ha già scritto è nella cartella della sua versione pubblicata, `data/projects/<progetto>/functions/<funzione>/versions/<numero>/`. Pubblicare copia la bozza, non quella cartella: porta i dati nel posto nuovo prima di mettere in servizio la funzione cambiata.

   Cerca anche le funzioni che leggono fuori dalla propria cartella. Non troveranno più:

   - codice o dati presi da `/data`, per esempio dalla cartella di un'altra funzione: mettine una copia nella bozza di ognuna;
   - una cartella del server che hai aggiunto ai `volumes` di `compose.yaml`: spostala sotto `/usr` del container, per esempio in `/usr/share/listini`. Le funzioni di ogni progetto la possono leggere, ma non scriverci;
   - programmi che hai aggiunto all'immagine fuori da `/usr`, per esempio in `/opt`: installali sotto `/usr`.
3. Cerca i collegamenti: `find data -type l`. Cancella quelli che non hai messo tu. Pubblicando si copia ciò a cui un collegamento porta, quindi uno lasciato da una funzione potrebbe mettere le variabili di un altro progetto dentro una versione pubblicata. Al posto dei tuoi verso file esterni metti una copia del file: nella bozza una funzione non li legge più.
4. Pubblica di nuovo le funzioni che hai cambiato e mettile in servizio, con una nuova versione dei deployment che le usano. Finché non lo fai risponde la versione pubblicata prima, che dopo l'aggiornamento darebbe errore. Solo quelle che ora cercano qualcosa sotto `/usr` vanno messe in servizio dopo il passo 6.
5. Scarica il codice della versione nuova nella cartella di LiteFunc, per esempio con `git pull`. Se avevi modificato `compose.yaml` o `Dockerfile`, riporta le modifiche in quelli nuovi, con le cartelle e i programmi per le funzioni sotto `/usr`. In `compose.yaml` `security_opt` ha tre voci, che servono tutte.

   Se avviavi LiteFunc con `LITEFUNC_UID=… LITEFUNC_GID=…` davanti al comando, scrivi quei numeri in `.env`, come in [Avvio](#avvio). Senza, il passo 6 lo avvia come utente 1000: se quell'utente non può scrivere nei tuoi dati, LiteFunc si ferma con `unable to open database file`. Se i numeri erano 0, cioè root, non scriverli: nel passo 6 aggiungi `sudo chown -R 1000:1000 data &&` prima di `docker compose up`.
6. Scarica l'immagine nuova, svuota il volume delle librerie, perché finora ogni funzione poteva scriverci, e avvia:

   ```bash
   docker compose pull &&
     docker compose rm --stop --force &&
     docker volume rm --force litefunc_environments &&
     docker compose up -d --wait
   ```

   Se l'immagine non si scarica, gli altri comandi non partono e la versione di prima resta accesa. Se hai modificato il `Dockerfile`, al posto di `docker compose pull` usa `docker compose build --pull`.
7. Guarda il **Monitor**: l'isolamento deve essere **Attivo**.

Le librerie si installano di nuovo da sole alla prima chiamata di ogni funzione, che sarà più lenta e ha bisogno di Internet. Se non svuoti il volume, quelle di prima restano sul disco senza servire a niente, finché non premi **Elimina le librerie non usate**.

#### Se arrivi da una versione senza token

**Dopo l'aggiornamento i deployment che hai già rispondono 401 a chi chiama senza token**, anche da `localhost`. Per ognuno scegli:

- crea un token con `call` su quel deployment e fallo mandare a chi chiama, nell'intestazione `X-LiteFunc-Token`;
- oppure, se deve rispondere a chiunque, rendi pubblica la funzione o la catena e mettila in servizio con una nuova versione del deployment. Le scelte iniziali sono quelle di adesso, quindi vanno cambiate: per una funzione, che prima va pubblicata, scegli la versione appena nata; per una catena scegli **attuale del progetto**. Poi attiva la nuova versione.

Le funzioni a orario continuano a partire, e la console si apre con la stessa password.

#### Se hai dati di una versione senza progetti

`data/functions` e `data/chains` non vengono più letti: all'avvio il terminale lo ricorda. Nulla viene cancellato né spostato da solo. A servizio fermo, dopo aver copiato `data/` altrove:

1. crea `data/projects/<progetto>/` e spostaci dentro le cartelle `functions` e `chains`;
2. copia il contenuto di ogni `variables.env` in un gruppo, cioè in `data/projects/<progetto>/variables/<gruppo>.env`, poi cancella i `variables.env` e i file `active` rimasti nelle funzioni;
3. riavvia, crea un deployment con le versioni che vuoi e attivalo;
4. aggiorna chi chiama: gli indirizzi `/<funzione>` e `/chains/<nome>` non rispondono più.

Le versioni pubblicate allora non hanno l'elenco completo delle librerie: se `requirements.txt` non dice la versione esatta, quando l'ambiente viene ricreato può arrivarne una più recente. Per fissarle, pubblica di nuovo.

Si caricano ancora anche gli zip di allora. Le loro variabili non vengono caricate; l'anteprima ne elenca i nomi.

### Limiti da conoscere

- L'isolamento separa i file e i segreti dei progetti, ma non basta per eseguire codice di sconosciuti: un difetto di Linux o di `bubblewrap`, il programma che crea i container delle funzioni, lo aggira. Per crearli, inoltre, `compose.yaml` allenta due protezioni di Docker: quali, e che cosa resta, è nella guida. Se il Monitor dice **Non attivo**, una funzione arriva a tutto: ai segreti di tutti i progetti, e a crearsi un token che può fare tutto.
- Una libreria che esegue del codice mentre si installa può cambiare le librerie di tutto il suo progetto, anche quelle delle versioni pubblicate.
- Una funzione vede i nomi dei progetti e delle funzioni in esecuzione, e i programmi che avviano con tutto ciò che è scritto nel comando. Una password scritta lì, per esempio `mysqldump -pPASSWORD`, si legge da ogni progetto, anche se la prendi da una variabile. Il programma deve leggerla da sé, da una variabile d'ambiente o da un file temporaneo.
- Dentro una funzione `psutil.Process()` e `/proc/<os.getpid()>` danno errore o leggono un altro processo; `/proc/self` funziona. I programmi a 32 bit non partono.
- Una risposta non può superare la memoria della funzione, e mai 512 MB; un messaggio d'errore, 8 MB.
- Se `data/` è su un altro disco, collegalo prima di eliminare le librerie non usate: se al suo posto c'è una cartella vuota si eliminano anche quelle in uso, e si installano di nuovo alla prima chiamata.
- `live` e `prova` nello stesso progetto condividono bozze e gruppi di variabili, e chi ha `deploy` su uno solo dei due legge comunque tutto il progetto, compresi i log dell'altro. Per tenerli separati del tutto servono due progetti.
- `read` mostra log e test salvati: se una funzione scrive un segreto nel log, si legge. Mostra anche ciò che si è pubblicato attraverso un collegamento messo a mano nella bozza verso un file esterno, perché pubblicare ne copia il contenuto. Gli zip con dei collegamenti sono rifiutati.
- I permessi seguono il nome del progetto: se lo elimini e ne crei un altro uguale, i token di prima valgono anche per quello. Lo stesso vale per le librerie, che restano sul disco finché non premi **Elimina le librerie non usate**. Se hai eliminato il progetto per una libreria dannosa, dai a quello nuovo un altro nome: il pulsante lascia le librerie installate nell'ultima ora, e una dannosa può cambiare la propria data per restare.
- Non resta traccia di quale token ha fatto che cosa.
- Prima di tornare a una versione precedente di LiteFunc revoca i token con `monitor`: quella considera rovinato l'intero file dei token, e non funziona più nessuno. Poi, a servizio fermo, cancella `data/schedules.json`: altrimenti, quando passi di nuovo a una versione recente, le partenze a orario avvenute nel frattempo risultano perse. Le versioni fino alla 0.6.5 non leggono `data/settings.json`: cancellano subito dal log le chiamate più vecchie di 30 giorni e fanno partire gli orari che avevi sospeso tutti insieme. Se torni a una versione senza isolamento delle funzioni, rimetti anche il suo `compose.yaml`: quella non applica da sé il filtro di Docker, e con le voci di `security_opt` di adesso resterebbe senza.
- Chi ruba un token di gestione ha tutta la console: per questo è meglio che scada.
- Finché nessuno sceglie la password può farlo chiunque arrivi a `localhost` sul server, e anche una funzione: sceglila subito, anche se poi entri con un token. Sceglila lunga, perché una funzione può provare a indovinarla e i tentativi non hanno un limite.
- Una funzione pubblica può essere chiamata da chiunque quante volte vuole, e usa gli stessi posti e la stessa coda delle altre, orari compresi: può rallentare tutto. Un limite alle richieste si mette nel proxy.
- Rete, CPU, memoria, disco, posti per le chiamate e coda sono in comune: una funzione, o un deployment molto carico, può rallentare tutti gli altri o riempire il disco.
- Le funzioni a orario usano gli stessi posti delle chiamate: molte nello stesso minuto fanno aspettare chi chiama. Nessuna viene rifiutata perché il servizio è occupato.
- Se il servizio è spento all'ora di una partenza, quella partenza non si recupera, ma quando riparte il log lo dice. Se la precedente dello stesso orario è ancora in corso, si salta e il log lo dice.
- Le chiamate che aspettano un nuovo tentativo lasciano il posto alle altre, e non c'è un limite a quante possono aspettare.
- Quando il servizio si ferma, le chiamate in corso hanno 5 secondi per finire; poi si interrompono, e i tentativi che mancano non si fanno. Se era in corso una funzione a orario, il log dice che è stata interrotta.
- Una funzione a orario presente in due deployment attivi, o su due istanze, parte in ognuno: per fermarne uno c'è **Sospendi**.
- Cambiare un valore in un gruppo di variabili cambia subito i deployment che lo usano, e dalla console non si torna al valore di prima.
- Gli aggiornamenti di sicurezza delle librerie non arrivano da soli: bisogna pubblicare di nuovo la funzione e aggiornare il deployment.
- La versione di Python e i programmi di sistema sono quelli del container, uguali per tutti: un'immagine nuova può cambiarli anche per i deployment esistenti.
- LiteFunc non controlla che davanti ci sia HTTPS, né che il proxy segua la regola indicata in [Da un altro computer](#da-un-altro-computer).
- Senza token le API rispondono solo da `localhost`, a chi è entrato con la password, e rifiutano le richieste che partono da altre pagine web, comprese quelle su altre porte di `localhost`. Le funzioni pubbliche invece si possono chiamare da qualsiasi pagina, con un collegamento o un modulo; lo script di un sito con un altro indirizzo, di norma, non può leggerne la risposta.
- Le pagine HTML prodotte dalle funzioni sono limitate con `Content-Security-Policy: sandbox`, perché da `localhost` condividono l'indirizzo con la console: i loro script non possono usarla. Una funzione che serve un'applicazione web completa può indicare la propria `Content-Security-Policy`, ma allora, aperta da `localhost`, i suoi script possono usare la console a nome di chi è entrato. Da fuori no, se le funzioni hanno un nome tutto loro.
- Il limite di memoria vale per ogni processo, non per la somma dei processi figli, e solo su Linux (quindi sempre nel container).
- Il registro (`data/calls.db`) conserva 30 giorni di esiti, consumi e log, o di più se lo scegli. Non contiene richieste e risposte, salvo ciò che la funzione stessa scrive nel log o in un messaggio d'errore. Le richieste di esempio salvate dalla console restano invece in `tests/`, file compresi.

### Lingue

I testi della console e i messaggi d'errore sono in `src/litefunc/static/locales/`, un file per lingua. Per aggiungerne una, copia `en.json` con il codice della nuova lingua in minuscolo (per esempio `fr.json` o `pt-br.json`), traduci i valori lasciando invariati i segnaposto come `{name}` e lancia `uv run pytest tests/test_i18n.py`, che segnala testi mancanti o errati. La guida resta in inglese finché non traduci anche `static/guide/en.html` e `module-en.html` in due nuovi file (per esempio `fr.html` e `module-fr.html`) e indichi il primo in `guide.file`. Con Docker, ricostruisci poi l'immagine con il comando di avvio.

Le chiamate dirette alle funzioni ricevono gli errori nella lingua indicata da `Accept-Language`; senza, in italiano. Il terminale segue `LANG`. I messaggi scritti dentro una funzione restano come sono.

### Sviluppo

```bash
uv run pytest                                                                                # sul computer
docker build --target test -t litefunc-test .
docker run --rm --init --cap-drop ALL --security-opt no-new-privileges:true --security-opt seccomp=unconfined \
  --security-opt apparmor=unconfined litefunc-test    # come in produzione
```

Le opzioni sono quelle di `compose.yaml`: senza, i test dell'isolamento falliscono. Sul computer invece si saltano, perché fuori dal container le funzioni non sono isolate.

Per usare la console senza Docker serve l'editor Monaco, che l'immagine Docker scarica da sola:

```bash
mkdir -p src/litefunc/static/monaco
curl -fsSL https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.58.0.tgz | tar xz -C src/litefunc/static/monaco --strip-components=1 package/min package/LICENSE package/ThirdPartyNotices.txt
uv run litefunc serve
```

Con l'editor e Google Chrome installati, `uv run pytest` prova la console anche in un browser vero; altrimenti salta quei test.

#### L'elenco di Docker

`docker/seccomp.json` è l'elenco di ciò che Docker permette a un container di chiedere a Linux. LiteFunc lo applica da sé, e ogni tanto va riallineato a quello di Docker:

1. Sostituiscilo con l'ultimo `seccomp/default.json` di [github.com/moby/profiles](https://github.com/moby/profiles), senza modifiche.
2. Scrivi il numero del commit da cui viene all'inizio di `docker/filters.py`.
3. Confronta le due versioni del file. La costruzione dell'immagine si ferma se trova un'azione, un confronto, un processore o una chiamata che non conosce, ma non davanti a un nuovo tipo di condizione.
4. Ricostruisci l'immagine con `docker build --progress=plain --target test -t litefunc-test .`: tra i messaggi c'è di quante istruzioni è fatto ogni filtro, che senza `--progress=plain` non si vede. Poi lancia i test nel container.

#### Versione

La versione, in fondo al menu della console, sta solo in `pyproject.toml`. Prima della 1.0:

- cresce il secondo numero (0.3 → 0.4) quando arriva una novità o cambia qualcosa di esistente: `uv version --bump minor`;
- cresce il terzo (0.3.0 → 0.3.1) per sole correzioni: `uv version --bump patch`.

Dopo il commit, un tag con lo stesso numero pubblica l'immagine:

```bash
git tag -a v0.10.0 -m "LiteFunc 0.10.0"
git push origin main v0.10.0
```

GitHub lancia i test nel container, su Intel/AMD e su ARM, e solo se passano tutti mette l'immagine in `ghcr.io/giangi74/litefunc`, con il numero e come `latest`. I test nel browser restano da fare sul computer. Per provare senza pubblicare, nella pagina **Actions** di GitHub scegli **Image** e premi **Run workflow**. Il lavoro è descritto in `.github/workflows/image.yml`.

La 1.0 arriverà quando `event`, `context`, `function.yaml` e il formato degli zip saranno stabili: da lì, cresce il primo numero ogni volta che una funzione già scritta potrebbe smettere di andare. Questo numero non c'entra con le versioni delle funzioni pubblicate.

### Licenza

LiteFunc ha la licenza [MIT](LICENSE). Fa eccezione `docker/seccomp.json`, che viene da [moby/profiles](https://github.com/moby/profiles) e ha la licenza [Apache 2.0](docker/LICENSE.seccomp).

## English

Lightweight Python functions on your own server, or on your own computer. Each function is a folder with Python code; the engine runs it in a separate process for every HTTP call, or at the times you choose. A web console lets you write, try and publish functions, gathered in projects. A deployment decides which versions answer, and you can go back at any time. A function answers whoever has a token, or anyone if you declare it public. The console and the error messages are in Italian and English.

### Getting started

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

The first time, Docker downloads the ready-made image, for Intel, AMD and ARM processors. If you changed the code, add `--build`: the image is built from this folder.

Open <http://localhost:8080/console> and choose the password. You change it in the **Settings and maintenance** page; if you have forgotten it, delete `data/console.json` and reload the page.

Then open **Monitor**: under **Function isolation** it must say **Active**. It means that each function sees only its own files, and not the secrets of the other projects. On Ubuntu, from version 23.10, a setting of the server is needed first. Which one, and what to do in the other cases, is in the guide, under **Function isolation**.

The password works only from the computer where LiteFunc runs. Everything else needs tokens, that is keys with permissions and an expiry. The first one can be created from the terminal:

```bash
docker compose exec litefunc litefunc token create laptop
```

This creates a management token, which can do everything and lasts 90 days. The secret, which starts with `lf_`, is shown only now: copy it. You can run the command again whenever you like, for example if you lost the last token.

Run it exactly like this: `docker compose exec` uses the user of the service. If another user creates it, for example root, the service cannot read the file of the tokens, and wherever a token is needed whoever sends it gets 500 until `data/tokens.json` and `data/tokens.lock` belong to the right user again.

### The first call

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

### How it works

| What | What it is for |
| --- | --- |
| **Project** | Holds functions, chains and groups of variables. Two projects can have functions with the same name |
| **Function** | Answers an HTTP call or starts on a schedule. It has a draft, which you edit and run, and numbered versions that never change |
| **Chain** | Runs several functions in a row. It has no versions |
| **Group of variables** | Passwords and settings, outside the code |
| **Deployment** | A list of exact versions. It answers at `/<deployment>/<function or chain>` and starts the scheduled functions; the name is unique among all the projects |
| **Token** | The key of a program, or of somebody arriving from another computer: it says what it can do, where and until when |

Publishing a function, or editing a chain, does not change what callers get. For that you create a new version of the deployment, which starts with the choices of the active one: you try it while the earlier one still answers, then you activate it. The versions of a deployment never change either, and to go back you just activate an earlier one.

A deployment keeps the version numbers of the functions and a copy of the text of the chains, not of the code: this is why a function in use cannot be deleted. Of the variables it keeps only the name of the group, which can still be edited: a new value applies from the next call, for the versions already created too. Before saving, the console warns you and says which deployments change.

Every response has the header `x-call-id`, the number of the call. Whoever sends a token with `call` also gets `x-version` and `x-deployment`, for example `demo/0002`.

### Tokens and public functions

You create and revoke a token in the **Tokens** page of the console, and send it in the `X-LiteFunc-Token` header. It can have six permissions:

| Permission | What it allows | Is it a real limit? |
| --- | --- | --- |
| `call` | Calling the functions and the chains in service | Yes |
| `read` | Reading code, tests, versions, deployments, logs and statistics; never the values of the variables | Yes |
| `deploy` | Publishing the draft that is already there; creating, trying and activating versions of the deployments | Yes, but it runs code written by others with the variables of the deployment: if that code returns them or writes them to the log, they can be read |
| `secrets` | Reading and changing the groups of variables | Yes, if function isolation is active. Whoever changes the variables can make commands run, but only inside that project |
| `write` | Changing, trying and deleting functions, chains and tests; uploading zips; deleting deployments | Yes, if function isolation is active. Whoever writes the code can run it, and so also reads the variables of that project |
| `monitor` | Reading the state of LiteFunc for a monitoring system, and nothing else | Yes. Whoever has it sees the names of projects, deployments, functions and chains |

- If the Monitor says that the isolation is **not** active, `secrets` and `write` lead to everything, even if given on a single project. If it is active there are still some ways out of the project: they are in [Known limits](#known-limits).
- Each permission applies to all the projects, to a single one or, for `call` and `deploy`, to a single deployment: `shop/live` and not `shop/prova`. `monitor` applies only to all the projects.
- `deploy`, `secrets` and `write` include `read` on the project. None includes `call`. Whoever has `read` on all the projects can already read the state, even without `monitor`.
- The secret is shown only once. `data/tokens.json` holds only its hash, from which the secret cannot be worked out.
- Revoking applies from the next request. To revoke them all together, delete `data/tokens.json`. Changing the password does not revoke the tokens.

**Public functions.** Without a token a function answers 401, even from the computer where it runs. To let it answer anyone choose **Anyone** in the Settings tab, under **Who can call it**, or write `public: true` in `function.yaml` or in the file of the chain. It is part of the version: it applies after you publish and activate.

**Errors.** Whoever sends a token with `call` sees everything: exception, file, line and step of the chain. The others get a generic message and the number of the call, to find it again in the Log tab. The messages written with `InvalidData` and `Failure`, and those of `event.param`, `event.json` and `event.file`, reach anyone instead.

With a token you can also control all of LiteFunc from a script, for example to release changes: the addresses and an example are in the guide, under **Control LiteFunc from a program**.

**Zabbix.** LiteFunc can be watched with Zabbix 8.0: it warns if LiteFunc is off, if a function fails or does not start on schedule, or if the disk fills up. The template to import and the steps are in the guide, under **Connect Zabbix**.

### From another computer

`compose.yaml` opens port 8080 only on the computer where LiteFunc runs. To get there from outside you need a proxy, that is a program on the same server that receives the requests from the Internet, takes care of HTTPS and passes them to LiteFunc. This is the configuration for [Caddy](https://caddyserver.com), which gets the certificates by itself, tried with version 2.11:

```caddyfile
{
	log {
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
}

litefunc.example.com {
	@console path /console /console/* /api/languages
	@token {
		path /api/*
		header X-LiteFunc-Token *
	}
	handle @console {
		reverse_proxy localhost:8080
	}
	handle @token {
		reverse_proxy localhost:8080
	}
	respond 404
}

functions.example.com {
	@reserved path / /api /api/* /console /console/* /health
	respond @reserved 404
	reverse_proxy localhost:8080
}
```

1. Choose two names and make them point to the server: one for the console and the API, one for the functions. With only one, a page produced by a function would have the same address as the console and, if the function sets a `Content-Security-Policy` of its own, could take its token.
2. Put the configuration in the `Caddyfile`, with your names in place of `litefunc.example.com` and `functions.example.com`, and reload Caddy. Ports 80 and 443 of the server must be open.
3. Start LiteFunc with `LITEFUNC_FUNCTIONS_URL=https://functions.example.com`, on the same line as the start command or in the `.env` file next to `compose.yaml`. It is optional: it only says which address the console shows and copies for the functions, not who can call them. You can also write it later, in **Settings and maintenance**.
4. Open `https://litefunc.example.com/console`. Instead of the password it asks for a management token, such as the one created at the start. The page remembers it until you close the tab; **Log out** forgets it, but does not revoke it.

**The rule not to remove** is `header X-LiteFunc-Token *`: the API is reached only with a token. Without it, anyone from outside could choose the password in your place, or try passwords without limits. In this configuration the names of the sites also stop whoever pretends to be on the server by writing `Host: localhost`, because Caddy answers only to those.

**With another proxy** the names are not enough: Apache and nginx normally pass `Host: localhost:8080` to LiteFunc, and every request from outside seems to start from the server. Put the same rule in the site of the console and, in that of the functions, refuse `/api` and `/console` as `@reserved` does. Then check that the logs do not contain that header.

**The tokens in the logs of Caddy.** The first block keeps them out. Without it Caddy writes them in clear: at every request if you turn on `log`, and also by itself when LiteFunc does not answer. The block must be at the beginning, and there can be only one: if your `Caddyfile` already has one, add the `log` part there, or only `format filter` if there is a `log` already.

That block, though, does not apply to a site that has a `log` with settings of its own, for example to write to a file. There the filter must be repeated:

```
	log {
		output file /var/log/caddy/litefunc.log
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
```

#### A name for each function

Normally a function is called with the name of the deployment and its own, as in `https://functions.example.com/demo/hello`. To give it a name all of its own, such as `https://hello.example.com/`, add a site to the proxy: nothing changes in LiteFunc. The name can be different from that of the function, and must point to the server: in the DNS one `*.example.com` record covers them all.

With **Caddy**:

```caddyfile
hello.example.com {
	rewrite * /demo/hello{path}
	reverse_proxy localhost:8080
}
```

If each name is that of its function, one block is enough for all of them: list the names in the first line, separated by commas, and write `rewrite * /demo/{labels.2}{path}`. `{labels.2}` is the third word from the right, here `hello`: with a longer domain, such as `hello.shop.example.com`, it becomes `{labels.3}`.

With **nginx**:

```nginx
server {
	listen 443 ssl;
	server_name hello.example.com;
	ssl_certificate /etc/letsencrypt/live/hello.example.com/fullchain.pem;
	ssl_certificate_key /etc/letsencrypt/live/hello.example.com/privkey.pem;
	client_max_body_size 20m;

	location / {
		proxy_pass http://127.0.0.1:8080/demo/hello/;
		proxy_set_header Host $host;
	}
}
```

With **Apache**, which must have the modules `ssl`, `proxy` and `proxy_http`:

```apache
<VirtualHost *:443>
	ServerName hello.example.com
	SSLEngine on
	SSLCertificateFile /etc/letsencrypt/live/hello.example.com/fullchain.pem
	SSLCertificateKeyFile /etc/letsencrypt/live/hello.example.com/privkey.pem

	ProxyPreserveHost On
	ProxyPass / http://127.0.0.1:8080/demo/hello/
</VirtualHost>
```

With nginx and Apache the slash after `hello`, at the end of the address, is needed. The certificates are obtained separately, for example with [Certbot](https://certbot.eff.org); Caddy, instead, does it by itself.

- **The path.** `https://hello.example.com/2026` gets to the function with `event.path` equal to `/2026`. With the name alone it is `/`, and not empty.
- **Tokens, console and API.** A protected function still asks for the token. These names lead only to that function, never to the console or the API: the `@reserved` rule is not needed here.
- **Chains** accept nothing after the name, not even a slash. With Caddy write `rewrite * /demo/chain-name`. With nginx write `location = /` and remove the slash at the end of `proxy_pass`. With Apache, in place of `ProxyPass`, put `ProxyPassMatch "^/()$" "http://127.0.0.1:8080/demo/chain-name$1"`: without the empty parentheses and `$1` Apache adds the slash.
- **The names it does not know.** Caddy answers only to the names listed. nginx and Apache give the others to the first site they find, which can be that of a function: if you want to refuse them, put before it one that passes nothing to LiteFunc. With nginx `server { listen 443 ssl default_server; ssl_reject_handshake on; }` is enough.
- **The limits of nginx.** Without `client_max_body_size` it refuses requests above 1 MB: `20m` is the initial limit of a function, raise it if its `max_request` is higher. It waits 60 seconds for an answer: for a slower function add `proxy_read_timeout`. With Apache the wait is changed with `ProxyTimeout`.
- **The long address** goes on working, and is the one that the console shows and copies.

### With Nomad

[Nomad](https://developer.hashicorp.com/nomad) starts containers on one or more servers. `litefunc.nomad.hcl` is an example job, which does what `compose.yaml` does with Docker. The name of the server, the image, the folder of the data, the address and the memory are examples: put your own.

1. On the server create the folder of the data. It must belong to user 1000, the one the container runs as.

   ```bash
   sudo install -d -o 1000 -g 1000 /srv/litefunc/data
   ```

   If you already have a LiteFunc with its `data/` folder, copy its content there and give it to user 1000. But first stop the old one: a copy made while it runs can be half written, and with both running every schedule starts twice. If it is a release without function isolation, before stopping it follow the first four steps [for those who come from there](#if-you-come-from-a-release-without-function-isolation). From its folder, if it is on the same server:

   ```bash
   docker compose stop
   sudo cp -a data/. /srv/litefunc/data/
   sudo chown -R 1000:1000 /srv/litefunc/data
   ```

2. Add these lines to the configuration of the Nomad client on that server, then restart Nomad. If the blocks `client` and `plugin "docker"` are already there, put the lines inside them.

   ```hcl
   client {
     host_network "local" {
       cidr = "127.0.0.1/32"
     }
   }

   plugin "docker" {
     config {
       volumes {
         enabled = true
       }
     }
   }
   ```

   `host_network` gives the name `local` to the address 127.0.0.1, which the job uses for the port. `volumes` lets the jobs use folders of the server: it applies to every job, not only to this one.

3. Choose the image, in `image`. The ready-made one is `ghcr.io/giangi74/litefunc`, for Intel, AMD and ARM processors: Nomad downloads it by itself. After the colon write the number of a [published version](https://github.com/giangi74/litefunc/pkgs/container/litefunc), not `latest`: Nomad would download it again at every start, and the version could change without you asking.

   If you changed the code or the `Dockerfile`, build it yourself on the server, with an exact tag, for example the date, and write that one in `image`. `--pull` takes the latest images to start from, even if the server already has old ones.

   ```bash
   docker build --pull --target service -t litefunc:2026-12-29 .
   ```

   The image must be made for the processor of the server. From a Mac with an Apple processor, for an Intel or AMD server, add `--platform linux/amd64`, and then copy it:

   ```bash
   docker build --pull --platform linux/amd64 --target service -t litefunc:2026-12-29 .
   docker save litefunc:2026-12-29 | ssh server docker load
   ```

   Nomad deletes an image a few minutes after the job has stopped, and would not find again one that you built. So add `gc { image = false }` next to `volumes`, in the configuration of step 2. It applies to every job: the old images, of any job, stay on the server until you delete them by hand.

4. Put your values in `litefunc.nomad.hcl` and start it with `nomad job run litefunc.nomad.hcl`.
5. Choose the password at once. The console with the password opens only from `localhost`: from another computer you get there with `ssh -L 8080:localhost:8080 server`, then open <http://localhost:8080/console>. Check also that the Monitor says **Active**.

In place of the Docker commands that you find here and in the guide:

| With Docker | With Nomad |
| --- | --- |
| `docker compose exec litefunc litefunc …` | `nomad alloc exec -job litefunc litefunc …` |
| `docker compose logs litefunc` | `nomad alloc logs -stderr -job litefunc` |
| `docker compose up -d --wait --force-recreate`, to restart | `nomad job restart -yes litefunc` |
| `docker compose stop` | `nomad job stop litefunc`, then wait as explained below |
| `docker compose start`, `docker compose up -d --wait` | `nomad job start litefunc` |

The data is in `/srv/litefunc/data`, or in the folder you chose, instead of `data/`. The libraries of the functions are in `alloc/data`, a folder that Nomad makes for the job on the disk of the server. An update or a restart on the same server leaves them where they are. After `nomad job stop`, or on another server, they are installed again by themselves at the first call of each function, which will be slower and needs the Internet.

**Stopping it**, for example for a backup or to restore one. `nomad job stop` comes back before the container has ended: LiteFunc has stopped when `nomad job status litefunc`, under **Allocations**, says `complete`. It can take some seconds, and `dead (stopped)`, which appears at once, is not enough. If `nomad job start` then no longer finds the job, use `nomad job run litefunc.nomad.hcl`.

**Restarting it**, for example after changing a setting of the server. You need `nomad job restart`: `nomad job run` on a job that has not changed restarts nothing.

**Updating it.** Make a backup, write the number of the new version in `image` and run `nomad job run litefunc.nomad.hcl`: the old one stops, then the new one starts. If you build the image yourself, give it a new tag every time; the earlier one stays on the server: delete it with `docker rmi` when you no longer need it.

If you change the job, leave these things as they are:

- **A single copy**, `count = 1`, and no `canary`. Data and log are files: with two copies together every schedule would start twice. This way an update stops the old one before starting the new one. If a second one starts anyway with that data folder, it stops after a few seconds with `database is locked`.
- **Always the same server**, the one with the folder of the data: `constraint` says so.
- **The port only on a local address.** From outside you go through a proxy with HTTPS on the same server, as in [From another computer](#from-another-computer).
- **`security_opt`, `cap_drop` and `user`**, the same as in `compose.yaml`: without the three entries of `security_opt` the functions are not isolated.
- **`init`**: without it, the processes that ended pile up at every call.
- **`kill_timeout`** longer than the 5 seconds that LiteFunc gives to the calls in progress.
- **`memory`** is for the whole of LiteFunc, functions included: it must be enough for those that run together. At first they are 4, each with 512 MB if you have not changed its settings. If the server does not have all that memory free the job does not start, and Nomad says `Dimension "memory" exhausted`.

### Console

The **Guide** icon (?), at the bottom left, explains the basics step by step, the other icons included. In the menu on the left, what concerns the open project is at the top; at the bottom, under **Server**, there are the pages that apply to all of them: Monitor, Tokens, Templates, Settings and maintenance. The menu can be reduced to a column of icons; move the mouse over an icon to read its name.

- **Home** is the page that opens first: for each project it shows the deployments in service, the contents and the calls with the errors of the last 24 hours. Without projects it says where to start.
- **Run** saves and runs the draft, with the group of variables chosen next to the test, which is saved with it: what callers get does not change.
- **Publish** creates a numbered version of code, files, settings and libraries. To use it, include it in a deployment.
- **Put in service**, in the page of a published function or of a chain that is in no deployment, puts it in one that you choose or create there. It answers only after you confirm.
- **Put in** *name of the deployment*, in the list of the deployments that opens at the top of the page of a function or a chain, appears when the earlier version still answers there. It prepares a version of the deployment equal to the active one, but updated, and opens the page to activate it: until you confirm, nothing changes for callers.
- **New version**, in the page of a deployment, prepares another one starting from the active one. **Run** tries it with the saved tests. **Activate** opens a page that says what changes and what to check, for example the addresses that will stop answering and those that will answer anyone: the version answers only after you confirm.
- **On a schedule**, in the Settings tab under **Start**, makes a function start by itself, at one or more times, each with its own parameters. You choose them with a simple form or with a cron expression.
- **Suspend**, in the page of a deployment, stops a scheduled function at once, only there, until you press **Resume**. Meanwhile a warning appears in the Home and in the pages of the project, of the deployment and of the function.
- **Try again**, in the Settings tab under **If it fails**, runs the function again after an error: how many times and with which waits is up to you.
- **Who can call it**, in the Settings tab, decides whether the function answers only those who have a token or anyone. Next to the name, a globe reminds you which functions and chains are public, a key which ones ask for a token.
- **Bring into draft**, in the Versions tab of a function, copies a version into the draft without publishing anything. The earlier draft goes to **Set aside**, where you can take it back; you can also set a copy aside yourself.
- The **variables** of a group are written in the **List** tab, with name, value and an optional description. The padlock marks the sensitive ones: their value stays hidden until you ask to see it, the others are visible at once. The **Text** tab shows the same group as a `.env` file, to paste a whole one, and if there are sensitive values it does so only on request; the description is the comment after the value, `NAME=value # description`, and `# [secret] description` marks a sensitive variable. The mark is only about the screen: the value stays in plain text in the file of the group, and a function can write it in the log. A value that contains a space followed by `#` goes in quotes; in the list the console adds them. The page says which deployments and which tests use the group.
- **Duplicate**, in **More**, copies a function (draft and tests, without versions) or a chain under another name.
- **Delete** removes what is open for good; for a function or a chain it is in **More**. What is in use cannot be deleted: a function used by a chain or by a deployment, a group of variables used by a deployment, a project that has deployments. Calls already logged stay for up to 30 days, or as long as you have chosen, even if you create another function with the same name.
- **Tags**, optional, are written in the Settings tab and filter the list of functions. They apply as soon as you save, without publishing.
- **Dashboard** shows calls, errors and durations of the last 24 hours, 7 or 30 days, for the functions and the chains of the project in each deployment. It does not include calls rejected before starting, for example because of a method that is not allowed. Every new attempt after an error counts as a call.
- **Monitor** shows the CPU and memory used by the container in the last hour, functions included, the disk space and whether function isolation is active. The charts start again at every restart; without Docker there are none, and the functions are not isolated.
- **Tokens** lists the tokens, with their permissions and expiry, creates new ones and revokes them.
- **Templates** lists the ready-made functions you can start from: eight from LiteFunc, for example to send an email, receive a webhook, check a site on a schedule or read a CSV, and yours. **Save as template**, under **More** in the page of a function, adds one, without versions or values of the variables. Only the console, or a management token, adds and deletes templates; whoever can create functions can use and read them.
- **Settings and maintenance** is about the whole server: name, language of the messages, how many calls together and in the queue (at first 4 and 20), how long to keep the log (30 days, 90 or one year) and the password. From there you suspend every schedule at once and delete the libraries that no function uses any more. It applies at once, without a restart.
- The **Log** tab shows the number, the duration, the CPU time and the memory peak of each call. With **Errors only** it looks for the latest 100 errors in the whole log. The peak is that of the largest process, not the sum; for a chain it is that of the heaviest step, while the CPU is the sum of the steps. A dash means that the value is unknown: calls made before this feature, or processes that ended abruptly.
- Drafts are ordinary files: you can edit them with another editor too. If a file changes while it is open in the console with unsaved edits, a dialog asks which copy to keep.
- `Ctrl`/`Cmd`+`S` saves, `Ctrl`/`Cmd`+`Enter` runs.
- The language is the one of the browser, if it is Italian or English; change it from the menu at the bottom left.

From the terminal, publish with `docker compose exec litefunc litefunc publish <project>/<function>`. Deployments are created and activated from the console, or from a script with a token.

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
  templates/<name>/        your templates: draft/, tests/ and info.json with the description
  tokens.json              names, permissions and hashes of the tokens
  schedules.json           last check of the schedules and runs in progress
  settings.json            settings of the server changed in the console
```

Names use lowercase letters, digits and hyphens. For deployments `api`, `console` and `health` are reserved. Git keeps drafts, tests, chains and templates; variables, versions, deployments and tokens stay only on this computer: to keep them, make a backup of the `data/` folder. The steps, also to restore it, are in the guide, under **Make a backup**.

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

Three entries are optional:

```yaml
public: true                 # without it, it answers only those who have a token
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
- A scheduled function does not answer at its address, not even with `public: true`, but it can be used in a chain. Chains do not start on a schedule.
- There is a new attempt after an exception, when time is up or when a process is interrupted; not after `InvalidData`, `Failure` with a code from 400 to 499 or a `Response` with an error code. Every attempt starts from the beginning, with the request as it was at first, and repeats what had already succeeded too. The caller waits for the outcome of the last one.

Each function runs in a small container of its own, created inside the one of LiteFunc. It sees only its code, its libraries, its variables and the files of the call: not the other projects, and not even the other functions of its own project. How it works, and how to know whether it is active, is in the guide, under **Function isolation**.

You write only in temporary files (`tempfile`), which are deleted when the call ends: next to the code the error is “Read-only file system”. There is no folder to keep data in between one call and the next. Threads and processes still running when `handler` returns are stopped: if you need their work, wait for it first.

### Libraries

In `requirements.txt`, one line per library. For **Run** the name alone is fine; to publish you need the exact version, for example `requests==2.32.5`. If it is missing, publishing is refused and the error suggests the line to write. `-r`, `-e`, paths and addresses cannot be published either.

The version is kept together with the full list, which includes the libraries that those bring along: if the environment is created again, the same ones are installed. In the same deployment two functions can use different versions of a library.

Each project downloads and keeps its own libraries: two projects that use pandas keep it twice. They are installed in a container like the one of the functions, which sees only the folder of the function and the libraries of that project. This is why:

- A library of yours goes in the draft as a ready-made file (`.whl`), for example in a folder `wheels`, with the lines `--find-links wheels` and `mylibrary==1.0`. As a folder of sources it usually cannot be installed, because there you can only read.
- A private index of libraries is given with the variables of `uv` set on the service, for example `UV_INDEX`, in `environment` of `compose.yaml` or in `env` of the Nomad job. `~/.netrc` and the personal settings of `uv` are not read, and `UV_CACHE_DIR` has no effect. A file named by a `UV_…` variable or by `SSL_CERT_FILE` is seen only if it is under `/etc` or `/usr` of the container.
- Careful: what you write in those variables, and under `/etc`, can be read by whoever writes functions, in any project. If a password is needed, use one that only allows downloading.

### Chains

A chain runs several functions in a row with a single call: what one returns becomes the request of the next, whatever the content. It is a `data/projects/<project>/chains/<name>.yaml` file, which you can also create and try from the console:

```yaml
steps:
  - { function: read-orders, params: { customer: 42 } }
  - { function: create-report, params: { format: html } }
  - { function: send-email }
```

```bash
curl -X POST -H "X-LiteFunc-Token: $TOKEN" localhost:8080/<deployment>/<name>
```

- A chain does not say which versions to use: it uses those of the deployment, which must therefore include all its functions. In a trial it uses the drafts, or the versions chosen in the Test tab. `methods` does not matter, because it concerns direct calls only.
- The deployment keeps a copy of the chain. To use what you save later, create a new version and choose **current in the project** next to the chain: the initial choice is the copy of the active version.
- With `public: true` next to `steps` the chain answers anyone. Only what the chain says counts: its functions stay closed at their own addresses. Write exactly `true`: other words, such as `yes`, are an error.
- The first function receives the whole request, attachments included; the others only the previous result, with its type, and their own `params`, which arrive as text.
- If a function returns `Stop(…)`, the next ones do not run and that result is the response of the chain, without an error.
- If a function fails, or answers with a code outside 200-299, the chain stops. To whoever sends a token with `call` the error names the step: `{"error": {"code": 422, "message": "…", "deployment": "…", "chain": "…", "function": "create-report", "step": 2, "call": "…"}}`.
- Timeout, memory, request size and new attempts apply to each step, with the settings of its function: only the failed step is repeated, not those before it.

### Zip files

To move a function to another instance, open it, press **More** and then **Download zip**; in the other console press **Upload zip**. It goes into the open project. The zip contains the saved draft, the tests and the latest published version, to be included in a deployment. Libraries are not in the zip: they are installed at the first call, which needs the Internet. The variables are never there: they belong to the project. When downloading you can choose to add the execution logs, in `logs/calls.csv`, and the version history: they are there for analysis and are never uploaded back.

To prepare a zip by hand, start from **Download the template** in the upload dialog: it needs one folder per function, laid out as in `data/projects/<project>/functions/`. Before uploading, the console shows what will happen. What already exists is not touched. Limits: 50 MB for the zip; 200 MB and 5000 files once extracted, not counting logs and earlier versions.

A zip contains code that will run: upload only those you trust.

### Updates

Make a backup, as the guide says under [Make a backup](http://localhost:8080/console/guide/en.html#backup). Then, in the folder of LiteFunc:

```bash
git pull &&
  docker compose pull &&
  docker compose up -d --wait
```

`git pull` also updates `compose.yaml`, which sometimes changes together with the image. If something cannot be downloaded, the other commands do not run and the earlier version stays on. If you changed the code or the `Dockerfile`, use `docker compose build --pull` in place of `docker compose pull`. With Nomad see [With Nomad](#with-nomad).

To stay on an exact version, write its number in place of `latest` in `compose.yaml`. The list is in the [page of the images](https://github.com/giangi74/litefunc/pkgs/container/litefunc).

#### If you come from a release without function isolation

Until now a function could write anywhere in the data of LiteFunc, and read those of the other projects. Now it cannot. The first four steps are done with the earlier release still running:

1. Make a backup, as before every update: the steps are in the guide, under [Make a backup](http://localhost:8080/console/guide/en.html#backup).
2. Look for the functions that write next to their own code, or in other folders of LiteFunc: after the update they will get an error, “Read-only file system” or “No such file or directory”. This command lists what the published ones have already written next to their code:

   ```bash
   docker compose exec litefunc find /data/projects -path '*/versions/*/*' -type f -perm -u+w
   ```

   - Scratch files, needed only during the call, are written with `tempfile`.
   - Data that must stay from one call to the next, such as a counter, a CSV or a small SQLite database, goes elsewhere, for example to a database. With `tempfile` the function would give no error, but would lose it at the end of every call.

   What a function has already written is in the folder of its published version, `data/projects/<project>/functions/<function>/versions/<number>/`. Publishing copies the draft, not that folder: take the data to its new place before you put the changed function in service.

   Also look for the functions that read outside their own folder. They will no longer find:

   - code or data taken from `/data`, for example from the folder of another function: put a copy in the draft of each one;
   - a folder of the server that you added to the `volumes` of `compose.yaml`: move it under `/usr` of the container, for example to `/usr/share/pricelists`. The functions of every project can read it, but not write in it;
   - programs that you added to the image outside `/usr`, for example in `/opt`: install them under `/usr`.
3. Look for links: `find data -type l`. Delete those that you did not put there. Publishing copies what a link leads to, so one left by a function could put the variables of another project inside a published version. In place of your own links to files outside put a copy of the file: in the draft a function can no longer read them.
4. Publish again the functions that you changed and put them in service, with a new version of the deployments that use them. Until you do, the version published earlier answers, and after the update it would give an error. Only those that now look for something under `/usr` are put in service after step 6.
5. Fetch the code of the new release in the folder of LiteFunc, for example with `git pull`. If you had changed `compose.yaml` or `Dockerfile`, bring your changes into the new ones, with the folders and the programs for the functions under `/usr`. In `compose.yaml` `security_opt` has three entries, and all of them are needed.

   If you started LiteFunc with `LITEFUNC_UID=… LITEFUNC_GID=…` before the command, write those numbers in `.env`, as in [Getting started](#getting-started). Without them step 6 starts it as user 1000: if that user cannot write in your data, LiteFunc stops with `unable to open database file`. If the numbers were 0, that is root, do not write them: in step 6 add `sudo chown -R 1000:1000 data &&` before `docker compose up`.
6. Download the new image, empty the volume of the libraries, because until now every function could write in it, and start:

   ```bash
   docker compose pull &&
     docker compose rm --stop --force &&
     docker volume rm --force litefunc_environments &&
     docker compose up -d --wait
   ```

   If the image cannot be downloaded, the other commands do not run and the earlier release stays on. If you changed the `Dockerfile`, use `docker compose build --pull` in place of `docker compose pull`.
7. Look at the **Monitor**: the isolation must be **Active**.

The libraries are installed again by themselves at the first call of each function, which will be slower and needs the Internet. If you do not empty the volume, the earlier ones stay on the disk without being of any use, until you press **Delete unused libraries**.

#### If you come from a release without tokens

**After the update the deployments you already have answer 401 to whoever calls without a token**, even from `localhost`. For each of them choose:

- create a token with `call` on that deployment and have the callers send it, in the `X-LiteFunc-Token` header;
- or, if it must answer anyone, make the function or the chain public and put it in service with a new version of the deployment. The initial choices are the present ones, so change them: for a function, which must be published first, choose the version just created; for a chain choose **current in the project**. Then activate the new version.

Scheduled functions keep starting, and the console opens with the same password.

#### If you have data from a release without projects

`data/functions` and `data/chains` are no longer read: the terminal says so at start. Nothing is deleted or moved by itself. With the service stopped, after copying `data/` elsewhere:

1. create `data/projects/<project>/` and move the folders `functions` and `chains` into it;
2. copy the content of each `variables.env` into a group, that is `data/projects/<project>/variables/<group>.env`, then delete the `variables.env` and `active` files left in the functions;
3. start again, create a deployment with the versions you want and activate it;
4. update whoever calls: the addresses `/<function>` and `/chains/<name>` no longer answer.

Versions published back then do not have the full list of libraries: if `requirements.txt` does not give the exact version, a newer one may arrive when the environment is created again. To pin them, publish again.

Zips of that time can still be uploaded. Their variables are not uploaded; the preview lists their names.

### Known limits

- The isolation separates the files and the secrets of the projects, but it is not enough to run code written by strangers: a flaw in Linux or in `bubblewrap`, the program that creates the containers of the functions, gets around it. To create them, moreover, `compose.yaml` loosens two protections of Docker: which ones, and what stays, is in the guide. If the Monitor says **Not active**, a function gets to everything: to the secrets of all the projects, and to creating a token that can do everything.
- A library that runs code while it is installed can change the libraries of its whole project, those of the published versions included.
- A function sees the names of the projects and functions that are running, and the programs they start with everything written in the command. A password written there, for example `mysqldump -pPASSWORD`, can be read from every project, even if you take it from a variable. The program must read it by itself, from an environment variable or from a temporary file.
- Inside a function `psutil.Process()` and `/proc/<os.getpid()>` give an error or read another process; `/proc/self` works. 32-bit programs do not start.
- A response cannot be larger than the memory of the function, and never more than 512 MB; an error message, 8 MB.
- If `data/` is on another disk, connect it before deleting the unused libraries: if there is an empty folder in its place those in use are deleted too, and are installed again at the first call.
- `live` and `prova` in the same project share drafts and groups of variables, and whoever has `deploy` on just one of them still reads the whole project, the logs of the other included. To keep them fully apart you need two projects.
- `read` shows logs and saved tests: if a function writes a secret to the log, it can be read. It also shows what was published through a link put by hand in the draft to a file outside, because publishing copies its content. Zips with links are refused.
- Permissions follow the name of the project: if you delete it and create another one with the same name, the earlier tokens apply to that one too. The same goes for the libraries, which stay on the disk until you press **Delete unused libraries**. If you deleted the project because of a harmful library, give the new one another name: the button leaves the libraries installed in the last hour, and a harmful one can change its own date in order to stay.
- There is no trace of which token did what.
- Before going back to an earlier version of LiteFunc revoke the tokens with `monitor`: that version takes the whole token file as damaged, and none of them works. Then, with the service stopped, delete `data/schedules.json`: otherwise, when you go forward again, the scheduled starts that happened in the meantime are taken for missed. Versions up to 0.6.5 do not read `data/settings.json`: they delete at once from the log the calls older than 30 days, and start the schedules that you had suspended all together. If you go back to a release without function isolation, also put back its `compose.yaml`: that release does not apply Docker's filter by itself, and with the present entries of `security_opt` it would have none.
- Whoever steals a management token has the whole console: this is why it had better expire.
- Until somebody chooses the password, anyone who gets to `localhost` on the server can do it, and so can a function: choose it at once, even if you then log in with a token. Choose a long one, because a function can try to guess it and there is no limit to the attempts.
- A public function can be called by anyone as many times as they like, and uses the same slots and the same queue as the others, schedules included: it can slow everything down. A limit to the requests goes in the proxy.
- Network, CPU, memory, disk, slots for the calls and queue are shared: a function, or a very busy deployment, can slow down all the others or fill the disk.
- Scheduled functions use the same slots as the calls: many in the same minute make callers wait. None is refused because the service is busy.
- If the service is off when a function should start, that start is not made up for, but when it starts again the log says so. If the previous one of the same time is still in progress, it is skipped and the log says so.
- Calls waiting for a new attempt leave their place to the others, and there is no limit on how many can wait.
- When the service stops, the calls in progress have 5 seconds to finish; then they are interrupted, and the attempts still to be made are not made. If a scheduled function was running, the log says that it was interrupted.
- A scheduled function that is in two active deployments, or on two instances, starts in each: to stop one there is **Suspend**.
- Changing a value in a group of variables immediately changes the deployments that use it, and the console cannot go back to the earlier value.
- Security updates of the libraries do not arrive by themselves: you have to publish the function again and update the deployment.
- The version of Python and the system programs are those of the container, the same for everyone: a new image can change them for existing deployments too.
- LiteFunc does not check that there is HTTPS in front of it, nor that the proxy follows the rule given in [From another computer](#from-another-computer).
- Without a token the API answers only from `localhost`, to whoever logged in with the password, and rejects requests coming from other web pages, including those on other `localhost` ports. Public functions, instead, can be called from any page, with a link or a form; the script of a site with another address normally cannot read their answer.
- HTML pages produced by functions are restricted with `Content-Security-Policy: sandbox`, because from `localhost` they share their address with the console: their scripts cannot use it. A function that serves a complete web app can set its own `Content-Security-Policy`, but then, when opened from `localhost`, its scripts can use the console on behalf of whoever is logged in. From outside they cannot, if the functions have a name of their own.
- The memory limit applies to each process, not to the sum of its children, and only on Linux (so always in the container).
- The call log (`data/calls.db`) keeps 30 days of outcomes, usage and messages, or more if you choose so. It does not contain requests and responses, except what the function itself writes to the log or to an error message. Sample requests saved by the console do stay in `tests/`, files included.

### Languages

The texts of the console and the error messages are in `src/litefunc/static/locales/`, one file per language. To add one, copy `en.json` to the code of the new language in lowercase (for example `fr.json` or `pt-br.json`), translate the values leaving placeholders such as `{name}` unchanged, and run `uv run pytest tests/test_i18n.py`, which reports missing or wrong texts. The guide stays in English until you also translate `static/guide/en.html` and `module-en.html` into two new files (for example `fr.html` and `module-fr.html`) and name the first in `guide.file`. With Docker, then rebuild the image with the start command.

Direct calls to the functions get errors in the language given by `Accept-Language`; without it, in Italian. The terminal follows `LANG`: with Docker, `docker compose exec -e LANG=en litefunc litefunc publish <project>/<function>`. Messages written inside a function stay as they are.

### Development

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
uv run litefunc serve
```

With the editor and Google Chrome installed, `uv run pytest` also tests the console in a real browser; otherwise it skips those tests.

#### Docker's list

`docker/seccomp.json` is the list of what Docker lets a container ask of Linux. LiteFunc applies it by itself, and now and then it has to be brought in line with Docker's:

1. Replace it with the latest `seccomp/default.json` of [github.com/moby/profiles](https://github.com/moby/profiles), unchanged.
2. Write the number of the commit it comes from at the beginning of `docker/filters.py`.
3. Compare the two versions of the file. Building the image stops if it finds an action, a comparison, a processor or a call that it does not know, but not at a new kind of condition.
4. Build the image again with `docker build --progress=plain --target test -t litefunc-test .`: among the messages there is how many instructions each filter is made of, which you do not see without `--progress=plain`. Then run the tests in the container.

#### Version

The version, at the bottom of the console menu, is only in `pyproject.toml`. Before 1.0:

- the second number grows (0.3 → 0.4) when there is something new or something existing changes: `uv version --bump minor`;
- the third one grows (0.3.0 → 0.3.1) for fixes only: `uv version --bump patch`.

After the commit, a tag with the same number publishes the image:

```bash
git tag -a v0.10.0 -m "LiteFunc 0.10.0"
git push origin main v0.10.0
```

GitHub runs the tests in the container, on Intel/AMD and on ARM, and only if they all pass it puts the image in `ghcr.io/giangi74/litefunc`, under the number and as `latest`. The browser tests are still to be run on the computer. To try without publishing, in the **Actions** page of GitHub choose **Image** and press **Run workflow**. The job is described in `.github/workflows/image.yml`.

1.0 will come when `event`, `context`, `function.yaml` and the zip format are stable: from then on, the first number grows whenever a function already written could stop working. This number has nothing to do with the versions of the published functions.

### License

LiteFunc is under the [MIT](LICENSE) license. The exception is `docker/seccomp.json`, which comes from [moby/profiles](https://github.com/moby/profiles) and is under the [Apache 2.0](docker/LICENSE.seccomp) license.
