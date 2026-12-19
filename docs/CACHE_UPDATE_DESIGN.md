# DRAFT — Contratto di aggiornamento della knowledge cache (CP03.01, revisione consolidata)

**Stato: DRAFT, non vincolante — in attesa della review finale congiunta.**
**Data: 19 dicembre 2026 · Baseline: [`docs/AUDIT.md`](AUDIT.md), [`docs/BEHAVIORAL_AUDIT.md`](BEHAVIORAL_AUDIT.md).**

Il documento consolida `docs/CACHE_UPDATE_DESIGN.md` con le revisioni della review: separazione tra decisione semantica, esecuzione deterministica e coordinamento software; automazione dei metadati; batch senza conflitti artificiali; eccezioni legacy; applicazione ordinaria vs strutturale; recovery integrato; contratti efficienti; valutazione delle interfacce agentiche OpenCode V2. Non è implementazione e non modifica cache, agenti o configurazioni. I nomi di campi, comandi e strumenti sono proposte contrattuali.

## 1. Architettura, responsabilità e coordinamento

### 1.1 Tre livelli

| Livello | Decide/esegue | Ruoli coinvolti |
|---|---|---|
| **Decisione semantica** | Che cosa è vero, che cosa integrare, come deduplicare, quali relazioni/eccezioni decidere, quale autorizzazione richiedere | Research, Writer, Updater (con utente) |
| **Esecuzione deterministica** | Trasformare una decisione già presa in una cache valida e recuperabile | Utility Python |
| **Coordinamento deterministico** | Verificare condizioni di avanzamento, conteggi, stati, staging, precondizioni, batch, lock, recovery, ricevute | Utility Python |

Ogni sequenza le cui condizioni di avanzamento sono verificabili programmaticamente appartiene all'utility. Gli agenti non concatenano fasi manuali, non ricalcolano hash, non verificano journal e non fanno polling. L'utility non decide contenuti, non risolve ambiguità e non esegue comandi arbitrari.

### 1.2 Matrice delle responsabilità

Natura: **S** semantica; **D** deterministica; **M** mista con confine esplicito. Le righe con “nessuna” indicano garanzie già possedute dal ruolo che non vanno spostate.

| Responsabilità | Oggi | Proposta | Natura | Garanzie da preservare | Rischio/regressione |
|---|---|---|---|---|---|
| Classificazione richiesta A/B/C, perimetro e approvazione strutturale | Updater | **Updater** | S | A verbatim; B verificato; C mai autorevole; struttura solo con consenso umano | Spostarla in utility o Writer toglie la garanzia di autorità |
| Interazione utente, checkpoint, esempi e richiesta di decisioni | Updater | **Updater** | S | Decisione umana esplicita; nessuna approvazione extra per operazioni ordinarie già autorizzate | Nessuna; l'utility non presume di provare l'identità dell'approvatore |
| Ricerca, verifica, fonti, status, confidence, contraddizioni | Research/Planner/Scout | **Research** (per il flusso cache) | S | Catena delle fonti; status onesto; nessuna scrittura in cache | Formalizzare il payload senza perdere fonti e limiti |
| Deduplica, riconciliazione, categoria, titolo, claim finale, merge, relazioni, note | Writer | **Writer** | S | Una entry una casa; update prima di insert; nessuna cancellazione; decisioni motivabili | L'utility deve fornire viste e candidati, non decidere similarità |
| Decisione sui conflitti/ambiguità non risolvibili deterministicamente | Writer/Updater | **Writer** emette `semantic-exception`; **Updater** decide con l'utente | M | Conflitto non nascosto; `unknown` esplicito | Eccezione strutturata, non testo libero |
| Generazione metadati tecnici, ID nuovi, hash, timestamp operativi, snapshot, conteggi, impronte, nomi staging | Agenti/script | **Utility** | D | Determinismo; ID immutabili; nessun dato tecnico compilato a mano | Non lasciare `payloadSha256`, `opId`, `changeSetId` o hash di base al modello |
| Preparazione del change-set e delle operazioni | Writer con edit testuali | **Writer** redige il contenuto semantico; **Utility** valida e sigilla | M | Tutti i campi obbligatori; operazioni tipizzate; nessun testo JSON da copiare | Schema incompleto perderebbe capacità del Writer |
| Diritto di applicazione | Writer/Updater con edit | **Writer** applica le operazioni ordinarie; **Updater** applica le strutturali dopo consenso; Research/Scout nessuna capability di applicazione | M | Separazione ordinario/strutturale; niente applicazioni da Research | Enforcement effettivo da verificare nella fase dedicata ai permessi V2; il grant/hash non è prova d'identità |
| Esecuzione della sequenza: validazione, preparazione, backup, snapshot ID, patch, pre/post-validazione, lock, journal, chiusura | Writer/Updater con molti comandi | **Utility** in una sola operazione ordinaria | D | La sequenza deve essere interna al software, non una sequenza di invocazioni LLM | Se l'utility espone passi obbligatori all'agente, sposta complessità invece di ridurla |
| Formato del JSON e modifiche materiali | Writer con `edit` testuale | **Utility** con patch a intervalli | D | Byte esterni invariati; ordine; encoding; nessuna riformattazione globale | Un parser/re-dump rompe il requisito; servono test golden |
| Validazione del payload, precondizioni, riferimenti, conflitti tra operazioni | Implicita nel prompt | **Utility** | D | Rifiuto prima di mutare; errori indicizzati | Un validatore permissivo lascia invarianti al modello |
| Backup, snapshot ID prima/dopo, diff ID, rollback, journal | Writer/Updater/script | **Utility** | D | Base recuperabile per edizione; nessun ID perso; backup non globale | Il backup unico `.bak` e lo staging condiviso sono fragili (D2) |
| Ciclo di vita e stato dell'edizione | rename/glob/inventario | **Utility**; agenti leggono solo ricevute sintetiche | D | `ready`≠`applied`≠`validated`≠`completed`; nessun completamento prima dei gate | Il rename `flushed_*` non deve più essere un segno di successo |
| Edition Trail, cross-reference, related, risoluzione open question | Writer/Updater con edit testuali | **Writer** decide il significato; **Utility** inserisce atomicamente | M | Trail ordinato, relazioni coerenti, open question conservata, vecchie righe intatte | Non lasciare blocchi JSON manuali; la granularità del trail è aperta |
| Batch, conteggi, verifica stati, riconciliazione staging, condizione di flush | Updater con glob/letture/status manuali | **Utility** per stato e coordinamento deterministico; **Updater/Writer** per decisioni semantiche | D + M | Nessuna attesa artificiale; ultimi item completabili; ready non persi; nessun polling | Non spostare nell'utility la scelta di cosa ricercare o di come conciliare semanticamente |
| Lock, concorrenza, idempotenza, replay, recovery | Disciplina nei prompt | **Utility**; integrazione automatica nel normale apply | D | Un solo scrittore; transazione precedente riconciliata; mai sovrascrivere cache estranea | L'agente non deve coordinare lock/journal/ripristini; l'eccezione va escalata solo se non deterministica |
| Ricerca/resoconto verso utente, proposta d'azione e report | Updater/Writer | **Updater** riceve solo riferimenti/esiti sintetici; **Writer** accede direttamente ai dati necessari | M | Nessun payload integrale ritrasmesso senza necessità | Evitare che l'Updater diventi un passacarte di JSON e contesto |
| Trasporto interfaccia agentica | Non definito; shell/script | **Utility** motore unico; interfaccia agentica da scegliere (§6) | D | Nessuna logica duplicata; permessi verificabili; nessun esecutore generico | CLI, plugin o MCP non devono cambiare le garanzie del motore |

