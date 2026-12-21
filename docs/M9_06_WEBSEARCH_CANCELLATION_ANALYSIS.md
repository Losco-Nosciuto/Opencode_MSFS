# M9.06 — Web Search Permission & Runtime Cancellation Analysis

**Data:** 19 dicembre 2026  
**Stato:** analisi causale completata **senza nuove invocazioni LLM** (0 eseguite), senza modifiche a prompt, codice, configurazione operativa o cache; probe deterministica/API eseguita solo in XDG temporanea e rimossa. **Stop in attesa di review.**

## 1. Sintesi e cause dimostrate

1. **`Cancelled a request for input this run cannot answer: Web Search` non è un diniego del permesso `websearch`.** È prodotto dal client CLI non interattivo quando l'evento `form.created` ha `metadata.kind !== "question"`: nel caso specifico è il form di selezione provider del tool Web Search, con titolo `Web Search` e `metadata.kind = "websearch.provider"`.
2. **Il tool Web Search usa l'azione di permesso `websearch` con risorsa = query** (`websearch` è anche il nome del tool). I profili effettivi di `MSFS-Research-SubAgent` e `MSFS-Source-Scout` risolvono `websearch` su `allow` (`resource: "*"`, ultima regola vincente); `OpenCode MSFS` e `msfs-cache-updater` risolvono `deny`. Il permesso non è quindi incompleto, ambiguo o mal configurato per Research/Scout.
3. **La causa deterministica della richiesta di input è la selezione provider al primo uso.** In assenza di `websearch.provider` configurato (o di una scelta ricordata), il tool produce `WebSearch.ProviderRequired` e apre un form interattivo `Web Search` per scegliere/abilitare un provider. La CLI headless cancella immediatamente quel form, imposta un failure differito con il messaggio esatto osservato e fa fallire il tool con il generico `Unable to search the web for <query>`. `--auto` non risolve il problema: nel codice CLI V2.6.4 `--auto` viene applicato solo ai `permission.asked`, non ai `form.created`.
4. **In D4 l'errore Web Search è l'unico errore e non esiste alcun errore WebSocket.** Il form viene cancellato durante la `websearch` dello Scout (19:05:54–55); il tool fallisce subito e lo Scout continua con `webfetch`; l'evento errore CLI viene emesso solo alla fine della run (19:08:34, ~159 s dopo la cancellazione) perché il failure è differito fino alla chiusura della run. Exit code `1` anche se il risultato era già completo.
5. **In D6 la cancellazione Web Search precede di ~55 s l'errore WebSocket e non lo causa direttamente.** La `websearch` di Research m2 avviene alle 19:12:55.672–56.148; m2 continua con altri tool (`webfetch`, cache lookup, schema, validate) per ~54 s. Solo alle 19:13:49.973–51.012 `validate_payload` di m2 riceve `provider.transport: Session WebSocket closed`. I due eventi sono indipendenti, ma interagiscono sul lifecycle CLI: il failure Web Search latente fa sì che al primo evento di completamento di un job background (m1 idle 19:13:50.963 e chiusura del tool m2 alle 19:13:51.012) la CLI ritorni subito con failure `Web Search` (errore emesso 19:13:50.981) invece di attendere Updater, e termini il server standalone, abortendo Updater (`Step interrupted`, 19:13:51.013).

**Implicazione diretta:** la causa dell'errore `Cancelled a request for input ... Web Search` è chiarita e riguarda una capability non configurata (provider Web Search) + limitazione intrinseca del client CLI headless nella gestione dei form. La causa dei `Session WebSocket closed` resta un problema separato e non ancora determinato.

## 2. Ricostruzione temporale D4 e D6

### D4 — singolo Scout official-remote (UTC 19:05:35–19:08:34)

| Ora UTC | Evento | Sessione / fonte |
|---|---|---|
| 19:05:35.068 | Creazione sessione root; avvio run | `ses_d704e0b36ffeO59mXmmwWcWN3h` |
| 19:05:43.188 | Delega singolo Scout | root `subagent` |
| 19:05:47.364 | Avvio sessione Scout | `ses_d704dd7b3ffepht7ubyg6Jbhha` |
| 19:05:54.262 | `evidence_get` (nessun record) | Scout |
| **19:05:54.642 → 19:05:55.010** | **`websearch` creata e fallita in 368 ms** con `Unable to search the web for ...` | Scout; form `Web Search` cancellato dalla CLI, failure CLI differito impostato |
| 19:05:58.449 → successivi | 4 `webfetch` completati e 2 `result_submit` validi (interim `incomplete` + finale `findings`) | Scout |
| 19:08:07.310 / 19:08:10.872 | Testo finale Scout / Scout idle `succeeded` | Scout |
| 19:08:34.475 / .478 | Testo finale root / root idle `succeeded` | root |
| **19:08:34.483** | **Evento errore CLI** `Cancelled a request for input this run cannot answer: Web Search`; exit code `1`; nessun WebSocket/transport error | root CLI |

