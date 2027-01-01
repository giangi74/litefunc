[LiteFunc](../README.it.md) · [English](proxy.md)

# Da un altro computer

`compose.yaml` apre le porte 8080 e 8081 solo sul computer su cui gira LiteFunc. Per arrivarci da fuori serve un proxy: è un programma sullo stesso server che riceve le richieste da Internet, si occupa di HTTPS e le passa a LiteFunc. Questa è la configurazione per [Caddy](https://caddyserver.com), che ottiene da sé i certificati, provata con la versione 2.11:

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
		reverse_proxy localhost:8081
	}
	handle @token {
		reverse_proxy localhost:8081
	}
	respond 404
}

functions.example.com {
	reverse_proxy localhost:8080
}
```

1. Scegli due nomi e falli puntare al server: uno per la console e le API, che va alla porta 8081, uno per le funzioni, che va alla 8080. Con uno solo, una pagina prodotta da una funzione avrebbe lo stesso indirizzo della console. Se la funzione indica una propria `Content-Security-Policy`, la pagina potrebbe prendere il tuo token. Inoltre i deployment chiamati `api` o `console` non risponderebbero.
2. Metti la configurazione nel `Caddyfile` con i tuoi nomi al posto di `litefunc.example.com` e `functions.example.com`. Poi ricarica Caddy. Le porte 80 e 443 del server devono essere aperte.
3. Avvia LiteFunc con `LITEFUNC_FUNCTIONS_URL=https://functions.example.com`, sulla stessa riga del comando di avvio o nel file `.env` accanto a `compose.yaml`. È facoltativo: dice solo quale indirizzo la console mostra e copia per le funzioni, non chi può chiamarle. Si può scrivere anche dopo, in **Impostazioni e manutenzione**.
4. Apri `https://litefunc.example.com/console` ed entra con un token di gestione, per esempio quello dell'[Avvio](../README.it.md#avvio). La pagina lo ricorda finché non chiudi la scheda; **Esci** lo dimentica ma non lo revoca.

**Senza un token le API non rispondono**, da qualunque indirizzo arrivi la richiesta. La regola `header X-LiteFunc-Token *` è una difesa in più: ferma quelle richieste già nel proxy.

**Con un altro proxy** servono le stesse cose: HTTPS e due nomi, quello della console verso la porta 8081 e quello delle funzioni verso la 8080. Controlla poi che i log non contengano quell'intestazione.

**I token nei log di Caddy.** Il primo blocco li tiene fuori. Senza, Caddy li scrive in chiaro: a ogni richiesta se accendi `log`. Lo fa anche da solo quando LiteFunc non risponde. Il blocco deve stare all'inizio e può essercene uno solo: se il tuo `Caddyfile` ne ha già uno, aggiungi lì la parte `log` o solo `format filter` se un `log` c'è già.

Quel blocco però non vale per un sito che ha un `log` con delle impostazioni sue, per esempio per scrivere in un file. Lì il filtro va ripetuto:

```
	log {
		output file /var/log/caddy/litefunc.log
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
```

## Un nome per ogni funzione

Di norma una funzione si chiama con il nome del deployment e il suo, per esempio `https://functions.example.com/demo/hello`. Per darle un nome tutto suo (per esempio `https://hello.example.com/`) aggiungi un sito al proxy: in LiteFunc non cambia nulla. Il nome può essere diverso da quello della funzione e deve puntare al server: nel DNS un record `*.example.com` li copre tutti.

Con **Caddy**:

```caddyfile
hello.example.com {
	rewrite * /demo/hello{path}
	reverse_proxy localhost:8080
}
```

Se ogni nome è quello della sua funzione, basta un blocco per tutte: elenca i nomi nella prima riga, separati da virgole. Poi scrivi `rewrite * /demo/{labels.2}{path}`. `{labels.2}` è la terza parola da destra, qui `hello`: con un dominio più lungo (per esempio `hello.shop.example.com`) diventa `{labels.3}`.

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

- **Il percorso.** `https://hello.example.com/2026` arriva alla funzione con `event.path` uguale a `/2026`. Con il solo nome vale `/` e non è vuoto.
- **Token, console e API.** Una funzione protetta continua a chiedere il token. Da questi nomi si arriva solo a quella funzione, mai alla console o alle API.
- **Le catene** non accettano nulla dopo il nome, neanche una barra. Con Caddy scrivi `rewrite * /demo/nome-catena`. Con nginx scrivi `location = /` e togli la barra alla fine di `proxy_pass`. Con Apache, al posto di `ProxyPass`, metti `ProxyPassMatch "^/()$" "http://127.0.0.1:8080/demo/nome-catena$1"`: senza le parentesi vuote e `$1` Apache aggiunge la barra.
- **I nomi che non conosce.** Caddy risponde solo ai nomi elencati. nginx e Apache danno gli altri al primo sito che trovano, che può essere quello di una funzione: se vuoi rifiutarli, mettine prima uno che non passa nulla a LiteFunc. Con nginx basta `server { listen 443 ssl default_server; ssl_reject_handshake on; }`.
- **I limiti di nginx.** Senza `client_max_body_size` rifiuta le richieste sopra 1 MB: `20m` è il limite iniziale di una funzione, alzalo se il suo `max_request` è più alto. Aspetta una risposta per 60 secondi: per una funzione più lenta aggiungi `proxy_read_timeout`. Con Apache l'attesa si cambia con `ProxyTimeout`.
- **L'indirizzo lungo** continua a funzionare ed è quello che la console mostra e copia.