L'Updater resta il proprietario della conversazione e delle autorizzazioni; il Writer resta il decisore dell'integrazione semantica; l'utility possiede l'unica verità operativa su transazioni e stato.

## 2. Contratti e automazione dei metadati

### 2.1 Separazione tra campi del modello e campi del software

| Forniti dall'agente (contenuto semantico) | Generati e gestiti dall'utility (non compilati dall'agente) |
|---|---|
| Fatti, claim, fonti, status/statusValues, confidence, contraddizioni, limiti | `contractVersion` effettivo, schema/normalizzazione, `payloadSha256` |
| Scelta di categoria per nome, titolo nuovo, operazioni tipizzate, campi cambiati | `changeSetId`, `opId`, ID di richiesta/batch/staging, nomi di file e directory |
| Note di `related`, motivazioni delle decisioni, sommari di Edition Trail e data editoriale | UUIDv5 delle nuove entry (calcolato dal titolo), piece tecniche di link, `title` derivato dei cross-reference |
| Riferimento all'autorità A e testo esatto della richiesta A (fornito una volta dall'Updater) | Hash di base, hash delle entry target, impronte, conteggi, `expectedCacheSha256`, `afterSha256`, snapshot ID |
| Eventuali scelte fra opzioni di eccezione | Timestamp operativi, PID/host, lock e metadati di journal, backup, archivio, ricevuta, dettagli diagnostici |

I payload degli agenti sono quindi **draft semantici**, non documenti di protocollo completi. L'utility accetta un draft, genera internamente il payload sigillato, assegna l'identificativo, calcola le precondizioni dalla vista fornita, esegue e restituisce una ricevuta. Per evitare che l'agente debba calcolare hash ma conservi il controllo contro dati stantii, l'utility espone una **vista di lettura** con un identificativo opaco (`viewRef`): il Writer compone le operazioni su quella vista; l'apply verifica internamente che la cache live corrisponda alla vista e alle entry target. I riferimenti a entry esistenti sono UUID già letti, non stringhe calcolate.

### 2.2 Famiglie di payload e flusso sintetico

| Payload | Produttore → consumatore | Contenuto minimo | Uso |
|---|---|---|---|
| `update-request` | Updater → motore/Writer | contratto A/B/C, obiettivo, fonti di input, testo esatto A se presente, approvazioni già esistenti | Registra la richiesta; l'Updater riceve un riferimento sintetico |
| `research-result` | Research → motore/Writer | findings con claimDraft, status/statusValues, confidence, evidenze/fonti, contraddizioni, limiti, osservazioni cache | Scritto una volta; l'Updater riceve solo riferimento, conteggi, flag e sintesi |
| `change-set` | Writer → motore | vista di lettura, contratti sorgente, stato A referenziato, operazioni semantiche, righe trail, decisioni | Unico input dell'apply ordinario; l'Updater riceve solo l'esito sintetico |
| `semantic-exception` | Writer → Updater/utente | codice, domanda breve, opzioni con effetto | Solo per ambiguità che richiede giudizio o consenso |
| `structural-request` | Writer/Updater → Updater/utente → motore | operazioni strutturali semantiche + riferimento all'approvazione presa dall'Updater | Applicata solo dal percorso strutturale autorizzato |
| `operation-receipt` | Motore → agenti/TUI/GUI | stato compatto, ID nuovi/modificati, conteggi, flag, errore/eccezione, riferimento ai dettagli | Decisione successiva senza caricare diagnostica completa |

### 2.3 `change-set` semantico (proposta)

Campi forniti dal Writer: `contract` = `change-set`, `sourceContracts[]`, `viewRef`, `date`, `editionTrail[]` (righe `{date, summary}` in ordine più recente→più vecchio; possono essere più righe per conservare la granularità per entry), `operations[]`, `decisions[]`, `authorityRef` per le operazioni A collegate, `approvalRef` per le strutturali. L'utility aggiunge tutto il resto. `research-result` contiene `requestRef`, `findings[]`, `contradictions[]`, `cacheObservations[]`, `limitations[]`; i campi tecnici sono generati dal motore. Nessun payload contiene credenziali o conversazioni complete.

Regole: operazioni sullo stesso campo/entry sono rifiutate se non composte esplicitamente; nessuna cancellazione di entry; `kind: "openQuestion"` resta tale anche dopo la risoluzione; i riferimenti sono sempre UUID; i titoli dei cross-reference sono derivati dall'entry home; un'autorità A è copiata verbatim dal testo registrato nella richiesta, non ritrasmessa dal Writer.

### 2.4 Catalogo operazioni e confine automatico/giudizio