**Ordine D4:** invocazione Web Search → form provider richiesto → cancellazione immediata del form da parte della CLI headless → fallimento tool → completamento regolare di Scout/root → emissione differita del failure CLI a fine run. Nessun WebSocket coinvolto.

### D6 — dump ingestion con due Research paralleli (UTC 19:11:26–19:13:51)

| Ora UTC | Evento | Sessione / fonte |
|---|---|---|
| 19:11:26.009 | Creazione sessione root; avvio run | `ses_d7048accfffexYLZC3TJu4EhFq` |
| 19:11:31.658 | Delega Updater | root `subagent` |
| 19:11:34.975 | Root idle dopo primo messaggio | root |
| 19:11:51.791 | Triage avviato e poi completato | `ses_d704843caffeeuZAW5dy66Fct3` |
| 19:12:42.69 | Avvio parallelo Research m1 e m2 | m1 `…eVLHLD1…`, m2 `…dv56Gz…` |
| 19:12:47.805 / 19:12:49.415 | Updater idle dopo il dispatch / root emette secondo testo e va idle | root/Updater |
| **19:12:55.672 → 19:12:56.148** | **`websearch` di m2 fallita in 476 ms** (`Unable to search the web for ...`); form `Web Search` cancellato e failure CLI differito impostato | m2; CLI root |
| 19:12:59.153 → 19:13:00.201 | m2 esegue ancora `webfetch` (fallito) | m2 |
| 19:13:40.641 → 19:13:46.185 | m1 esegue `result_submit` con successo; artefatto sigillato `res_dd1a9b0584cf02c9e4e107e1` | m1 |
| 19:13:49.973 → 19:13:51.012 | **`validate_payload` di m2 fallisce con `Session WebSocket closed` (`provider.transport`)** | m2 |
| 19:13:50.963 | m1 idle `succeeded` | m1 |
| **19:13:50.981** | **Evento errore CLI** `Cancelled a request for input this run cannot answer: Web Search`; ritorno CLI con failure | root |
| 19:13:51.013 | Updater termina con `Step interrupted` (`aborted`) | Updater |

**Ordine D6 dimostrato:**

- La cancellazione del form Web Search (`o.failure` CLI) avviene intorno alle 19:12:55.8, **~54 s prima** dell'errore WebSocket di m2 (19:13:49.973).
- Tra i due eventi m2 esegue altri tool con successo/errore proprio, senza essere interrotto dalla cancellazione del form. Quindi **il WebSocket error non è causato dalla cancellazione Web Search**.
- La CLI non emette subito l'errore del form: lo emette quando il loop principale riesce a ritornare. Con `o.failure` già valorizzato, la condizione `if (o.failure) { ... return N }` restituisce la run senza attendere i job background; il primo evento di completamento job (m1 idle e chiusura del tool m2) sblocca quel ritorno. L'errore CLI riporta il failure Web Search, non il WebSocket error.
- La terminazione del server standalone della CLI abortisce Updater (`Step interrupted`) e impedisce a Updater/root di recuperare il risultato m1 già persistito, coordinare Writer o pulire lo staging.

## 3. Permessi, profili effettivi e modalità runtime

### 3.1 Corrispondenza tool / permesso / profili

Verificato con `opencode --standalone debug agents` in installazione standard isolata e con ispezione del sorgente embedded OpenCode 2.6.4:

- Tool: nome `websearch`, permission action `websearch`, risorsa = query; il tool esegue `assert({action:"websearch", resources:[query]})`.
- Regole effettive (policy base `* allow`, regole agente in coda, ultima vincente):

| Agente | `websearch` | `webfetch` | `question` |
|---|---|---|---|
| `MSFS-Research-SubAgent` | **allow** | allow | deny |
| `MSFS-Source-Scout` | **allow** | allow | deny |
| `OpenCode MSFS` | deny | deny | allow |
| `msfs-cache-updater` | deny | deny | allow |

