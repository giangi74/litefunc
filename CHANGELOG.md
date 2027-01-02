# Changelog

[English](#english) · [Italiano](#italiano)

## English

Up to 0.11.0 this is a summary, written afterwards. **Warning** marks what changes for those who update.

### 0.30.0 (2027-01-02)

- **Warning:** function and deployment versions are now numbered 1, 2, 3 instead of 0001, 0002, 0003. The console shows them as **v1**, **v2**, **v3**. The API, the `x-version` and `x-deployment` headers and `context.version` have only the number, always as a string: for example `"2"`. Existing versions keep their number, and after 0003 comes 4.
- The files that come with a function, such as a price list or an image, can be uploaded, downloaded, moved, renamed and deleted from the console, with **Files**. You can also drag them from your computer, folders included. A file can be up to 20 MB, a draft up to 50 MB and 1000 files.
- For compatibility between systems, the console does not accept two names in the same folder that differ only in upper and lower case.
- In the **Code** section, only open files have a tab. **New file** and **Delete** are in the files window.
- The API has four new operations on the files of a draft: `content` for downloading and for uploading, `files-move` and `files-delete`.
- A button at the bottom of the menu switches between the light and the dark theme. The choice, which is also in **Settings and maintenance**, applies only to that browser; if you do not choose, the console follows the system theme.
- A new page, **Activity**, shows which token did what, where and when. The lines are kept for 12 months plus the current one, and nobody can delete them earlier from the console or with the API.
- The **Log** shows the name of the token that made each call. Anyone with `read` on the project can see it, with the API too: it is in `token_name`, and the ID is in `token`. Earlier calls have no name.
- The API has a new operation for reading the activity log, `GET /api/actions`. It requires a management token.
- **Debug**, on the page of a deployment, records the requests and responses of the functions you choose for a while, and the deployment's **Log** shows them next to the messages. There, **With debug only** lists all those calls, even more than 100. It turns off automatically, after 12 hours or 500 calls at the latest, and the data is deleted after 24 hours. Only a management token can use it. It is off by default: if you are updating, there is nothing to do.
- **Save as test** turns a recorded call into a test of the function, so that you can repeat it on the draft.
- The API has four new operations for turning debugging on and off, and for reading and deleting its data. In the state of a deployment, anyone with `read` can see where debugging is on, in `debug`, and which calls are recorded, in `recorded`.
- A scheduled function knows what period to work on: `context.due` is the scheduled start time, `context.previous` the previous scheduled start. They are the same in every attempt, and `context.last_attempt` tells you whether it is the last one.
- A date inside what a function returns becomes text, such as `2026-12-30`. It used to cause a 500 error.
- In the guide, the `event.param` example gets the date with the time zone: the container runs on UTC, and just after midnight `date.today()` returns the day before.
- A scheduled start is no longer lost where a clock change skips midnight, as in Nuuk.
- A function can declare which variables it needs, with **Required variables** in the settings or `variables` in `function.yaml`. If one is missing from the deployment's variables, the console warns you; with **Block if missing**, the version cannot be created or activated, and nobody can remove the variable while the function is online. Calls are never blocked.
- The templates “Sends an email” and “Receives a webhook” declare their variables, and cannot go online without them. Functions already created from those templates do not change.
- What was called a “group of variables” is now called “variables”, with its name: the variables `live`. Files and API addresses stay the same.
- A group of variables now combines several sets of variables, in order: if a name is repeated, the last one wins. You choose it in deployments, test runs and tests, just like variables. Its page shows the result, where each value comes from and which ones it overrides. **Careful:** if you go back to an earlier version of LiteFunc, deployments that use a group do not respond.
- The API has five new operations for groups of variables, under `/api/projects/{project}/groups`.
- Deployments have a new icon, a package.
- In the Nomad job, a program that is running but no longer responding is restarted automatically, without stopping the other one. `docs/nomad.md` explains what to add if several servers share the data.
- The README is shorter, with English in `README.md` and Italian in `README.it.md`. Nomad, proxy, limits and the rest are in `docs/`.
- Every function call starts faster: the Python standard library is now precompiled in the image, while before it was compiled again on each call. On a Mac, an empty function goes from about 107 to 24 milliseconds. The image grows by less than 30 MB.
- Functions run on Python 3.15 instead of 3.13. **Warning:** after the update, the first call to each function reinstalls its libraries. A version that is already published may no longer start if one of its libraries is too old for Python 3.15, such as `pandas` 3.0.0 or `numpy` 2.4.0: publish it again with newer libraries.
- The English texts have been rewritten: README, pages, guide and console. In the English console, “trial” is now “test run”. What was “in service”, in Italian “in servizio”, is now “online” in both languages.
- The console's messages appear at the top and have a color: green, amber or red. Error messages stay until you close them. Inside a page, errors and warnings are in matching boxes, each with its icon.
- If you save a `function.yaml` with an error, a message says so and the line is marked in the editor. In the API, `settings` also has `line`, the line number.
- **Settings and maintenance** has the same boxes as a function's settings, and field names are in bold on every page.
- **Warning:** **Publish** no longer creates a version identical to the latest one. The console, the terminal and the API give the number of the existing one; in the API response, `created` says whether the version is new.
- A function's open files stay open when you go to another one, change language or reload the page.
- On the project page and in the menu, a function's symbols (how it starts, who can call it) reflect its latest version, not the draft. The same goes for `scheduled` and `public` in `GET /api/projects/{project}/functions`.
- The project page shows what each group of variables is made of.
- A test saved without a name gets one, such as `POST 1`, and never takes the place of another.
- **Duplicate**, on the page of a deployment, prepares a new one with the same functions, versions and chains. The variables have to be chosen again.
- **Warning:** the Dashboard shows all projects together, and **Project** narrows it to one. In the API, `GET /api/dashboard`, with an optional `project`, replaces `GET /api/projects/{project}/dashboard`. Each row names its project.
- In the menu, the Dashboard is below the Home. You choose the project under **Project**, which has the button to create a new one next to it.
- The Dashboard says which measure the durations are: p50 for the typical ones, p95 for the slow ones.
- The page for a new token explains each permission briefly under its name. A permission selected on **All projects (including future ones)** disables the boxes of the single projects, because it already includes them.
- The token list can be sorted by name, creation or expiry, and can hide the expired ones.
- **Warning:** callers that do not request a language get messages in English, no longer in Italian. You can change this in **Settings and maintenance**. The terminal also uses English, unless `LANG` says otherwise.
- The editor suggests what the `litefunc` module offers: the fields of `event` and `context` and the names to import, each with a one-line explanation.
- The log of functions, chains and deployments no longer stops at 100 calls: two buttons add the 100 older or the 100 newer ones, and **Go to** jumps to a day and time. In the API, `before`, `after` and `limit` do the same.
- In the **Test** tab of a deployment, **Copy as curl** copies the chosen test as a command for the terminal: it calls the real address and does not contain the token.
- A new template, “A simple API”: the response depends on the method and on what follows the function's name in the address.
- In the **Test:** menu, a line sets “+ New test” apart from the saved tests: before, it looked like one of them.
- In the example job for Nomad the image is written only once, in the `image` variable at the top of the file.

### 0.20.0 (2026-12-30)

- **Warning:** engine and console are two programs. The engine answers the calls and starts the schedules, on port 8080. The console, with the API, is on 8081.
- If the console stops or is busy, the engine goes on answering. The calls of that time get to the log when the console starts again.
- The engine only reads the data: it writes only in `data/engines`.
- Every deployment has its own queue: if one gets too many calls, those of the others are no longer refused. The last free place never goes to who already has all the others.
- The trials from the console have places of their own, and take none from the calls.
- The Home and the Monitor say when the engine is stopped. The template for Zabbix has one more alert.
- A deployment can also be called `api`, `console` or `health`.
- A second engine on the same data does not start, and says why.
- A change made by hand in `data/settings.json` applies at once, without a restart.

To be done by hand, if you come from 0.11.0:

1. Use the new `compose.yaml`, or the new Nomad job: both programs are there. With Nomad, first create the folder `engines` inside that of the data, for user 1000.
2. In the proxy send the name of the console to port 8081. That of the functions stays on 8080: remove from there the rule `@reserved`, which would hide a deployment called `api`.
3. In the scripts that use the API without going through the proxy, change the port to 8081.
4. Run `litefunc token create` and `litefunc publish` in the container `console`, no longer in `litefunc`.
5. In Zabbix import the template again and check the two addresses in the macros.
6. If you like, delete `data/schedules.json`: it is no longer needed.

### 0.11.0 (2026-12-29)

- **Warning:** the console opens only with a management token. The password no longer exists.
- The call log also works on NFS, and the Nomad job keeps the libraries on the server.

### 0.10.0 (2026-12-29)

- Ready-made Docker image, for Intel, AMD and ARM processors.
- The home page warns if the functions are not isolated.
- MIT license.

### 0.9.0 (2026-12-29)

- Every function runs isolated, with the libraries of its project. The Monitor says whether the isolation is active.
- **Warning:** a function can no longer write next to its own code, nor read the data of the other projects.
- Labels with name and version, and red buttons for what deletes.

### 0.8.0 (2026-12-28)

- Renewed console: a single Save, an address for every page, Back and Forward, clearer errors, use from the keyboard and with a screen reader.

### 0.7.5 (2026-12-27)

- Sensitive variables: with `[secret]` in the comment the value stays hidden.

### 0.7.0 (2026-12-27)

- Settings and maintenance page: calls that run together, how long the log lasts, suspension of every schedule, cleanup of the libraries.

### 0.6.5 (2026-12-27)

- Five new function templates, and those made by the user.
- Monitoring with `GET /api/metrics` and a template for Zabbix.
- The schedules missed while LiteFunc was off go in the log.

### 0.6.0 (2026-12-27)

- Access tokens with permissions, and a console that opens from another computer.
- **Warning:** the functions ask for a token, except those declared public.

### 0.5.0 (2026-12-27)

- Projects, groups of variables and deployments with versions that never change.
- Schedules and retries. In the code: `context`, `event`, `Failure` and `Stop`.
- **Warning:** functions are called through a deployment.

### 0.4.0 (2026-12-25)

- **Warning:** OpenLambda becomes LiteFunc, and the names of the Python module and of the environment variables change.
- Comparison between two versions, versions brought back into the draft and drafts set aside.

### 0.3.0 (2026-12-24)

- Download and upload of the functions as zip files, dashboard of the calls and Monitor.
- Guide in Italian and English, functions to duplicate and delete, tags and a new logo.

### 0.2.0 (2026-12-24)

Number given afterwards: at the time this point had no version of its own.

- Chains of functions: the result of one becomes the request of the next.
- Console and messages in Italian and English.

### 0.1.0 (2026-12-23)

- The project starts with the name **OpenLambda**: Python functions with a draft and versions, calls over HTTP, call log, web console and Docker container.

## Italiano

Fino alla 0.11.0 questo è un riassunto, scritto dopo. **Attenzione** segna ciò che cambia per chi aggiorna.

### 0.30.0 (02-01-2027)

- **Attenzione:** le versioni di funzioni e deployment si numerano 1, 2, 3 e non più 0001, 0002, 0003. Nella console sono **v1**, **v2**, **v3**. Nelle API, nelle intestazioni `x-version` e `x-deployment` e in `context.version` c'è solo il numero, sempre come testo: per esempio `"2"`. Le versioni già create restano come sono e dopo la 0003 viene la 4.
- I file che accompagnano una funzione (per esempio un listino o un'immagine) si caricano, si scaricano, si spostano, si rinominano e si eliminano dalla console, con **File**. Si possono anche trascinare dal computer, cartelle comprese. Un file arriva a 20 MB, una bozza a 50 MB e 1000 file.
- Per compatibilità tra sistemi, nella stessa cartella la console non accetta due nomi che differiscono solo per maiuscole e minuscole.
- Nella sezione **Codice** ha una scheda solo ciò che è aperto. **Nuovo file** ed **Elimina** sono nella finestra dei file.
- Le API hanno quattro operazioni nuove sui file di una bozza: `content` per scaricare e per caricare, `files-move` e `files-delete`.
- Un pulsante in fondo al menu passa dal tema chiaro a quello scuro. La scelta, che c'è anche in **Impostazioni e manutenzione**, vale solo in quel browser; senza, il tema resta quello del sistema.
- Una pagina nuova, **Attività**, dice quale token ha fatto che cosa, dove e quando. Le righe restano per 12 mesi oltre a quello in corso e nessuno può cancellarle prima dalla console o con le API.
- Il **Log** dice il nome del token che ha chiamato. Lo vede chi ha `read` sul progetto, anche con le API: è in `token_name` e l'identificativo in `token`. Le chiamate di prima restano senza nome.
- Le API hanno un'operazione nuova per leggere il registro delle azioni, `GET /api/actions`. Serve un token di gestione.
- **Debug**, nella pagina di un deployment, registra per un po' le richieste e le risposte delle funzioni che scegli. Il **Log** del deployment le mostra accanto ai messaggi. Lì **Solo con debug** elenca tutte quelle chiamate, anche più di 100. Si spegne da solo, al più tardi dopo 12 ore o 500 chiamate. I dati si eliminano dopo 24 ore. Lo usa solo un token di gestione. All'inizio è spento: chi aggiorna non deve fare niente.
- **Salva come test** fa di una chiamata registrata un test della funzione, per ripeterla sulla bozza.
- Le API hanno quattro operazioni nuove per accendere e spegnere il debug, leggerne i dati ed eliminarli. Nello stato di un deployment chi ha `read` vede in `debug` dove è acceso e in `recorded` quali chiamate sono registrate.
- Una funzione a orario sa su quale periodo lavorare: `context.due` è il momento previsto della partenza, `context.previous` la partenza prevista prima. Sono uguali in tutti i tentativi e `context.last_attempt` dice se è l'ultimo.
- Una data dentro ciò che una funzione restituisce diventa testo, per esempio `2026-12-30`. Prima dava un errore 500.
- Nella guida l'esempio di `event.param` chiede la data con il fuso: nel container l'ora è UTC e subito dopo mezzanotte `date.today()` dà il giorno prima.
- Una partenza a orario non si perde più dove il cambio d'ora salta la mezzanotte, per esempio a Nuuk.
- Una funzione può dire quali variabili le servono, con **Variabili richieste per l'esecuzione** nelle impostazioni o `variables` in `function.yaml`. Se ne manca una tra quelle del deployment la console avvisa; con **Blocca se mancano** la versione non si crea e non si attiva. Nessuno può togliere la variabile finché la funzione è online. Le chiamate non vengono mai fermate.
- I modelli «Manda un'email» e «Riceve un webhook» dichiarano le loro variabili e senza non vanno online. Le funzioni già create da quei modelli non cambiano.
- Ciò che si chiamava «gruppo di variabili» ora si chiama «variabili», con il suo nome: le variabili `live`. File e indirizzi delle API restano quelli di prima.
- Un gruppo di variabili ora ne mette insieme più d'una, in ordine: se un nome si ripete, vince l'ultimo. Si sceglie come le variabili: nei deployment, nelle prove e nei test. La sua pagina mostra il risultato, da dove arriva ogni valore e quali sostituisce. **Attenzione:** se torni a una versione precedente di LiteFunc, i deployment che ne usano uno non rispondono.
- Le API hanno cinque operazioni nuove per i gruppi di variabili, sotto `/api/projects/{project}/groups`.
- I deployment hanno un'icona nuova, un pacco.
- Nel job di Nomad un programma acceso che non risponde più riparte da solo, senza fermare l'altro. `docs/nomad.it.md` spiega che cosa aggiungere se più server condividono i dati.
- Il README è più corto, con l'inglese in `README.md` e l'italiano in `README.it.md`. Nomad, proxy, limiti e il resto sono in `docs/`.
- Ogni chiamata a una funzione parte più in fretta: nell'immagine la libreria standard di Python è già compilata. Prima si ricompilava ogni volta. Su un Mac una funzione vuota passa da circa 107 a 24 millisecondi. L'immagine cresce di meno di 30 MB.
- Le funzioni girano con Python 3.15. Prima giravano con 3.13. **Attenzione:** dopo l'aggiornamento la prima chiamata di ogni funzione installa di nuovo le sue librerie. Una versione già pubblicata può non partire più se una sua libreria è troppo vecchia per Python 3.15 (per esempio `pandas` 3.0.0 o `numpy` 2.4.0): va pubblicata di nuovo con librerie più recenti.
- I testi in inglese sono stati riscritti: README, pagine, guida e console. Nella console in inglese «trial» ora è «test run». Ciò che era «in servizio», in inglese «in service», ora è «online» in tutte e due le lingue.
- I messaggi della console compaiono in alto e hanno un colore: verde, ambra o rosso. Quelli di errore restano finché non li chiudi. Dentro le pagine errori e avvisi stanno in riquadri uguali, ognuno con la sua icona.
- Se salvi un `function.yaml` con un errore un messaggio lo dice e la riga è segnata nell'editor. Nelle API `settings` ha anche `line`, il numero della riga.
- **Impostazioni e manutenzione** ha gli stessi riquadri delle impostazioni di una funzione e in tutte le pagine i nomi dei campi sono in grassetto.
- **Attenzione:** **Pubblica** non crea più una versione uguale all'ultima. La console, il terminale e le API dicono il numero di quella che c'è già; nella risposta delle API `created` dice se la versione è nuova.
- I file aperti di una funzione restano aperti quando passi a un'altra, cambi lingua o ricarichi la pagina.
- Nella pagina del progetto e nel menu i segni di una funzione (come parte, chi può chiamarla) seguono la sua ultima versione e non la bozza. Lo stesso vale per `scheduled` e `public` in `GET /api/projects/{progetto}/functions`.
- La pagina del progetto dice da quali variabili è composto ogni gruppo.
- Un test salvato senza nome ne riceve uno, per esempio `POST 1`, e non prende mai il posto di un altro.
- **Duplica**, nella pagina di un deployment, ne prepara uno nuovo con le stesse funzioni, versioni e catene. Le variabili si scelgono di nuovo.
- **Attenzione:** la Dashboard mostra tutti i progetti insieme e con **Progetto** ne mostra uno solo. Nelle API `GET /api/dashboard`, con `project` facoltativo, sostituisce `GET /api/projects/{project}/dashboard`. Ogni riga dice il suo progetto.
- Nel menu la Dashboard è sotto la Home. Il progetto si sceglie sotto **Progetto**, che ha accanto il pulsante per crearne uno nuovo.
- La Dashboard dice a quale misura corrispondono le durate: p50 per quelle tipiche, p95 per le più lente.
- La pagina di un nuovo token spiega ogni permesso in breve sotto il suo nome. Un permesso scelto su **Tutti i progetti (anche futuri)** disattiva le caselle dei singoli progetti perché li comprende già.
- L'elenco dei token si ordina per nome, creazione o scadenza e può nascondere quelli scaduti.
- **Attenzione:** chi chiama senza chiedere una lingua riceve i messaggi in inglese e non più in italiano. Si cambia in **Impostazioni e manutenzione**. Anche il terminale risponde in inglese se `LANG` non dice altro.
- L'editor suggerisce ciò che offre il modulo `litefunc`: i campi di `event` e `context` e i nomi da importare, ognuno con una riga di spiegazione.
- Il log di funzioni, catene e deployment non si ferma più a 100 chiamate: due pulsanti aggiungono le 100 più vecchie o le 100 più recenti e **Vai al** salta a un giorno e a un'ora. Nelle API `before`, `after` e `limit` fanno la stessa cosa.
- Nella scheda **Prova** di un deployment, **Copia come curl** copia il test scelto come comando per il terminale: chiama l'indirizzo vero e non contiene il token.
- Un modello nuovo, «Una semplice API»: la risposta dipende dal metodo e da ciò che segue il nome della funzione nell'indirizzo.
- Nel menu **Test:**, «+ Nuovo test» è staccato dai test salvati con una riga: prima sembrava uno di loro.
- Nel job di esempio per Nomad l'immagine si scrive una volta sola, nella variabile `image` in cima al file.

### 0.20.0 (30-12-2026)

- **Attenzione:** motore e console sono due programmi. Il motore risponde alle chiamate e fa partire gli orari, sulla porta 8080. La console, con le API, è sulla 8081.
- Se la console si ferma o è occupata, il motore continua a rispondere. Le chiamate di quel momento arrivano nel registro quando la console riparte.
- Il motore legge soltanto i dati: scrive solo in `data/engines`.
- Ogni deployment ha la sua coda: se uno riceve troppe chiamate, gli altri non vengono più rifiutati. L'ultimo posto libero non va mai a chi ha già tutti gli altri.
- Le prove dalla console hanno posti loro e non ne tolgono alle chiamate.
- La Home e il Monitor avvisano se il motore è fermo. Il modello per Zabbix ha un avviso in più.
- Un deployment si può chiamare anche `api`, `console` o `health`.
- Un secondo motore sugli stessi dati non parte e dice perché.
- Una modifica fatta a mano in `data/settings.json` vale subito, senza riavviare.

Da fare a mano se arrivi dalla 0.11.0:

1. Usa il nuovo `compose.yaml` o il nuovo job di Nomad: ci sono tutti e due i programmi. Con Nomad crea prima la cartella `engines` dentro quella dei dati, dell'utente 1000.
2. Nel proxy manda il nome della console alla porta 8081. Quello delle funzioni resta sulla 8080: togli da lì la regola `@reserved`, che nasconderebbe un deployment chiamato `api`.
3. Negli script che usano le API senza passare dal proxy, cambia la porta in 8081.
4. Lancia `litefunc token create` e `litefunc publish` nel container `console`, non più in `litefunc`.
5. In Zabbix importa di nuovo il modello e controlla i due indirizzi nelle macro.
6. Se vuoi, cancella `data/schedules.json`: non serve più.

### 0.11.0 (29-12-2026)

- **Attenzione:** la console si apre solo con un token di gestione. La password non esiste più.
- Il registro delle chiamate funziona anche su NFS e il job di Nomad conserva le librerie sul server.

### 0.10.0 (29-12-2026)

- Immagine Docker già pronta, per processori Intel, AMD e ARM.
- La pagina iniziale avvisa se le funzioni non sono isolate.
- Licenza MIT.

### 0.9.0 (29-12-2026)

- Ogni funzione gira isolata, con le librerie del suo progetto. Il Monitor dice se l'isolamento è attivo.
- **Attenzione:** una funzione non può più scrivere accanto al proprio codice né leggere i dati degli altri progetti.
- Etichette con nome e versione e pulsanti rossi per ciò che elimina.

### 0.8.0 (28-12-2026)

- Console rinnovata: un solo Salva, un indirizzo per ogni pagina, Indietro e Avanti, errori più chiari, uso con la tastiera e con un lettore di schermo.

### 0.7.5 (27-12-2026)

- Variabili sensibili: con `[secret]` nel commento il valore resta nascosto.

### 0.7.0 (27-12-2026)

- Pagina Impostazioni e manutenzione: chiamate insieme, durata del registro, sospensione di tutti gli orari, pulizia delle librerie.

### 0.6.5 (27-12-2026)

- Cinque modelli di funzioni nuovi e quelli creati dall'utente.
- Monitoraggio con `GET /api/metrics` e un modello per Zabbix.
- Gli orari saltati mentre LiteFunc era spento finiscono nel registro.

### 0.6.0 (27-12-2026)

- Token di accesso con permessi e console raggiungibile da un altro computer.
- **Attenzione:** le funzioni chiedono un token, tranne quelle dichiarate pubbliche.

### 0.5.0 (27-12-2026)

- Progetti, gruppi di variabili e deployment con versioni che non cambiano.
- Orari e nuovi tentativi. Nel codice: `context`, `event`, `Failure` e `Stop`.
- **Attenzione:** le funzioni si chiamano attraverso un deployment.

### 0.4.0 (25-12-2026)

- **Attenzione:** OpenLambda diventa LiteFunc e cambiano i nomi del modulo Python e delle variabili d'ambiente.
- Confronto tra due versioni, versioni riportate in bozza e bozze messe da parte.

### 0.3.0 (24-12-2026)

- Download e caricamento delle funzioni come zip, pannello delle chiamate e Monitor.
- Guida in italiano e in inglese, funzioni da duplicare ed eliminare, etichette e logo nuovo.

### 0.2.0 (24-12-2026)

Numero assegnato dopo: allora questo punto non aveva una versione sua.

- Catene di funzioni: il risultato di una diventa la richiesta della successiva.
- Console e messaggi in italiano e in inglese.

### 0.1.0 (23-12-2026)

- Il progetto nasce con il nome **OpenLambda**: funzioni in Python con bozza e versioni, chiamate via HTTP, registro delle chiamate, console web e container Docker.