| Operazione (tutta la semantica è nel draft) | Parametri semantici | Giudizio | Applicazione automatica dopo validazione |
|---|---|---|---|
| `entry.insert` | categoria per titolo live, entry completa (16 campi; `id` assente perché generato da UUIDv5 del titolo), eventuale `insertAfterId` | Titolo, claim, status, fonti, categoria, confidence, note | Verifica schema/UUID/categoria/referenze; inserisce nella posizione dichiarata |
| `entry.update` | `entryId`, `changes` dei soli campi mutabili, `updated:{date,note}` | Quali campi e nuovo testo | Conserva campi non nominati/ID/titolo/kind/added; verifica vista e precondizione |
| `entry.merge` | nuova entry, `supersedes[]`, eventuali aggiornamenti dichiarati delle vecchie | Se e come unire, vecchi ID | Inserisce nuova entry, verifica supersedes, conserva le vecchie, nessuna cancellazione |
| `crossReference.add` | `entryId` home, categoria secondaria | Merito del rimando | Deriva il titolo verbatim, verifica categoria diversa/no duplicati, inserisce |
| `related.add` | due `entryId`, `note` | Perché sono correlate | Verifica esistenza/no auto-link/nota, inserisce senza duplicati identici |
| `openQuestion.resolve` | `questionId`, status/fonti/resolved/confidence, eventuale update owner | Se risolta e quali campi | Conserva entry e kind, applica risoluzione e owner update atomici |
| `entry.retitle` | `entryId`, nuovo titolo, `approvalRef` | Nuovo titolo e impatto | **Solo percorso strutturale**; conserva UUID storico, aggiorna riferimenti previsti |
| `category.add` / `category.rename` / `category.reorder` / `category.remove` | titolo/posizione/ordine; `approvalRef` | Decisione strutturale e approvazione umana | **Solo percorso strutturale**; rinumera/riordina in modo coordinato; remove rifiuta categorie non vuote in v1; mai ricalcolo UUID |

`related.remove`, `crossReference.remove`, riparazioni relazionali e cancellazioni di entry non sono operazioni automatiche v1: eventuali rimedi richiedono una decisione aperta esplicita (§9). Le righe `editionTrail` sono inserite dall'utility in testa all'array esistente; il Writer non scrive mai il blocco JSON.

**Chiarimento M2 (review esterna):** per `entry.merge`, eventuali decisioni semantiche sulla categoria di destinazione spettano al Writer; il motore può derivare la destinazione soltanto quando questa è determinabile senza ambiguità.

## 3. Esempi rappresentativi

Gli esempi sono illustrativi, non fatti MSFS. Omettono i campi generati dall'utility; i payload completi saranno definiti da uno schema validabile solo dopo la review.

### 3.1 `research-result` essenziale (contratto C)

```json
{
  "contract": "research-result",
  "requestRef": "work-item-03",
  "findings": [
    {
      "claimDraft": "Illustrative claim verified against the local SDK and official docs.",
      "evidence": [
        {"source": "local SDK file.py:54", "snippet": "example excerpt"},
        {"source": "official docs URL", "snippet": "example excerpt"}
      ],
      "status": "`fact (cited)`",
      "statusValues": ["fact (cited)"],
      "confidence": null,
      "notes": "No source-stated confidence.",
      "flags": []
    }
  ],
  "contradictions": [],
  "cacheObservations": [{"entryId": "00000000-0000-0000-0000-000000000000", "title": "Example candidate", "match": "candidate-update"}],
  "limitations": ["Example payload only."]
}
```

### 3.2 `change-set` ordinario multi-operazione con trail per entry

Un unico apply atomico contiene più operazioni compatibili e più righe di trail; non richiede hash, ID tecnici o conteggi da parte del Writer.

```json
{
  "contract": "change-set",
  "sourceContracts": ["C"],
  "viewRef": "view_01JFROMUTILITY",
  "date": "2026-12-19",
  "editionTrail": [
    {"date": "2026-12-19", "summary": "Research edition (source C): clarified the example update."},
    {"date": "2026-12-19", "summary": "Research edition (source C): added one illustrative entry."}
  ],
  "operations": [
    {
      "type": "entry.insert",
      "category": "Example Category A",
      "insertAfterId": null,
      "entry": {
        "title": "Example entry — illustrative only",
        "kind": "entry",
        "claim": "Illustrative claim; not a verified cache fact.",
        "status": "`fact (cited)`",
        "statusValues": ["fact (cited)"],
        "confidence": null,
        "sources": ["illustrative source"],
        "user": null,
        "added": "2026-12-19",
        "updated": null,
        "resolved": null,
        "supersedes": [],
        "related": [],
        "tags": ["example"],
        "_notes": "Example only."
      }
    },
    {
      "type": "entry.update",
      "entryId": "00000000-0000-0000-0000-000000000000",
      "changes": {
        "status": "`fact (cited)` + `inferred`",
        "statusValues": ["fact (cited)", "inferred"],
        "sources": ["official docs URL", "local SDK file.py:54"],
        "updated": {"date": "2026-12-19", "note": "Clarified the example scope."}
      }
    },
    {
      "type": "entry.merge",
      "supersedes": ["00000000-0000-0000-0000-000000000001"],
      "newEntry": {
        "title": "Merged example entry — illustrative only",
        "kind": "entry",
        "claim": "Consolidated illustrative claim.",
        "status": "`empirical`",
        "statusValues": ["empirical"],
        "confidence": "low",
        "sources": ["community source"],
        "user": null,
        "added": "2026-12-19",
        "updated": null,
        "resolved": null,
        "supersedes": ["00000000-0000-0000-0000-000000000001"],
        "related": [],
        "tags": ["example"],
        "_notes": null
      }
    },
    {"type": "crossReference.add", "entryId": "00000000-0000-0000-0000-000000000000", "category": "Example Category B"},
    {"type": "related.add", "entryId": "00000000-0000-0000-0000-000000000002", "targetEntryId": "00000000-0000-0000-0000-000000000003", "note": "Same example mechanism; cross-check kept."},
    {
      "type": "openQuestion.resolve",
      "questionId": "00000000-0000-0000-0000-000000000004",
      "resolution": {"status": "`fact (cited)`", "statusValues": ["fact (cited)"], "sources": ["official docs URL"], "resolved": "2026-12-19", "confidence": null},
      "owningEntryUpdate": {"entryId": "00000000-0000-0000-0000-000000000005", "changes": {"_notes": "Example resolution linked to the owning entry."}}
    }
  ],
  "decisions": [
    {"operation": "entry.update", "reason": "The existing example entry covers the same fact; update in place."},
    {"operation": "entry.merge", "reason": "Superseded wording kept for history; no deletion."}
  ],
  "authorityRef": [],
  "approvalRef": []
}
```

### 3.3 Richiesta autorevole A e modifica strutturale