Nessuna regola `ask` su `websearch`: il problema non è un permesso mancante/ambiguo né un `permission.asked`. Il form `Web Search` usa il canale `form.created` (input utente, non permesso).

### 3.2 Selezione provider verificata

- In sandbox isolata, dopo il boot del location, `GET /api/websearch/provider` restituisce i provider registrati: `exa`, `firecrawl`, `parallel`, `tavily`, `tinyfish` nel nostro ambiente (provider `opencode`/`claude-agent`/`perplexity` sono condizionali a connessione/config Console o credenziale). Senza `websearch.provider` configurato e senza scelta salvata, `g.default()` è falso e il tool richiede il form `Web Search` (`metadata.kind: "websearch.provider"`, campi `choice` allow/choose/disable; eventualmente secondo form `Choose a web search provider` con campo provider).
- `opencode.jsonc` accetta la configurazione supportata `{"websearch":{"provider":"exa"}}` (validata con `debug config` in XDG temporanea). Il plugin di configurazione V2 applica `websearch.provider` al default del servizio; `websearch: false` disabilita il tool. Il valore deve corrispondere a un provider effettivamente disponibile e autorizzato con credenziale valida.
- L'installer MSFS **non riscrive** `opencode.jsonc` (contratto M8): non esiste oggi un meccanismo installer che imposti il provider; va configurato dal Product Owner nell'ambiente gestito o nel test isolato.

### 3.3 Comportamento per modalità

- **CLI headless (`opencode run`, incluse run `--standalone` e run collegate a server con gestione form del client CLI):** al `form.created` non-`question` invia `form.cancel`, imposta il failure `Cancelled a request for input this run cannot answer: <title>` e non attende risposta. `--auto` non cambia questo ramo (gestisce solo `permission.asked`). Il tool risponde `Unable to search the web for <query>`. Il failure viene riportato a fine run o al primo ritorno del loop principale (in D4 dopo completamento; in D6 con exit prematuro e abort dei job).
- **Server API (`opencode serve`):** il server non cancella automaticamente il form; lo espone con eventi `form.created` e API supportate:
  - `GET /api/session/{sessionID}/form` e `GET /api/form` per i form pendenti;
  - `POST /api/session/{sessionID}/form/{formID}/reply` con `{"answer":{"choice":"allow"}}` oppure `{"answer":{"choice":"choose"}}` e poi risposta al form provider `{"answer":{"provider":"<id>"}}` (o `disable`).
  - Il tool attende la risposta fino a timeout di 1 minuto nel codice (`Web search cancelled` → errore generico `Unable to search the web...`); un client API conforme deve rispondere al form. Anche `POST /api/websearch` diretto richiede `providerID` o default configurato e, senza default, restituisce l'errore strutturato `websearch_provider_required`.
- **TUI/Desktop interattivo:** documentazione V2 e codice prevedono il form interattivo di selezione provider e la memorizzazione della scelta; non è stato eseguito un test runtime TUI/Desktop in M9.06 (resta **UNVERIFIED**). Non ci sono evidenze che TUI/Desktop soffra della cancellazione headless: è una limitazione del client non interattivo.

## 4. Interruzione del genitore/famiglia e gestione staging

**Evidenza D5 vs D6:**

