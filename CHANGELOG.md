# Changelog

[Italiano](#italiano) · [English](#english)

## Italiano

Fino alla 0.11.0 questo è un riassunto, scritto dopo. **Attenzione** segna ciò che cambia per chi aggiorna.

### Da pubblicare

- I file che accompagnano una funzione, come un listino o un'immagine, si caricano, si scaricano, si spostano, si rinominano e si eliminano dalla console, con **File**. Si possono anche trascinare dal computer, cartelle comprese. Un file arriva a 20 MB, una bozza a 50 MB e 1000 file.
- Per compatibilità tra sistemi, nella stessa cartella la console non accetta due nomi che differiscono solo per maiuscole e minuscole.
- Nella sezione **Codice** ha una scheda solo ciò che è aperto. **Nuovo file** ed **Elimina** sono nella finestra dei file.
- Le API hanno quattro operazioni nuove sui file di una bozza: `content` per scaricare e per caricare, `files-move` e `files-delete`.
- Un pulsante in fondo al menu passa dal tema chiaro a quello scuro. La scelta, che c'è anche in **Impostazioni e manutenzione**, vale solo in quel browser; senza, il tema resta quello del sistema.
- Una pagina nuova, **Attività**, dice quale token ha fatto che cosa, dove e quando. Le righe restano per 12 mesi oltre a quello in corso, e nessuno può cancellarle prima dalla console o con le API.
- Il **Log** dice il nome del token che ha chiamato. Lo vede chi ha `read` sul progetto, anche con le API: è in `token_name`, e l'identificativo in `token`. Le chiamate di prima restano senza nome.
- Le API hanno un'operazione nuova per leggere il registro delle azioni, `GET /api/actions`. Serve un token di gestione.
- **Debug**, accanto a ogni funzione di un deployment, registra per un po' le richieste e le risposte, e il **Log** del deployment le mostra accanto ai messaggi. Lì **Solo registrate** elenca tutte le chiamate registrate, anche più di 100. Si spegne da solo, al più tardi dopo 12 ore o 500 chiamate, e le registrazioni si eliminano dopo 24 ore. Lo usa solo un token di gestione. All'inizio è spento: chi aggiorna non deve fare niente.
- **Salva come test** fa di una chiamata registrata un test della funzione, per ripeterla sulla bozza.
- Le API hanno quattro operazioni nuove per accendere e spegnere il debug, leggere una registrazione ed eliminarle. Chi ha `read` vede in `debug`, nello stato di un deployment, dove è acceso, e in `recorded` quali chiamate sono registrate.
- Una funzione a orario sa su quale periodo lavorare: `context.due` è il momento previsto della partenza, `context.previous` la partenza prevista prima. Sono uguali in tutti i tentativi, e `context.last_attempt` dice se è l'ultimo.
- Una data dentro ciò che una funzione restituisce diventa testo, come `2026-12-30`. Prima dava un errore 500.
- Nella guida l'esempio di `event.param` chiede la data con il fuso: nel container l'ora è UTC, e subito dopo mezzanotte `date.today()` dà il giorno prima.
- Una partenza a orario non si perde più dove il cambio d'ora salta la mezzanotte, come a Nuuk.
- Una funzione può dire quali variabili le servono, con **Variabili richieste** nelle impostazioni o `variables` in `function.yaml`. Se ne manca una tra quelle del deployment la console avvisa; con **Blocca se mancano** la versione non si crea e non si attiva, e nessuno può togliere la variabile finché la funzione è in servizio. Le chiamate non vengono mai fermate.
- I modelli «Manda un'email» e «Riceve un webhook» dichiarano le loro variabili, e senza non vanno in servizio. Le funzioni già create da quei modelli non cambiano.
- Ciò che si chiamava «gruppo di variabili» ora si chiama «variabili», con il suo nome: le variabili `live`. File e indirizzi delle API restano quelli di prima.
- Un gruppo di variabili ora ne mette insieme più d'una, in ordine: se un nome si ripete, vince l'ultimo. Si sceglie nei deployment, nelle prove e nei test, come le variabili. La sua pagina mostra il risultato, da dove arriva ogni valore e quali copre. **Attenzione:** se torni a una versione precedente di LiteFunc, i deployment che ne usano uno non rispondono.
- Le API hanno cinque operazioni nuove per i gruppi di variabili, sotto `/api/projects/{project}/groups`.
- I deployment hanno un'icona nuova, un pacco.
- Nel job di Nomad un programma acceso che non risponde più riparte da solo, senza fermare l'altro. `docs/nomad.it.md` spiega che cosa aggiungere se più server condividono i dati.
- Il README è più corto, con l'inglese in `README.md` e l'italiano in `README.it.md`. Nomad, proxy, limiti e il resto sono in `docs/`.
- Ogni chiamata a una funzione parte più in fretta: nell'immagine la libreria standard di Python è già compilata, e prima si ricompilava ogni volta. Su un Mac una funzione vuota passa da circa 107 a 24 millisecondi. L'immagine cresce di meno di 30 MB.
- Le funzioni girano con Python 3.15, e prima con 3.13. **Attenzione:** dopo l'aggiornamento la prima chiamata di ogni funzione installa di nuovo le sue librerie. Una versione già pubblicata può non partire più, se una sua libreria è troppo vecchia per Python 3.15, come `pandas` 3.0.0 o `numpy` 2.4.0: va pubblicata di nuovo con librerie più recenti.

### 0.20.0 (30-12-2026)

- **Attenzione:** motore e console sono due programmi. Il motore risponde alle chiamate e fa partire gli orari, sulla porta 8080. La console, con le API, è sulla 8081.
- Se la console si ferma o è occupata, il motore continua a rispondere. Le chiamate di quel momento arrivano nel registro quando la console riparte.
- Il motore legge soltanto i dati: scrive solo in `data/engines`.
- Ogni deployment ha la sua coda: se uno riceve troppe chiamate, gli altri non vengono più rifiutati. L'ultimo posto libero non va mai a chi ha già tutti gli altri.
- Le prove dalla console hanno posti loro, e non ne tolgono alle chiamate.
- La Home e il Monitor avvisano se il motore è fermo. Il modello per Zabbix ha un avviso in più.
- Un deployment si può chiamare anche `api`, `console` o `health`.
- Un secondo motore sugli stessi dati non parte, e dice perché.
- Una modifica fatta a mano in `data/settings.json` vale subito, senza riavviare.

Da fare a mano, se arrivi dalla 0.11.0:

1. Usa il nuovo `compose.yaml`, o il nuovo job di Nomad: ci sono tutti e due i programmi. Con Nomad crea prima la cartella `engines` dentro quella dei dati, dell'utente 1000.
2. Nel proxy manda il nome della console alla porta 8081. Quello delle funzioni resta sulla 8080: togli da lì la regola `@reserved`, che nasconderebbe un deployment chiamato `api`.
3. Negli script che usano le API senza passare dal proxy, cambia la porta in 8081.
4. Lancia `litefunc token create` e `litefunc publish` nel container `console`, non più in `litefunc`.
5. In Zabbix importa di nuovo il modello e controlla i due indirizzi nelle macro.
6. Se vuoi, cancella `data/schedules.json`: non serve più.

### 0.11.0 (29-12-2026)

- **Attenzione:** la console si apre solo con un token di gestione. La password non esiste più.
- Il registro delle chiamate funziona anche su NFS, e il job di Nomad conserva le librerie sul server.

### 0.10.0 (29-12-2026)

- Immagine Docker già pronta, per processori Intel, AMD e ARM.
- La pagina iniziale avvisa se le funzioni non sono isolate.
- Licenza MIT.

### 0.9.0 (29-12-2026)

- Ogni funzione gira isolata, con le librerie del suo progetto. Il Monitor dice se l'isolamento è attivo.
- **Attenzione:** una funzione non può più scrivere accanto al proprio codice, né leggere i dati degli altri progetti.
- Etichette con nome e versione, e pulsanti rossi per ciò che elimina.

### 0.8.0 (28-12-2026)

- Console rinnovata: un solo Salva, un indirizzo per ogni pagina, Indietro e Avanti, errori più chiari, uso con la tastiera e con un lettore di schermo.

### 0.7.5 (27-12-2026)

- Variabili sensibili: con `[secret]` nel commento il valore resta nascosto.

### 0.7.0 (27-12-2026)

- Pagina Impostazioni e manutenzione: chiamate insieme, durata del registro, sospensione di tutti gli orari, pulizia delle librerie.

### 0.6.5 (27-12-2026)

- Cinque modelli di funzioni nuovi, e quelli creati dall'utente.
- Monitoraggio con `GET /api/metrics` e un modello per Zabbix.
- Gli orari saltati mentre LiteFunc era spento finiscono nel registro.

### 0.6.0 (27-12-2026)

- Token di accesso con permessi, e console raggiungibile da un altro computer.
- **Attenzione:** le funzioni chiedono un token, tranne quelle dichiarate pubbliche.

### 0.5.0 (27-12-2026)

- Progetti, gruppi di variabili e deployment con versioni che non cambiano.
- Orari e nuovi tentativi. Nel codice: `context`, `event`, `Failure` e `Stop`.
- **Attenzione:** le funzioni si chiamano attraverso un deployment.

### 0.4.0 (25-12-2026)

- **Attenzione:** OpenLambda diventa LiteFunc, e cambiano i nomi del modulo Python e delle variabili d'ambiente.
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

## English

Up to 0.11.0 this is a summary, written afterwards. **Warning** marks what changes for those who update.

### To be released

- The files that come with a function, such as a price list or an image, are uploaded, downloaded, moved, renamed and deleted from the console, with **Files**. You can also drag them from the computer, folders included. A file can be up to 20 MB, a draft up to 50 MB and 1000 files.
- For compatibility between systems, the console does not accept two names in the same folder that differ only in upper and lower case.
- In the **Code** section only what is open has a tab. **New file** and **Delete** are in the window of the files.
- The API has four new operations on the files of a draft: `content` to download and to upload, `files-move` and `files-delete`.
- A button at the bottom of the menu switches between the light and the dark theme. The choice, which is also in **Settings and maintenance**, applies only in that browser; without it, the theme is still that of the system.
- A new page, **Activity**, says which token did what, where and when. The lines stay for 12 months besides the current one, and nobody can delete them sooner from the console or with the API.
- The **Log** says the name of the token that called. Whoever has `read` on the project sees it, with the API too: it is in `token_name`, and the identifier in `token`. The earlier calls stay without a name.
- The API has a new operation to read the log of the actions, `GET /api/actions`. It takes a management token.
- **Debug**, next to each function of a deployment, records the requests and the responses for a while, and the **Log** of the deployment shows them next to the messages. There **Only recorded** lists all the recorded calls, even more than 100. It turns itself off, at the latest after 12 hours or 500 calls, and the recordings are deleted after 24 hours. Only a management token uses it. At first it is off: those who update have nothing to do.
- **Save as test** turns a recorded call into a test of the function, to repeat it on the draft.
- The API has four new operations to turn the debug on and off, to read a recording and to delete them. Whoever has `read` sees in `debug`, in the state of a deployment, where it is on, and in `recorded` which calls are recorded.
- A scheduled function knows what period to work on: `context.due` is the planned moment of the start, `context.previous` the planned start before it. They are the same in every attempt, and `context.last_attempt` says whether it is the last one.
- A date in what a function returns becomes text, such as `2026-12-30`. It used to give a 500 error.
- In the guide the example of `event.param` asks for the date with the time zone: in the container the time is UTC, and just after midnight `date.today()` gives the day before.
- A scheduled start is no longer lost where the change of the clocks skips midnight, as in Nuuk.
- A function can say which variables it needs, with **Required variables** in the settings or `variables` in `function.yaml`. If one is missing from those of the deployment the console warns you; with **Block if they are missing** the version is not created and not activated, and nobody can remove the variable while the function is in service. Calls are never stopped.
- The templates “Sends an email” and “Receives a webhook” declare their variables, and do not go into service without them. The functions already created from those templates do not change.
- What was called a “group of variables” is now called “variables”, with its name: the variables `live`. Files and addresses of the API stay as before.
- A group of variables now puts several of them together, in order: if a name is repeated, the last one wins. It is chosen in deployments, in trials and in tests, like the variables. Its page shows the result, where each value comes from and which ones it covers. **Careful:** if you go back to an earlier version of LiteFunc, the deployments that use one do not answer.
- The API has five new operations for the groups of variables, under `/api/projects/{project}/groups`.
- Deployments have a new icon, a package.
- In the Nomad job, a program that is running but no longer answers is started again by itself, without stopping the other one. `docs/nomad.md` says what to add if several servers share the data.
- The README is shorter, with English in `README.md` and Italian in `README.it.md`. Nomad, proxy, limits and the rest are in `docs/`.
- Every call to a function starts faster: in the image the standard library of Python is already compiled, while before it was compiled again each time. On a Mac an empty function goes from about 107 to 24 milliseconds. The image grows by less than 30 MB.
- Functions run on Python 3.15, and before on 3.13. **Warning:** after the update the first call of each function installs its libraries again. A version already published may no longer start, if one of its libraries is too old for Python 3.15, such as `pandas` 3.0.0 or `numpy` 2.4.0: publish it again with newer libraries.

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