La richiesta A registra una sola volta il testo esatto del maintainer; il change-set lo referenzia, e l'utility lo copia nel campo `claim` e impone lo status autorevole senza che il Writer lo trascriva. La contraddizione resta in `contradictions[]` della ricerca e nel sommario del trail, non modifica il testo A.

```json
{
  "contract": "update-request",
  "requestedContract": "A",
  "scope": "Maintainer clarification",
  "authority": {
    "authorityRef": "auth-maintainer-001",
    "exactClaim": "Exact wording supplied by the maintainer in the conversation.",
    "flaggedConflicts": ["Research evidence conflicts in one scenario; recorded in report/trail, claim preserved."]
  }
}
```

```json
{
  "contract": "change-set",
  "sourceContracts": ["A", "C"],
  "viewRef": "view_01JFROMUTILITY",
  "date": "2026-12-19",
  "editionTrail": [{"date": "2026-12-19", "summary": "Maintainer authoritative correction; research contradiction flagged without altering the claim."}],
  "operations": [
    {"type": "entry.insert", "category": "Example Category A", "authorityRef": "auth-maintainer-001", "entry": {"title": "Example authoritative claim — illustrative only", "kind": "entry", "claim": {"fromAuthority": "auth-maintainer-001"}, "status": "`user-typed (authoritative)`", "statusValues": ["user-typed (authoritative)"], "confidence": null, "sources": ["maintainer statement"], "user": null, "added": "2026-12-19", "updated": null, "resolved": null, "supersedes": [], "related": [], "tags": [], "_notes": "Contradiction flagged."}}
  ],
  "authorityRef": ["auth-maintainer-001"],
  "approvalRef": []
}
```

```json
{
  "contract": "structural-request",
  "approvalRef": "approval-ui-reference",
  "editionTrail": [{"date": "2026-12-19", "summary": "Structural edition: added an approved example category."}],
  "operations": [
    {"type": "category.add", "title": "Example New Category", "afterCategory": "Example Category A", "reserved": "Reserved for example entries."}
  ]
}
```

**Chiarimento M6.01 (parità legacy Contract-A per correzioni esistenti).** Anche `entry.update` può portare l'`authorityRef` della specifica operazione: il motore verifica il registro locale, materializza in `changes.claim` il claim esatto registrato (placeholder documentato `{"fromAuthority": "<authorityRef>"}` o stringa esatta) e richiede lo status `user-typed (authoritative)`; preserva l'identità della entry, i campi non nominati, le relazioni e le righe storiche del trail, mentre `updated` e le righe di trail restano contenuto semantico del draft. L'autorità è valutata per operazione (mai concessa dall'`authorityRef` di batch) e un contratto ordinario non può alterare claim/status di una entry autorevole. `entry.merge`/supersedes autorevoli restano fuori da questo chiarimento e richiedono una decisione contrattuale del Product Owner.

`approvalRef` è un riferimento al consenso umano esplicito raccolto dall'Updater, non una prova crittografica d'identità; CP04.00 esclude l'infrastruttura crittografica e richiede un record locale di approvazione legato all'operazione, fail-closed in assenza e non soddisfatto da `--auto` (dettagli e limiti residui in `PERMISSION_DESIGN.md` §4). La verifica effettiva dell'enforcement appartiene alla fase permessi/plugin OpenCode V2 della roadmap. Un errore di validazione o un'eccezione restituisce un oggetto conciso, con dettagli recuperabili a richiesta:

```json
{
  "contract": "operation-receipt",
  "ok": false,
  "state": "escalated",
  "code": "E_BASE_CONFLICT",
  "message": "Cache changed since the selected view; nothing was applied.",
  "action": "Writer must re-integrate on a fresh view; no automatic rebase.",
  "detailsRef": "diag_01J...",
  "next": "semantic-decision"
}
```

## 4. Ciclo di vita, batch, concorrenza e recovery

### 4.1 Una sola operazione ordinaria

L'agente invoca **una volta** l'operazione di applicazione ordinaria con il draft semantico. Internamente il motore esegue in modo atomico e transazionale: validazione schema/operazioni, acquisizione lock con attesa limitata, rilevazione e recovery automatico di eventuali transazioni incomplete, confronto con la vista/precondizioni, preparazione del payload sigillato e stato `ready`, backup e snapshot ID, generazione della cache proposta in file temporaneo, pre-validazione completa, registrazione durevole dell'hash del risultato atteso, swap atomico, post-validazione e diff ID, stato `validated`→`completed`, archiviazione/pulizia dei propri transienti, ricevuta. `prepare`, `validate-payload`, `inspect`, `diagnostics`, `recover` restano disponibili per test, amministrazione o richiesta diagnostica, ma non sono passi obbligatori del flusso ordinario.

### 4.2 Stati interni e ciò che vede l'agente

| Stato interno | Significato | Visibilità |
|---|---|---|
| `ready` | Draft validato e sigillato; base/vista verificata; staging per edizione creato | Solo diagnostica; non è un'esito per l'utente |
| `applying` | Lock acquisito; backup/snapshot creati; scrittura del temporaneo in corso | Interno |
| `applied` | Cache live sostituita atomicamente; validazione finale non ancora conclusa | Interno |
| `validated` | Post-validazione e diff ID superati | Interno |
| `completed` | Edizione chiusa, ricevuta stabile, transienti archiviati/puliti | **Unico esito positivo restituito all'agente** |
| `rolled_back` / `escalated` | Ripristino completato oppure eccezione che richiede decisione umana/semantica | Ricevuta sintetica con `code`, `action`, `detailsRef` |

`ready` non è applicato; `applied` non è valido; `completed` richiede i gate. L'agente non deve chiamare `status` ripetutamente, interpretare file `flushed_*`, cancellare ready o coordinare il recovery.

### 4.3 Recovery deterministico e persistenza

Prima di qualunque nuova scrittura l'utility controlla il proprio journal, indipendentemente da eventuali richieste dell'agente, e riconcilia automaticamente ogni transazione incompleta:

- **Lock effettivo vs metadati**: il lock è un lock del sistema operativo, valido solo finché il processo lo detiene; PID/host/timestamp/journal sono metadati persistenti di diagnosi e non vengono usati come prova di lock. L'attesa per il lock è limitata e interna; un lock non ottenibile entro il limite produce una ricevuta concisa, non un polling agentico.
- **Hash del risultato atteso**: è scritto durevolmente prima dello swap del file live. Dopo un crash l'utility confronta la cache con base e risultato atteso:
  - cache ancora base → nessuna mutazione: temporanei eliminati, stato torna `ready`/`failed`, il replay può ripartire;
  - cache uguale al risultato atteso → transazione `applied` incompleta: completa post-validazione/ID-diff, oppure ripristina la base se fallisce, e chiude;
  - cache uguale né a base né a risultato atteso → `escalated`/quarantena, nessuna sovrascrittura, dettagli a richiesta per decisione umana;
  - transazione già `validated`/`completed` → completa la chiusura o restituisce la stessa ricevuta al replay.