- **D5:** `POST /api/session/{childID}/interrupt` interrompe il solo Scout figlio; il genitore resta attivo e riceve la notifica, recupera l'artefatto `scout_2081…` con `result_get(requestRef)` e riporta esplicitamente il parziale. Qui il recupero funziona perché il genitore non viene terminato.
- **D6:** il failure Web Search latente causa il ritorno della CLI e la chiusura del server standalone; root/Updater vengono terminati (`Updater: Step interrupted`). Conseguenze osservate:
  - **Artifact:** `res_dd1a9b0584cf02c9e4e107e1` (m1) resta persistito e integro nell'artifact store.
  - **Staging/checkpoint:** restano in `user/staging` `extracts/cord_extract_01.md`, `extracts/dump_declog.txt`, `inventory/dump_inventory.json`; runtime invariato, nessuna `runtime/.cache_staging`; cache invariata.
  - **Recupero/duplicazione:** Updater non ha occasione di eseguire il recupero `result_get` né il cleanup; non si è osservata duplicazione di m1 (nessun nuovo dispatch dopo l'abort), ma non esiste una prova di ripresa end-to-end.
  - **Cleanup:** il cleanup è affidato al prompt Updater (`Remove-Item` su `{{STAGING}}`), quindi non è deterministico se il processo viene terminato; inoltre l'allowlist shell usa il testo `Remove-Item`, che su Linux non è un eseguibile bash (su questa macchina esiste `pwsh`, ma il comando nudo `Remove-Item` non è verificato come eseguibile nella shell usata da OpenCode). Questo non è la causa dell'abort D6, ma rende il cleanup prompt-only fragile.

**Valutazione:** l'API `session.interrupt` non espone un'interruzione ricorsiva della famiglia (interrompe la sessione indicata; esistono `GET /api/experimental/job` con `descendants` e `POST /api/experimental/job/{id}/cancel` sperimentale per i job, usato dalla CLI per l'abort). La terminazione del processo/server elimina il genitore senza recovery automatico. Non esiste oggi un meccanismo deterministico di resume/cleanup del checkpoint dump: preservare staging e artifact è corretto; cancellare indiscriminatamente staging dopo un'interruzione sarebbe errato.

## 5. Correzioni deterministiche proposte (per review, non implementate)

1. **Capability Web Search per ambienti headless (correzione mirata, senza ampliare permessi):**
   - Se Web Search deve essere disponibile in CLI headless, configurare esplicitamente `websearch.provider` in `opencode.jsonc` (ambiente isolato o configurazione utente gestita) con un provider disponibile e una credenziale valida scelta dal Product Owner; verificare con `GET /api/websearch/provider` e, senza LLM, con un test diretto del provider/`POST /api/websearch` se disponibile. Non modificare le regole `websearch: allow` di Research/Scout (già corrette) e non usare `--auto`.
   - In alternativa, se Web Search non è necessario/fornito nell'ambiente target, disabilitarlo esplicitamente con `"websearch": false` (o lasciarlo non disponibile) e fallire in preflight con messaggio chiaro; non lasciare che un tool `websearch` parta in headless senza provider configurato.
   - Aggiungere un preflight deterministico (script/test harness, senza nuovo agente) che verifichi profili effettivi + provider configurato/disponibile prima di avviare run che possono chiamare Web Search; per il server API il client di test deve rispondere ai form `websearch.provider` oppure usare un default configurato.
2. **Interruzione famiglia e ripresa dump senza dipendere dal prompt:**
   - **Non** eseguire cleanup automatico su run interrotta/fallita: mantenere `user/staging` (extract/digest/inventory) e artifact sigillati come checkpoint di ripresa; nessuna cancellazione indiscriminata.
   - Deterministico lato motore/harness (da approvare): un lettore di stato del checkpoint da inventory + artifact registry per `requestRef`, che elenchi item già completati/ref e permetta alla run di ripresa di riusare i risultati validi senza duplicare dispatch; un cleanup guardato che rimuova solo i transienti dichiarati **dopo** receipt Writer completato + cache validata, mai su interruzione. In assenza di modifica al motore, il test harness deve preservare staging e verificare il resume; il prompt Updater può essere aggiornato solo dopo review e non come unica garanzia.
   - Per l'abort controllato usare l'API supportata (`session.interrupt` sui figli rilevanti e/o `job.cancel` sperimentale con `descendants`, oppure terminazione del processo server come fault test) e verificare gli effetti senza assumere che il modello esegua cleanup.

## 6. Piano minimo di verifica proposto (nessuna invocazione eseguita; richiede autorizzazione esplicita)

**Fase 0 — preflight deterministico senza LLM (già in parte eseguito in M9.06):**
- In XDG isolata con installazione standard: `debug agents`/API `/api/agent` conferma `websearch allow` per Research/Scout; `GET /api/websearch/provider` elenca i provider; `debug config` conferma `websearch.provider` o `websearch:false`; verificare assenza di form pendenti/credenziali esposte.

**Fase 1 — chiarire Web Search nella catena autorizzata Research/Scout (solo dopo autorizzazione):**
- **W1 — CLI headless con provider configurato (1 invocazione top-level):** sandbox isolata con provider scelto/configurato (credenziale solo in ambiente temporaneo); `OpenCode MSFS` delega un solo `MSFS-Source-Scout`/`MSFS-Research-SubAgent` con brief che richiede esclusivamente una singola `websearch` (nessun `webfetch`, cache, shell o altro tool). Asserzioni: nessun `form.created`/`Cancelled a request for input`, `websearch` completa o restituisce errore provider esplicito (non cancellazione form), exit code `0`, nessun `WebSocket closed`, nessuna scrittura cache; risultato/limite riportato. Se il provider manca di credenziale, il test si ferma e si classifica come configurazione provider, non come permesso.
- **W2 — Server API senza default, client che risponde al form (1 invocazione top-level, se necessaria):** `opencode serve` isolato; stesso brief minimale; il client di test rileva `form.created` (`title: Web Search`, `metadata.kind: websearch.provider`) e risponde via `POST /api/session/{id}/form/{formID}/reply` (`allow` o `choose` + provider); verifica che il tool prosegua e che il form provider sia gestito, distinguendo il comportamento server/API da quello CLI headless. Senza risposta, documentare il timeout di 1 minuto e l'errore del tool.
- **W3 — TUI/Desktop isolato (opzionale, prova del Product Owner; richiede autorizzazione):** in configurazione XDG isolata senza provider preconfigurato, eseguire la stessa richiesta Web Search in TUI/Desktop interattivo; verificare visualizzazione del form, scelta provider, memorizzazione e ricerca riuscita. Serve a distinguere una limitazione headless da un difetto del prodotto; non usare configurazione globale né cache operativa.

**Fase 2 — solo dopo chiarimento Web Search e nuova review/autorizzazione:**
- **F1 — interruzione controllata dell'intera famiglia e ripresa:** fixture dump M9 in `opencode serve` isolato, checkpoint CP1–CP3 pre-approvati; attendere che almeno un Research abbia sigillato un `resultRef` e che l'inventario/staging esistano; interrompere tutta la famiglia (API figli/job + root o terminazione server come fault); asserire artefatti sopravvissuti, staging preservato, nessuna cancellazione indiscriminata, cache invariata, nessun risultato duplicato; avviare una sessione di ripresa controllata che legga checkpoint/artefatti, riusi i `requestRef` già validi senza nuovo dispatch, completi o dichiari i limiti e applichi solo se autorizzato; verificare cleanup solo dopo receipt/validazione.
- **E1 — dump end-to-end M9:** solo dopo F1/W1/W2 soddisfacenti e autorizzazione esplicita, rieseguire il dump con prompt/fixture/timeout M9, verificando report finale, Writer/apply atomico, cache validata, cleanup transienti e assenza di errori Web Search/WebSocket.
- Budget indicativo minimo: **W1 = 1**, **W2 = 1 (se necessario)**, **F1 = 1**, **E1 = 1** invocazioni top-level (più eventuale prova interattiva W3 del Product Owner), nessun retry automatico, stop su fallimento. Nessuna esecuzione prima di autorizzazione esplicita.

## 7. Ipotesi residue e limiti

- La disponibilità reale di un provider Web Search con credenziali/quote nell'ambiente Product Owner non è stata verificata (nessuna chiamata di ricerca o LLM in M9.06; solo catalogo provider e configurazione). La correzione `websearch.provider` va scelta e verificata con il provider effettivamente disponibile.
- La causa dei `Session WebSocket closed` resta **non determinata** e separata dalla cancellazione Web Search: in D6 m2 ha continuato ~54 s e altri tool dopo la cancellazione; l'errore è avvenuto su `validate_payload`. Servono logging trasporto/riproduzione dedicata; non attribuire automaticamente al provider né assumere transitorietà.
- Il comportamento TUI/Desktop non è stato esercitato in M9.06; resta UNVERIFIED.
- L'interruzione dell'intera famiglia e il resume deterministico del checkpoint non sono stati eseguiti: D5 copre il figlio interrotto con genitore attivo; D6 copre l'abort del processo con genitore terminato ma senza ripresa. Le correzioni proposte in §5 sono da approvare prima di implementazione.

## 8. Igiene

- 0 nuove invocazioni LLM; nessun prompt/codice/configurazione operativa modificato; nessuna installazione globale; nessun commit/push/merge; nessun Browse; cache operativa invariata `55455c41…` (validatore `OK`); Triage invariato `eaac2d06…`; report M9 precedenti preservati.
- Probe eseguiti in XDG temporanea isolata (installazione standard di verifica, `debug agents/config`, server `serve` senza prompt, `GET /api/websearch/provider`, verifica schema config, ispezione sorgente embedded 2.6.4); credenziali temporanee importate solo in sandbox e rimosse; sandbox eliminate a fine analisi.