- **Blocco delle nuove scritture**: finché una transazione precedente non è riconciliata, nessun nuovo apply procede; il recovery è tentato automaticamente quando deterministico. L'agente interviene solo per un'eccezione semantica o umana reale.
- **Replay/idempotenza**: l'utility calcola l'impronta del draft semantico e della vista; lo stesso payload già completato restituisce la ricevuta esistente senza duplicare entry/trail/backup. Un contenuto diverso con lo stesso riferimento o una cache non riconciliabile viene rifiutato con errore esplicito.
- **Batch e coda**: il motore tiene registro deterministico di work item, risultati, ready, applicati e completati; calcola conteggi e condizioni di flush e riconcilia lo staging. Le soglie numeriche non devono impedire il completamento degli ultimi elementi: non esiste un minimo che blocchi il flush finale; un'eventuale soglia può solo ottimizzare l'attesa della concorrenza, mai trattenere indefinitamente un batch. L'Updater non deve fare glob, conteggi o cicli di verifica.

### 4.4 Batch senza conflitti artificiali

Il percorso preferenziale è: **ricerca concorrente → il Writer consolida semanticamente i risultati compatibili in un unico change-set con più operazioni → l'utility applica il change-set atomicamente**. Così più entry condividono la stessa vista/base senza che il primo update invalidi l'hash globale degli altri; l'Edition Trail conserva una riga per entry logica all'interno dello stesso commit atomico. Se risultati o modifiche non sono semanticamente compatibili, il Writer emette eccezione o separa consapevolmente i change-set; l'utility non esegue rebase automatici che richiederebbero giudizio. Due change-set indipendenti sulla stessa base restano un conflitto dichiarato (`E_BASE_CONFLICT`), non un merge silenzioso.

### 4.5 Correlazione con criticità statiche ed evidenze

| Audit | Soluzione consolidata | Evidenza comportamentale | Verifica prevista |
|---|---|---|---|
| **D1** marker/gate | Stati interni posseduti dall'utility; `completed` solo dopo validazione; un solo apply restituisce la verità | S13 Writer max step a zero scritture, padre sostituitosi al Writer | Crash/ripresa in ogni fase, replay, cleanup solo completed/rolled_back |
| **D2** nome/backup/snapshot | ID/edizione/staging generati dall'utility; backup e snapshot per edizione; lock OS | S06/S08 `--ids > file` binari e 13 errori binary; staging condiviso | Concorrenza due processi, stems uguali, backup separati |
| **D3** sequenza, step cap | Sequenza interna in una chiamata; agente non orchestra comandi; ready persistente | 8 sessioni/9 messaggi a max step; S12 due riprese; S13 sostituzione | Interruzione fra fasi, nessun ready perso, trail atomico |
| **D4** validatore parziale | Validazione estesa pre/post con elenco invarianti in §5.3 | 75 validate: 70 exit0, 3 exit1, 2 errori; nessun malformed accettato noto | Suite negativa su nullabilità/types/references/trail/status/confidence |
| **D5** UUID legacy | Nuovi ID calcolati dall'utility; update per UUID; retitle strutturale non ricalcola; baseline immutabile | 10 UUID legacy noti non esercitati dalle sessioni; nessuna rigenerazione ammessa | Fixture 65 record + 10 UUID + retitle/update/insert |
| **D6** contratto ready/delta | Draft versionato a operazioni tipizzate; niente `oldString`/delta ambiguo; metadati generati | S13 Writer bloccato da permessi/troncamenti; S12 riparazione line-break | Schema positivo/negativo, update conservativo, errori indicizzati |
| **D7** autorità A | Testo A registrato una volta nella richiesta; Writer referenzia; utility copia e verifica status/claim | S08 gestisce A solo in vecchia modalità diretta; A→Research non esercitato | Test A contraddetto, A+C misto, claim/status intatti |
| **D10** trail/relazioni | Trail multi-riga inserito atomicamente dal change-set; riferimenti derivati; vecchie righe intatte | S13 trail inserito non presente nella cache corrente | Trail per entry, ordine, nessuna modifica storica, riferimenti coerenti |
| **D11** troncamento | Il Writer non copia JSON/claim dal read: l'utility applica valori esatti e espone viste/diagnostica a richiesta | 385 read troncati; S08 56/94; S13 helper `split_claims.py`; S12 line-break | Claim >2.000 caratteri e payload lunghi; nessuna ricostruzione manuale |
| **I1/I3/I4** letture, step, coordinamento | Un apply ordinario per change-set multi-operazione al posto di sequenze shell/edit/validate; Write consolidato | S08 28 validate/ids, 8 backup, 36 edit cache, 27 remove; S12/S13 blocchi su step/permessi | Benchmark di invocazioni, step, contesto, retry, letture (nessuna promessa quantitativa) |

## 5. Integrità, formato e compatibilità legacy

### 5.1 Requisiti della baseline

La baseline è `formatVersion` 2: 18 categorie, **65 record**, 47 righe di Edition Trail, 24 cross-reference, 77 related, 10 UUID storici non riproducibili dal titolo. I 65 record devono essere **conservati durante la migrazione**: nessuna perdita, nessuna cancellazione, nessuna riformattazione; i campi di record esistenti potranno naturalmente cambiare in seguito solo tramite un change-set autorizzato e validato. Gli UUID storici, il trail, le relazioni, la provenienza e la formattazione delle porzioni non interessate restano invariati.

### 5.2 Patch a intervalli e preservazione del documento

Il normale aggiornamento è un **patcher a intervalli sul documento originale**, non `json.load`→`json.dump`: rileva encoding/BOM/CRLF/LF/indentazione, localizza categorie/entry/array tramite path strutturali, produce edit locali per i soli membri dichiarati, inserisce con lo stile locale e verifica che ogni byte fuori dagli intervalli sia identico all'originale. Pre-valida la cache proposta in file temporaneo (schema, operazioni, riferimenti, UUID, ID diff, assenza di perdite); solo dopo lo swap atomico esegue la post-validazione sul file live. Un'eventuale riscrittura globale volontaria del documento è una migrazione formale separata, mai un effetto collaterale di un aggiornamento.

### 5.3 Invarianti validate

Oltre a JSON, chiavi top-level, numerazione categorie, UUIDv5 univoci, kind/categoria Open Questions, riserve/entries e risoluzione di tutti i riferimenti, la validazione estesa copre: tipi e nullability dei 16 campi obbligatori; forma di `editionTrail.rows`; `sources`/`related` array quando previsti; titolo dei cross-reference uguale al titolo verbatim della entry home; coerenza determinabile tra `status` e `statusValues`; regole di open question (entry conservata, `resolved`/fonti/status); nessuna cancellazione di entry; nessuna modifica a UUID/titolo/kind/added fuori dalle operazioni strutturali; nessuna riga di trail storica riscritta. Le invarianti semantiche (veridicità, completezza delle fonti) restano responsabilità di Research/Writer, non dell'utility.

### 5.4 Eccezione legacy `confidence: "medium"`

Nella baseline esiste un record con `confidence: "medium"`, non previsto dalla guida (`low`/`high`/null). Strategia esplicita:

- La cache **non viene modificata** e il validatore continua a considerare valida la baseline;
- l'utility mantiene un **registro di eccezioni legacy** generato dalla baseline congelata, composto da impronte esatte `(UUID entry, campo, valore attuale)`; per il caso noto è l'unica autorizzazione a preservare `medium` finché quel campo non viene toccato;
- il registro vale solo per uguaglianza esatta del valore baseline: nuove entry o nuovi insert/update che tentano `medium` vengono rifiutati (`E_LEGACY_WRITE`); nessun controllo legacy viene concesso per altri campi o per valori diversi;
- un aggiornamento autorizzato che modifica `confidence` deve usare `low`, `high` o `null`; la modifica **ritira definitivamente** l'eccezione per quel record (one-way grandfathering), impedendone il ripristino;
- un record legacy non toccato può essere aggiornato in altri campi senza obbligare a correggere `confidence`; la scelta di correggerlo è semantica/editoriale e non automatica;
- report e diagnostica mostrano le eccezioni legacy preservate; eventuali future eccezioni richiedono una revisione della guida e un aggiornamento esplicito del registro baseline, non una nuova autorizzazione implicita del Writer.

La stessa logica di impronte baseline si applica a qualsiasi altra non conformità storica che la review dovesse individuare, senza autorizzare violazioni future.

## 6. Utility, retrocompatibilità e valutazione delle interfacce agentiche

### 6.1 Unico motore Python e CLI

Un solo motore Python (stdlib dove possibile, dipendenze solo per adapter) espone moduli separati per schema, viste, patch, transazioni/journal, validazione, ID, staging, batch, diagnostica. La CLI multipiattaforma valida argomenti e percorsi, risolve una configurazione centralizzata (percorsi cache/staging/state/log, timeout lock, retention), non accetta comandi arbitrari né bypass dei permessi e restituisce JSON conciso. Nomi e comandi sono proposti: un'operazione ordinaria ad alto livello, una strutturale distinta, read/inspect views, diagnostica su richiesta. Le utility esistenti (`validate_cache`, `get_entry_id`, `show_ready`, declog, split, installer) restano compatibili come wrapper del motore o comandi legacy nella fase di transizione, preservando argomenti/exit code; nessuna logica duplicata. TUI/GUI e altri client usano lo stesso motore/contratto, non riimplementano regole.

### 6.2 Evidenze OpenCode V2 verificate

Consultata la documentazione ufficiale V2 (19 dicembre 2026): [Build plugins](https://opencode.ai/docs/build/plugins), [Plugin server](https://opencode.ai/docs/build/plugins/server), [Migrate plugins V1](https://opencode.ai/docs/build/plugins/migrate-v1), [Plugins](https://opencode.ai/docs/plugins), [Permissions](https://opencode.ai/docs/permissions), [MCP servers](https://opencode.ai/docs/mcp-servers). Punti rilevanti:

- **V2 plugin**: un plugin server usa `Plugin.define({ id, setup(ctx) })`; i tool si registrano con `ctx.tool.transform` sincrono con input JSON Schema e ritorno strutturato; i plugin locali si caricano da directory `.opencode/plugins/` o configurazione `plugins` (non dai file singoli configurati); le API V1 non sono eseguibili in V2 (`@opencode/plugin`); i permessi dei plugin tool sono valutati tramite `ctx.permission.assert` con azione/risorse definite dal plugin.
- **MCP V2**: i server locali stanno sotto `mcp.servers` con `type: "local"`, `command`, `cwd`, `disabled`; `codemode` è default true e i tool sono esposti come `<server>_<tool>` con azione permesso omonima; i permessi possono negare/nascondere tool senza scollegare il server; server globali dell'utente possono aggiungere catalogo/contesto; il session ID in `_meta` non è autenticazione.
- **Shell**: i permessi sono pattern sul comando grezzo prodotto dallo scanner; la raccomandazione ufficiale è usare allowlist strette; non esiste garanzia di schema strutturato dell'argomento prima dell'esecuzione.
- **Limite di verifica**: queste sono fonti documentali, non una prova runtime sul client/configurazione fusa. L'enforcement effettivo (azioni custom, visibilità per agente, allowlist shell) va verificato nella fase dedicata ai permessi V2.

### 6.3 Confronto delle strategie

| Criterio | CLI Python via shell | Custom tool plugin V2 | Server MCP locale |
|---|---|---|---|
| Invocazioni per aggiornamento ordinario | Una chiamata shell per apply, ma servono spesso scrittura file draft + invocazione; riuso della shell tool | Una tool call diretta con input strutturato; nessun passaggio file/shell nel workflow ordinario | Una tool call; stessa comodità del plugin, più setup del processo |
| Step agentici | Può richiedere 2+ step (draft+apply) se il payload è su file; il motore interno evita i passi manuali | Minimo: una chiamata apply con draft strutturato; diagnosi solo su richiesta | Minimo come plugin; eventuale attesa di startup/connessione |
| Contesto degli schemi | Nessuno schema tool aggiuntivo; istruzioni CLI nei prompt | Schemi JSON Schema dei pochi tool pertinenti, visibili agli agenti che possono usarli | Schemi e istruzioni server; Code Mode può raggruppare, ma il catalogo cresce; aggiunge MCP globali utente |
| Validazione input | Solo a runtime nel motore; errori shell/quoting possibili | Validazione JSON Schema + validazione motore; errori strutturati | Validazione protocollo + schema server; errori strutturati |
| Granularità permessi | Pattern sul comando shell; sensibile a path/quoter/allowlist (frizione storica 37 errori) | Azioni plugin dedicate (`cache_apply_ordinary`, `cache_apply_structural`, …) valutate da `ctx.permission.assert`; separazione ordinario/strutturale più netta | Azioni `<server>_<tool>` per tool; deny/hide documentati; separazione per tool |
| Esposizione per agente | Allowlist shell per agente; difficile nascondere lo schema ma niente schema | Tool distinti e permessi per agente; verifica di cosa è effettivamente nascosto dal catalogo da fare in fase permessi | Permessi per agente sui tool MCP; nomi globali/server condivisi |
| Distribuzione Windows/Linux | Python + script/launcher; quoting e path tra shell diverse | Serve package/plugin locale TypeScript + Python; dipendenza `@opencode/plugin` legata alla release V2; directory/config plugin | Serve server locale MCP + Python; avvio stdio, protocolli/versione MCP, timeout; configurazione server |
| Dipendenze e manutenzione | Minime; testabile con CLI | Aggiunge toolchain JS/TS e manutenzione API plugin; adattatore sottile obbligatorio | Aggiunge SDK/protocollo MCP e processo; standard per altri client |
| Altri client LLM | Massima portabilità via processo CLI | Solo OpenCode V2 (o client che supporti lo stesso plugin API); future integrazioni richiedono adattatore | Massima interoperabilità futura tra client compatibili MCP |
| TUI/GUI/configuratore | Chiama il motore o la CLI con JSON | Può usare lo stesso motore; il plugin espone opzionalmente RPC/TUI solo come adapter | Può usare il motore o il server |
| Rischio principale | Complessità comandi/permessi e contesto istruzioni; non riduce da solo i passi se il payload richiede un file | Accoppiamento alla versione V2 e costo di contesto/schema; non nascondere la logica nel plugin | Server globali dell'utente e overhead di configurazione; non è la scelta più leggera per OpenCode-only |

Tutte le strategie devono chiamare lo stesso motore Python e non devono duplicare regole o diventare esecutori generici. La CLI resta comunque l'interfaccia canonica headless del motore per test, amministrazione, bootstrap, TUI/GUI e ambienti non OpenCode.

### 6.4 Raccomandazione motivata (scelta definitiva alla review)

**Raccomandazione preferenziale:** esporre agli agenti OpenCode V2 pochi **custom tool nativi tramite plugin V2 sottile** sopra il motore Python unico — almeno `cache_apply_ordinary` per il Writer e `cache_apply_structural` per l'Updater, più letture/viste e diagnostica solo dove necessarie — mantenendo la **CLI Python** come interfaccia canonica separata per test, amministrazione e altri client, e rimandando un **MCP locale** a un'eventuale esigenza multi-client. Motivi: una tool call diretta con schema strutturato riduce i passaggi file/shell e la complessità delle istruzioni; le azioni plugin permettono di distinguere ordinario e strutturale e di applicare i permessi dell'agente con granularità maggiore dei pattern shell; il motore resta indipendente da client, modello e provider. Va verificato in fase permessi che i tool siano effettivamente esposti/nascosti per agente e che le azioni plugin siano enforced; nessuna logica di business vive nel plugin. Il costo (pacchetto/plugin TypeScript, compatibilità `@opencode/plugin`) è accettabile se il plugin resta un adattatore minimo e se la CLI continua a coprire test e amministrazione. L'MCP locale è tecnicamente valido e più interoperabile, ma aggiunge protocollo/processo e interferenza di catalogo globale senza un beneficio OpenCode-only dimostrato; la scelta finale resta alla revisione.

### 6.5 Efficienza: riduzione reale o trasferimento di lavoro?

| Soluzione/decisione | Riduce il lavoro dell'LLM? | Lavoro trasferito o nuovo da verificare |
|---|---|---|
| Apply ordinario singolo con motore interno | Sì concettualmente: elimina preparazione/backup/validazione/cleanup manuali | La complessità passa all'utility e ai test; il Writer deve solo produrre il draft semantico |
| Metadati generati dal software | Sì: niente hash, ID tecnici, timestamp, conteggi, snapshot da inventare | Il motore deve gestirli in modo deterministico; schema e diagnostica vanno progettati bene |
| Un change-set multi-operazione consolidato dal Writer | Riduce conflitti e chiamate; una transazione per batch compatibile | Richiede al Writer una decisione di consolidamento; non elimina la ricerca concorrente |
| Campi generati e ricevute sintetiche | Riduce contesto trasferito tra agenti | La diagnostica deve essere disponibile a richiesta; l'Updater non deve ricevere payload integrali |
| CLI come interfaccia agentica | Meno componenti software, nessun schema tool | Non riduce necessariamente i passi se il draft richiede file+shell; resta il rischio allowlist/quoting |
| Plugin custom tool V2 | Una chiamata, schema validato, permessi per azione | Aggiunge toolchain/API plugin e contesto degli schemi; va verificato l'enforcement e la selettività per agente |
| MCP locale | Una chiamata e interoperabilità futura | Aggiunge processo/protocollo, catalogo e configurazione; possibile interferenza MCP globali |
| Batch/threshold automatizzati | Elimina glob, conteggi, attese artificiali e polling | Richiede journal/coda deterministici e test di concorrenza; non introduce decisioni semantiche |

Nessuna riduzione quantitativa di step, token, retry o tempo è promessa prima dei benchmark (§7.3).

## 7. Migrazione conservativa, test e benchmark

### 7.1 Migrazione

1. **Congelare la baseline**: manifest della cache corrente (65 record, 18 categorie, 47 trail, 24 cross-reference, 77 related, tutti gli UUID, il record legacy `confidence: "medium"`, hash del file/blob Git) come fixture fuori dalla cache operativa; nessuna modifica al JSON.
2. **Motore e wrapper in sola lettura/dry-run prima**: patch a intervalli, validatore esteso, viste, generazione metadati e journal testati su copia; nessun cambiamento agli agenti. Dimostrare no-op byte-identico, preservazione dei 65 record/UUID legacy/medium, compatibilità degli script esistenti.
3. **Un solo percorso di applicazione reale su copia**: abilitare l'apply ordinario con una singola invocazione, lock, backup, pre/post-validazione e recovery; testare l'applicazione strutturale solo su fixture e poi su copia approvata. Il fallback testuale legacy resta solo per transizione controllata e non convive come responsabilità ordinaria.
4. **Cutover degli agenti per gradi**: prima un singolo insert/update ordinario, poi change-set multi-operazione con merge/relazioni/open question, poi eccezioni/A e batch, infine strutturali. Research e Scout non ricevono mai capability di applicazione. Writer ordina/applica l'ordinario; Updater applica lo strutturale dopo consenso; l'enforcement V2 si verifica prima del cutover.
5. **Rollback**: ogni edizione ha backup/journal; nessuna conversione del formato. La disattivazione del percorso nuovo ripristina i wrapper/CLI legacy, mantenendo le edizioni già validate.

### 7.2 Test di regressione bloccanti

- **Formato/baseline**: no-op byte-identico; 65 record, 18 categorie, 47 trail, 24/77 relazioni, 10 UUID legacy invariati; BOM/CRLF/LF/Unicode/escape/newline; inserimenti inizio/fine/interior e array vuoti; ogni update lascia intatti i byte esterni.
- **Legacy**: `confidence:"medium"` baseline valido e preservato se non toccato; update di altri campi consentito; nuovo `medium` rifiutato; correzione autorizzata a `low/high/null` ritira l'eccezione e non può essere ripristinata; validatore segnala l'eccezione senza mutare la cache.
- **Operazioni**: insert/openQuestion, update parziale, merge/supersedes senza cancellazioni, cross-reference titolo derivato/categoria corretta/no duplicati, related note/no auto-link, resolve conserva kind/entry, trail multi-riga ordinato/atomico, A claim esatto/status autorevole/conflitto, strutturali authorization/renumorazione/ID invariati; suite negativa per schema, campi sconosciuti, operazioni concorrenti sullo stesso campo, riferimenti rotti, base/view stantia, path traversal.
- **Lifecycle/recovery**: crash injection in ogni fase; hash risultato atteso registrato prima dello swap; cache base/risultato atteso/estranea; recovery automatico completa o ripristina senza polling agente; lock OS concorrente, timeout limitato, lock orfano distinto dai metadati; replay stessa ricevuta; nuova scrittura bloccata finché transazione non riconciliata; cleanup solo completed/rolled_back e mai ready di altre edizioni.
- **Batch**: change-set multi-operatione con più entry e trail per entry applicato atomicamente; risultati concorrenti compatibili consolidati; ultimo item flushabile senza soglia minima; conflitto non risolvibile escalato senza rebase automatico; conteggi/staging deterministically reconciled.
- **Compatibilità/interfaccia**: wrapper e script legacy preservano output/exit; CLI valida argomenti/percorsi/config; plugin V2 (se scelto) valida input JSON Schema, chiama lo stesso motore, rispetta `context.signal`, distingue apply ordinario/strutturale e viene verificato con permessi per agente; nessuna logica duplicata né esecutore generico; test Windows/Linux e assenza di dipendenze da modello/provider nei file agente.

### 7.3 Benchmark

Confrontare task equivalenti e versioni del prompt/modello con cache/SDK fissi, misurando per task completato e validato: invocazioni necessarie per aggiornamento ordinario; step dedicati al coordinamento deterministico; tool call e riletture per percorso/sessione/famiglia; contesto trasferito tra agenti (payload/descrizioni/schemi/ricevute); token input/output/reasoning/cache read e compattazioni; retry, errori di formato e permessi; interventi manuali e domande; numero e complessità delle istruzioni operative nei prompt; tempo a `completed`; integrità (65 record/UUID/trail/relazioni preservati) e completezza del risultato. Scenari minimi: insert singolo, batch multi-entry con merge/relazioni/open question, A con conflitto, struttura con consenso, conflitto base, crash/recovery, claim >2.000 caratteri, e confronto CLI vs plugin vs MCP solo dopo che l'enforcement V2 e l'interfaccia scelta sono verificati.

## 8. Decisioni da verificare

- **Interfaccia agentica definitiva**: proposta plugin V2 sottile + CLI canonica; MCP locale opzionale futuro. Da verificare in fase dedicata: disponibilità/versione `@opencode/plugin`, packaging Windows/Linux, schema/contesto effettivo, visibilità ed enforcement per agente, azioni plugin, compatibilità con future release V2.
- **Enforcement e autorizzazione**: verificare i permessi OpenCode V2; distinguere il consenso raccolto dall'Updater dal grant/hash, che non prova l'identità; definire l'UI/form interattiva per approvazioni strutturali. Aggiornamento CP04.00: perimetro locale single-user, esclusa infrastruttura crittografica; consenso umano esplicito con record locale legato all'operazione e fail-closed, `--auto` non è consenso; dettagli in `PERMISSION_DESIGN.md` §4 e `ROADMAP.md` M4/M5. Non introdurre approvazioni extra per operazioni ordinarie già autorizzate.
- **Granularità Edition Trail**: confermare una o più righe per entry logica dentro un change-set atomico e come esporle nella ricevuta.
- **Batch e conflitti**: confermare applicazione atomica multi-operazione come default; definire se un batch possa includere più change-set indipendenti, come escalare conflitti non semantici e se serva un comando di riparazione.
- **Operazioni esaminate ma escluse da v1**: `related.remove`, `crossReference.remove`, riparazioni di titoli derivati, cancellazioni/rimozioni di categorie non vuote o entry; richiedono decisione editoriale/strutturale esplicita.
- **Validatore esteso e registro legacy**: elenco definitivo delle invarianti bloccanti, coerenza `status`/`statusValues`, fonti per status forti, posizione/persistenza del registro baseline e comportamento per future eccezioni; la guida potrà essere aggiornata solo con revisione esplicita.
- **Storage operativo e retention**: sede/configurazione di journal, backup, archivio e viste; retention e dimensione; se usare `.cache_staging` o directory dedicata; test su filesystem di rete e più worktree.
- **Lunghezza dei payload e blob**: se bastino viste/diagnostica e draft JSON normali o se serva un blob content-addressed per testi molto lunghi; limiti dimensionali e output.
- **Configuratore e altri client**: ambito TUI/GUI, configurazione centralizzata, versionamento delle interfacce e criteri di benchmark/accettazione per il cutover.
