# DRAFT — Orchestrazione e Planning Architecture (CP03.03)

**Stato: DRAFT, non vincolante — in attesa della revisione esterna.**
**Data: 19 dicembre 2026 · Riferimenti locali autoritativi: [`docs/AUDIT.md`](AUDIT.md), [`docs/BEHAVIORAL_AUDIT.md`](BEHAVIORAL_AUDIT.md), [`docs/CACHE_UPDATE_DESIGN.md`](CACHE_UPDATE_DESIGN.md), [`docs/RESEARCH_DESIGN.md`](RESEARCH_DESIGN.md).**

Questo documento progetta l'orchestratore unico OpenCode MSFS e il ruolo di `plan-msfs` nel nuovo ecosistema. Non implementa, non modifica agenti, utility, configurazioni o cache e non trasforma in requisiti capacità OpenCode V2 non verificate. I dettagli di applicazione cache restano in CP03.01; i dettagli Research/Scout restano in CP03.02. Sono recepite le tre precisazioni della review CP03.02: sufficienza delle evidenze ed escalation restano semantiche; il deep path ammette anche un singolo Scout mirato; una dichiarazione autorevole A non implica automaticamente uno spawn Research.

**Aggiornamento CP04.00:** perimetro locale single-user (esclusi utenze di servizio, container obbligatori, isolamento OS aggiuntivo, infrastruttura crittografica e protezione contro proprietario/utenti malevoli); il built-in `general` è adottato preliminarmente come capacità implementativa delegata senza modificare la configurazione globale, con rivalutazione di un MSFS-Developer solo su problemi concreti emersi da benchmark/test; recepite le raccomandazioni di `PERMISSION_DESIGN.md` §8 per prompt/contratti. Dettagli in [`PERMISSION_DESIGN.md`](PERMISSION_DESIGN.md) e milestone in [`ROADMAP.md`](ROADMAP.md).

## 1. Principi e confini

- **Orchestratore lightweight**: classifica l'intento, sceglie il percorso minimo, coordina le deleghe necessarie e restituisce il risultato. Non assorbe deduplica, verifica delle fonti, pianificazione tecnica, scrittura cache o implementazione.
- **Agenti specialistici interni**: mantengono le competenze e i confini dei documenti CP03.01/CP03.02. Nessuna fusione o rimozione di agenti è proposta senza prove di convenienza; Triage resta invariato.
- **Servizi condivisi**: l'utility Python deterministica di CP03.01/CP03.02 fornisce cache lookup, version gate lazy, registro evidenze/artifact, riferimenti, conteggi, validazione e applicazione controllata. Non è un orchestratore LLM né un esecutore di comandi arbitrari.
- **Percorso minimo**: una domanda semplice non deve attraversare il workflow di aggiornamento cache, né una pianificazione deve imporre scrittura cache o fan-out di Scout. Le escalation sono semantiche e proporzionate; le de-escalation sono altrettanto esplicite.
- **Umano e revisore esterno**: il Product Owner mantiene il controllo delle decisioni rilevanti; il revisore esterno può rivedere report/artefatti come passaggio opzionale e non hardcoded. Le attività ordinarie già autorizzate restano autonome; nessuna approvazione ridondante. I checkpoint sono proporzionati al rischio effettivo.
- **OpenCode V2**: orchestratore come unico agente MSFS custom direttamente selezionabile; specialisti in modalità `subagent`; nessun modello/provider hardcoded; visibilità e enforcement distinti; ogni capacità V2 usata dal design resta da verificare sul runtime.

## 2. Analisi di `plan-msfs`

### 2.1 Responsabilità, dipendenze e garanzie attuali

`plan-msfs` è un planner project-agnostic per MSFS/Blender add-on: risolve il progetto target, legge documentazione e codice (il codice vince in caso di conflitto), pianifica architettura/fasi/rischi/checklist, può scrivere solo in `~/.opencode/plan/`, propone candidati cache senza scriverli, chiude consegnando il piano a Build. Dipende da cache, SDK locale, docs ufficiali/community, Scout per fan-out e capacità di navigazione file/glob/grep/web. Garantisce: read-only sul progetto, piano eseguibile senza ri-ricerca, etichette fatto/inferenza/ignoto, rispetto delle convenzioni del target, documentazione finale proporzionata, nessun `PLAN.md` non richiesto, nessun uso della cache come identità del progetto.

### 2.2 Responsabilità e possibili trasferimenti

| Responsabilità di `plan-msfs` | Natura | Destinazione proposta | Garanzia / rischio |
|---|---|---|---|
| Classificare il progetto target, leggere documentazione/codice, scegliere architettura e fasi, stimare rischi, comporre il piano | S | **plan-msfs** | È il valore specialistico del Planner: non spostare nell'orchestratore né nell'utility |
| Risolvere target/worktree e inventariare file di progetto, docs, config, manifest, test potenziali | D | **Utility condivisa** come contesto di pianificazione read-only (`planning-context` opzionale) | Il Planner decide cosa leggere semanticamente; l'utility non riassume architetture né sceglie file chiave senza regole deterministiche dichiarate |
| Cache lookup, citazioni, status, deduplica iniziale | M/S | **Utility/contratto CP03.02**: lookup strutturato, `viewRef`, candidati compatti; Planner valuta sufficienza e rilevanza | Rimuovere letture/grep duplicati della cache e policy duplicate; preservare cache-first e citazioni reali |
| Schemi/guida e formato dei candidati cache | D | **Utility condivisa** (schema macchina + validazione) | Il Planner non deve rileggere la guida intera; resta libero di formulare candidati, senza scrivere cache |
| Version gate SDK locale/online | D | **Utility condivisa**: gate lazy, un solo esito per run, `versionGateRef` e distinzioni SDK/docs/risorsa | Eliminare letture duplicate e fetch ripetuti; il Planner non presume freschezza dalla sola versione SDK |
| Ricerca esterna MSFS (SDK, docs, DevSupport, community) e fan-out Scout | S/M | **Servizio Research/Scout CP03.02** condiviso; il Planner riceve/consulta `research-result`/`scout-result` referenziati e li usa come evidenza per il piano | Evitare duplicazione della catena nel prompt Planner; non imporre il workflow di aggiornamento cache; preservare qualità e autonomia decisionale del Planner |
| Ricerca su Blender API standard e internals progetto | S | **plan-msfs** (project internals e giudizio tecnico); per API Blender può usare la ricerca condivisa o fonti ufficiali | Non forzare ogni verifica Blender dentro il flusso cache; conservare distinzione Tier 1/2/3 |
| Scrittura piano durevole in `~/.opencode/plan/` e modalità chat | S/D | **plan-msfs**; utility valida percorso/format solo se richiesto | Conservare il confine read-only e la richiesta esplicita dell'utente; l'orchestratore non deve creare file di piano nel progetto |
| Proposta di candidati cache a fine pianificazione | S | **plan-msfs** produce candidati/refs; eventuale passaggio a Cache Writer only su richiesta utente tramite percorso aggiornamento | Nessuna scrittura cache automatica; “cache candidates” non è un'edizione |
| Ricerca, verifica e consolidamento Scout per cache update | S | **Resta a Research/Updater/Scout CP03.02**; `plan-msfs` non assembla `research-result` del flusso cache | Evitare che il Planner diventi un secondo punto di sintesi/verifica della cache |
| Esecuzione, modifica file progetto, test build | S/D | **Built-in `general`** (adozione preliminare CP04.00) con scope/piano e guard; fallback handoff esplicito a Build; nessun nuovo agente MSFS developer | Il Planner resta read-only; l'implementazione va autorizzata e usare i permessi/tool del client |

### 2.3 Duplicazioni da eliminare

Il prompt attuale di `plan-msfs` duplica parti già coperte dai contratti condivisi: regole del version gate e fallback chain, letture/grep di cache, schema/guida, gestione Scout/fan-out, formattazione citazioni e riferimenti. Nel nuovo assetto il Planner mantiene le istruzioni **di pianificazione** (target, documentazione/codice, architettura, rischi, fasi, criteri di accettazione, documentazione finale) e delega i servizi elencati a utility/contratti comuni. Non duplica CP03.01/CP03.02 e non rende il pronto uso della cache un requisito per pianificare: se una fonte/utility non è disponibile, il Planner dichiara il limite e prosegue secondo le proprie regole di trasparenza.

CP04.00 recepisce integralmente `PERMISSION_DESIGN.md` §8: nella futura revisione del prompt l'assenza di evidenza non è prova di impossibilità e ipotesi, workaround o PoC tecnici devono poter essere proposti se esplicitamente etichettati con criteri di verifica; restano invariati formato cache e definizioni degli status. Implementazione nella milestone revisione prompt di [`ROADMAP.md`](ROADMAP.md).

## 3. Matrice delle responsabilità dell'ecosistema

Legenda natura: **S** semantica; **D** deterministica; **M** mista con confine esplicito.

| Componente | Oggi | Proposta | Natura | Garanzie da preservare | Regressioni potenziali |
|---|---|---|---|---|---|
| **Orchestratore MSFS** (nuovo punto di ingresso) | Non esiste; l'utente sceglie manualmente Planner, Updater o Build | Classifica l'intento, applica routing adattivo, attiva gli specialisti servono, coordina eccezioni/approvazioni, restituisce esito sintetico e riferimenti; non esegue lavoro specialistico | S per classificare/coordinare; D per conteggi/stati tramite utility | Un solo punto di ingresso; percorso minimo; nessuna competenza assorbita; nessuna scrittura diretta su cache/progetto | Diventare un secondo esperto o un collo di bottiglia; routing errato; duplicare i prompt specialistici |
| **`plan-msfs`** | Agente primary/all con ricerca, cache e Scout propri | Specialista interno di pianificazione (`subagent`); usa servizi condivisi per cache/gate/evidenze; conserva architettura/piano/rischi/documentazione; nessuna scrittura progetto | S (con letture D tramite utility) | Project-agnostic, code-wins, read-only sul target, piano eseguibile, niente `PLAN.md` non richiesto, qualità verifiche tecniche | Perdita di autonomia/qualità se i servizi condivisi diventano rigidi; dipendenza forzata dal flusso cache; cambiare il comportamento di scrittura plan |
| **Cache Updater** | Agente primary per cache e coordinamento | Specialista interno (`subagent`) per classificazione A/B/C, coordinamento Research/Scout/Writer/Triage, domande, checkpoint e autorizzazioni; riceve la delega per i percorsi cache/ingest | S/M | Contratti A/B/C; checkpoint Fase 0–3; approvazioni strutturali; report e resume | L'orchestratore che duplica checkpoint o autorizzazioni; bypass di Updater verso Writer/Triage |
| **Writer** | Subagent che applica cache | Invariato nei compiti CP03.01: integrazione semantica, change-set, applicazione ordinaria via utility; delegato da Updater | S | Deduplica/riconciliazione, nessuna cancellazione, trail e relazioni, apply ordinario | Writer chiamato direttamente dall'orchestratore o da Research; scrittura cache senza vista/precondizioni |
| **Research** | Subagent di verifica per cache | Servizio specialistico CP03.02 per verifica/finding strutturati; usato da Updater per cache e da Orchestrator per technical/deep research non-cache; consolida Scout; non scrive cache | S | Catena fonti, status, provenienza, budget, consolidamento Scout approvato, adaptive paths | Trattare il Research come orchestratore di cache; imporre cache update a ogni technical question; far sintetizzare fonti all'Updater |
| **Source Scout** | Subagent read-only per fonte | Invariato: un brief, un rung, letture/fetch, `scout-result` referenziato; nessuna scrittura, nessuna uscita dal rung | S | Silenzio vs unavailable/incomplete/error, citazioni reali, parallelismo per fonte, cap/budget | Fan-out automatico per ogni task; Scout usato per pianificare/implementare; conversione globale alias numerici |
| **Triage** | Subagent read-only per dump | **Invariato nelle responsabilità**: legge slice, seleziona/clusterizza candidati, non consulta cache/verifica; sempre sotto Updater Fase 1 | S | Nessuna scrittura, nessuna verifica, filtro dev, output compatto | Modifiche non giustificate, uso come agente generico, fusione con Research |
| **Capacità implementativa built-in** | Agente di sviluppo predefinito usato manualmente; `general` delegabile come subagente | `general` adottato preliminarmente (CP04.00) per task circoscritti con scope, piano, test e guard plugin; Build resta fallback/handoff esplicito perché non delegabile come subagent di default; nessuna modifica globale ai built-in né nuovo Developer automatico | S/D | Convenzioni progetto, autorizzazione utente all'implementazione, test, permessi tool, guard sui tool cache; il Planner non diventa implementatore | Presupporre che `build` sia spawnabile come subagente; usare `general` senza scope/test o come barriera OS; duplicare un agente developer MSFS |
| **Utility Python condivisa** | Script separati / futura utility CP03.01 | Servizi deterministici comuni: lookup cache in memoria, version gate lazy, registro evidenze/artifact, contesto planning, validazione, queue/stati, apply CP03.01, staging/journal | D | Unico motore, configurazione centralizzata, Windows/Linux, output concisi, nessun comando arbitrario, nessun LLM | Diventare un orchestratore implicito o un esecutore generico; assumere dispatch/scheduling subagenti non verificati |
| **Product Owner / revisore esterno** | Supervisione umana e revisione via modello esterno | Controllo umano delle decisioni rilevanti e revisione esterna opzionale di report/artefatti; nessun modello esterno hardcoded o chiamato automaticamente | M | Decisioni umane, checkpoint proporzionati, privacy, possibilità di fermare/correggere; nessuna dipendenza provider | Automatizzare invio esterno o approvazioni; trasformare la review in gate obbligatorio per ogni attività ordinaria |

## 4. Grafo delle deleghe proposto

```mermaid
flowchart TD
    USER[Utente / Product Owner] --> O[Orchestratore MSFS — unico custom primary selezionabile]
    O -->|fast path consultazione| U[Utility Python condivisa]
    O -->|technical/deep research| R[Research]
    O -->|development planning| P[plan-msfs]
    O -->|cache update o dump ingestion| C[Cache Updater]
    O -->|addon implementation delegata (CP04.00)| G[general built-in]
    O -. fallback handoff esplicito .-> B[Build OpenCode esistente]
    G -->|piano/report| O
    P -->|servizi read-only| U
    P -. richiesta mirata di verifica, se autorizzata .-> R
    C --> R
    C --> W[Writer]
    C --> T[Triage invariato]
    C -->|fan-out mirato| S[Source Scout]
    O -->|escalation deep autorizzata| S
    R -->|consolida scout-result| R
    R -->|research-result ref| O
    P -->|piano / candidati| O
    C -->|ricevuta / report| O
    W -->|change-set| U
    U --> CACHE[(Cache e staging)]
    B -. piano/report .-> O
    REVIEW[Revisore esterno opzionale] -. report/artefatti .-> USER
```

Regole del grafo:

- L'orchestratore è l'unico agente MSFS **primary/selezionabile**; Planner, Updater, Research, Scout, Writer e Triage sono `subagent` interni. `plan-msfs` oggi è `all` e l'Updater `primary`: il passaggio a subagent è una modifica futura da implementare solo dopo questa review, non un effetto di questo documento.
- Updater mantiene il coordinamento del proprio flusso (Research, Writer, Triage, Scout di escalation) perché i checkpoint e le autorizzazioni di cache sono competenza sua; l'orchestratore non li duplica. Per le richieste technical/deep non-cache l'orchestratore coordina il percorso Research/Scout minimo.
- Il Planner può usare i servizi read-only dell'utility e, per una verifica necessaria al piano, una richiesta Research mirata secondo il contratto CP03.02; non produce `research-result` di cache né un change-set. Se serve un consolidamento Scout, lo fa Research; il Planner riceve riferimenti/risultati e li interpreta nel piano. Il meccanismo di delega annidata `plan-msfs → Research` (o coordinamento via orchestratore) va verificato sul runtime V2 e resta un punto aperto.
- Il Planner non delega a Writer né modifica cache; l'orchestratore non chiama Writer o Triage bypassando Updater.
- Il percorso implementation usa preliminarmente il built-in `general` come capacità delegata (CP04.00) per task circoscritti, con piano/scope, test e guard sui tool cache; non si modifica la configurazione globale dei built-in. Build resta fallback/handoff esplicito all'utente perché non è delegabile come subagent di default; un eventuale MSFS-Developer dedicato sarà rivalutato solo su problemi concreti di qualità/scope/permessi/efficienza (`PERMISSION_DESIGN.md` §5, `ROADMAP.md`).
- Il revisore esterno non è un subagente del grafo: riceve solo report/artefatti quando il Product Owner lo richiede o il flusso concordato lo prevede, senza integrazioni provider hardcoded.

## 5. Percorsi di esecuzione adattivi e criteri di routing

### 5.1 Matrice di routing

La classificazione è semantica e leggera; in caso di ambiguità l'orchestratore fa una domanda mirata o propone il percorso minimo con opzione di escalation. Il routing non è un semplice match di parole chiave.

| Intento/perimetro | Percorso primario | Cosa NON fa | Escalation | De-escalation / checkpoint |
|---|---|---|---|---|
| **Consultazione semplice knowledge cache** | Orchestratore + utility cache lookup in memoria; risposta con entry/titolo/claim/status/fonti; se candidato non sufficiente per valutazione semantica, non è hit automatico | Non spawna Research/Writer/Updater e non altera cache | Se miss/unknown/conflitto o l'utente chiede verifica → technical_question o deep_research | Hit semantico sufficiente → risposta diretta; nessuna approvazione |
| **Domanda tecnica** | Fast cache lookup; se serve verifica esterna, Research standard CP03.02; risposta breve citata | Non produce piano di progetto, non scrive cache, non avvia Scout per default | Evidenza conflittuale/alto impatto/richiesta profondità → deep_research; se l'utente chiede “come lo implemento nel progetto” → development_plan | Cache sufficiente → risposta diretta; niente fan-out; chiarimento solo se ambiguo |
| **Ricerca approfondita** | Research deep path + Scout mirati (anche un solo Scout; nessun minimo di due), consolidate da Research; output con fonti/incertezze | Non applica modifiche cache e non pianifica implementazione salvo richiesta | Solo se l'utente chiede esplicitamente salvataggio in cache → cache_update; se chiede piano → development_plan | Un singolo source mirato risolve → stop; fonti insufficienti → limiti espliciti, nessun loop |
| **Pianificazione sviluppo** | `plan-msfs` con contesto progetto, documentazione/codice, servizi condivisi di cache/gate/evidenze; piano in chat o in `~/.opencode/plan/` su richiesta | Non modifica il progetto, non scrive cache, non esegue implementazione | Se il piano richiede verifica esterna non coperta → richiesta Research mirata; se l'utente approva il piano e chiede implementazione → addon_implementation | Cache/evidenza sufficiente → nessun Research/Scout; domanda di chiarimento solo se ambigua; review umana del piano prima dell'implementazione |
| **Aggiornamento ordinario cache** | Orchestratore → Cache Updater → Research/Writer secondo CP03.01/CP03.02; Writer applica via utility; Updater riporta ricevuta | Non passa dal Planner, non richiede piano, non richiede approvazione umana extra per operazioni ordinarie già autorizzate | Se emerge modifica di categorie/struttura → structural con approvazione; se input è dump → ingest_triage | Fast path/standard/deep interni a CP03.02; una singola apply ordinaria; stop su esito `completed` o `needsDecision` |
| **Aggiornamento strutturale cache** | Orchestratore → Cache Updater; approvazione umana esplicita via question/UI prima dell'apply strutturale; utility di CP03.01 | Nessuna approvazione implicita; nessun percorso Writer ordinario per operazioni strutturali | Solo dopo consenso; se l'utente rifiuta → annulla/ritorna al piano di cache | Checkpoint umano obbligatorio; nessuna approvazione aggiuntiva oltre quella richiesta dalla modifica strutturale |
| **Ingestione dump e triage** | Orchestratore → Cache Updater; Fase 0 shaping, checkpoint CP1; Fase 1 Triage invariato; Fase 2 inventario; Fase 3 Research/Writer; raw non toccato | Non fa filtrare Triage nell'orchestratore, non modifica raw, non salta checkpoint | Entro il flusso: richiesta di chiarimento utente o prosecuzione dopo consenso; nessuna conversione automatica a technical question | Checkpoint CP1-CP3 esistenti; Triage read-only; nessun polling di stato; cleanup/recovery tramite utility |
| **Sviluppo e implementazione addon** | Built-in `general` delegato preliminarmente (CP04.00) con progetto target, piano/scope e guard; fallback handoff esplicito a Build; se il task è ampio/senza piano → development_plan prima (con consenso se serve) | Non scrive cache né esegue automaticamente aggiornamenti; non trasforma il Planner in coder; non modifica la configurazione globale dei built-in; non presume che Build sia spawnabile come child | Se manca piano/architettura/requisiti → development_plan; se servono fatti SDK → Research mirato; se l'utente chiede salvare conoscenza → cache_update | Se `general` non è invocabile o non è opportuno, handoff esplicito/switch a Build; nessuna approvazione ridondante oltre autorizzazione all'implementazione; nessun nuovo Developer automatico |

### 5.2 Criteri di escalation e de-escalation

- **Escalation semantica, non automatica**: un percorso specialistico si attiva solo per un bisogno reale (verifica, conflitto, alto impatto, richiesta esplicita, necessità di piano o modifica). Nessun fan-out o agente specialistico “per sicurezza” su domande semplici.
- **Escalation di ricerca**: fast path → standard/deep secondo CP03.02; deep path può usare anche un singolo Scout mirato. Research propone l'escalation; nei percorsi gestiti da Updater è l'Updater ad autorizzare/coordinare; nei percorsi generali è l'orchestratore a coordinare entro limiti già autorizzati. La sufficienza delle evidenze e la necessità di escalation restano decisioni semantiche, considerando status, applicabilità MSFS2020/2024, versione SDK, contraddizioni, limiti.
- **Escalation di pianificazione**: un quesito tecnico diventa planning solo se l'utente chiede un piano/implementazione nel progetto o se la richiesta coinvolge architettura/modifiche; il Planner non viene invocato per una semplice risposta citata.
- **Escalation cache e dichiarazioni A**: consultazione/ricerca non diventa scrittura cache senza richiesta esplicita (o workflow già autorizzato); un'operazione strutturale richiede sempre approvazione umana; ingestione solo con dump/path fornito dall'utente. Una dichiarazione autorevole A non comporta automaticamente uno spawn Research: se CP03.01 non richiede verifica, l'Updater/Writer possono integrarla direttamente preservando claim esatto e status autorevole; Research viene attivato solo per un bisogno semantico reale di verifica o arricchimento.
- **Escalation implementazione**: l'implementazione richiede autorizzazione dell'utente e, se complessa/ambigua, un piano; nessuna scrittura project da un percorso di sola ricerca o consultazione.
- **De-escalation**: trovare un'evidenza sufficiente ferma la ricerca; un fast path sufficiente evita Research; una pianificazione senza dubbi esterni non avvia Scout; un risultato `silent`/limite dichiarato chiude senza retry inutili; l'utente può chiedere “solo cache”, “solo risposta”, “solo piano” e il percorso si ferma al livello richiesto.
- **Nessun loop di routing**: ogni richiesta ha un esito terminale per il percorso scelto (`answered`, `plan_ready`, `change_set_completed`, `needs_user_decision`, `limited`, `handoff_to_build`). Un passaggio a un altro percorso avviene una sola volta e con motivo registrato; nessun rimbalzo automatico tra Planner/Research/Updater.

### 5.3 Human and external model in the loop

| Rischio / situazione | Controllo umano | Revisione esterna opzionale | Autonomia |
|---|---|---|---|
| Consultazione cache o risposta tecnica read-only | Nessuna approvazione; citazioni e limiti visibili | Su richiesta dell'utente | Orchestratore/Research/utility |
| Ricerca approfondita read-only | Chiarimento se ambigua; l'utente può fermare/richiedere più fonti | Report/evidenceRef pronti per il revisore | Research/Scout nei limiti autorizzati |
| Piano di sviluppo | Revisione del piano da parte dell'utente prima dell'implementazione | Revisione piano/rischi possibile con il documento completo | `plan-msfs` |
| Aggiornamento cache ordinario | Autorizzato dal flusso esistente; nessuna approvazione ridondante | Su richiesta; ricevute/change-set ispezionabili | Updater/Writer/utility; checkpoint esistenti |
| Aggiornamento cache strutturale | **Approvazione umana esplicita obbligatoria**, scope vincolato all'operazione | Possibile revisione del change-set prima dell'approvazione | Nessuna esecuzione strutturale senza consenso |
| Ingestione e triage | Checkpoint CP1-CP3 esistenti; scelte di perimetro e candidati all'utente | Report di fase/revisione su richiesta | Updater/Research/Writer; Triage invariato |
| Implementazione addon | Autorizzazione dell'utente all'editing/esecuzione secondo il workflow OpenCode | Revisione piano/diff su richiesta | `general` built-in adottato preliminarmente (CP04.00) con scope/test/guard, oppure handoff Build; niente scritture senza autorizzazione |

Il revisore esterno non è un agente del grafo né un provider configurato: è un passaggio di revisione opzionale sul modello esterno scelto/gestito dal Product Owner. L'orchestratore può facilitare la trasmissione di report/artefatti solo tramite un'interfaccia esplicitamente autorizzata e senza incorporare un modello o inviare dati automaticamente. Le decisioni strutturali, le modifiche di perimetro e gli interventi umani restano del Product Owner; le operazioni ordinarie già autorizzate non richiedono nuove approvazioni.

## 6. Vincoli e verifica OpenCode V2

- **Unico agente MSFS direttamente selezionabile**: l'orchestratore è `primary`; Planner, Updater, Research, Scout, Writer e Triage sono `subagent`. `plan-msfs` (`all` attuale) e `msfs-cache-updater` (`primary` attuale) richiedono una futura modifica di frontmatter solo dopo l'approvazione di questo design. Triage resta `subagent` con le stesse responsabilità. Gli agenti built-in di OpenCode restano capability del client, distinte dagli agenti MSFS custom; non si promette di nasconderli senza verificarne il comportamento.
- **Visibilità ≠ enforcement**: in V2 `mode`, elenco agenti, `hidden` e catalogo subagenti influenzano l'interfaccia; i permessi `subagent` e i permessi tool decidono cosa un genitore può lanciare e cosa un figlio può fare. La configurazione del repo non controlla da sola i permessi globali/di sistema. La verifica effettiva (chi vede/chi può invocare Planner, Updater, Writer, Build; azioni custom dei futuri tool plugin; ricorsione di delega) appartiene alla fase permessi V2.
- **Nessun modello hardcoded**: non si impostano `model`/provider negli agenti MSFS. L'orchestratore eredita il modello scelto nella sessione OpenCode; gli specialisti ereditano dal genitore come comportamento desiderato, da verificare sul runtime e sul consumo di contesto. Eventuali override futuri saranno configurazione OpenCode dell'utente, non dipendenze del progetto.
- **Nessuna capacità V2 presunta**: delega annidata, profondità massima, subagenti in background, raccolta di ricevute/risultati, `question`, permessi tool plugin/MCP, computer/availability di Build come child e orchestrazione automatica dei servizi utility devono essere verificati nella fase dedicata. Il design descrive contratti e responsabilità; il fallback (handoff esplicito, chiamate sequenziali dell'orchestratore) resta possibile.
- **Servizi utility**: restano un motore Python condiviso con interfacce CLI e future interfacce agentiche selezionate; nessun esecutore generico, nessuna logica duplicata tra CLI/plugin/MCP/GUI e nessuna assunzione che l'utility possa fare dispatch o scheduling di agenti. Il coordinamento dei flussi agentici resta nell'orchestratore finché il runtime non dimostra diversamente.
- **Triage e cache**: Triage non cambia; cache/Writer/Updater conservano i confini CP03.01/CP03.02; il Planner non acquisisce diritti di scrittura su progetto/cache.

## 7. Garanzie preservate e potenziali regressioni

### 7.1 Garanzie preservate

1. **Qualità della pianificazione**: target project-agnostic, documentazione prima del codice, code-wins, architettura/fasi/rischi/checklist/documentazione finale, etichette fatto/inferenza/ignoto, nessuna scrittura progetto/PLAN.md non richiesto.
2. **Integrità cache**: Writer ordinario e Updater strutturale con approvazione, utility unica per patch/staging/backup/validazione/recovery, 65 record/UUID legacy/formato preservati; nessuna modifica da consultazione/planning/research.
3. **Qualità ricerca**: gerarchia/etichette fonti canoniche, autorità distinta dall'ordine, status e limiti onesti, fast/standard/deep path, version gate lazy, budget calibrabile, Scout read-only e un solo rung, Research consolida i Scout; le evidenze e i riferimenti restano nei contratti CP03.02, mentre la generazione dei nuovi UUID resta al processo di integrazione CP03.01.
4. **Triage e dump**: checkpoint CP1-CP3, raw immutabile, Triage read-only senza cache/verifica, nessuna modifica alle sue responsabilità.
5. **Controllo umano**: decisioni strutturali e implementazione autorizzate; checkpoints proporzionati; nessuna approvazione ridondante; possibilità di fermare/chiarire in ogni percorso.
6. **Semplicità operativa**: l'orchestratore classifica/instrada/coordina/restituisce senza assorbire i mestieri; gli agenti non fanno coordinamento deterministico manuale; i dettagli diagnostici sono su richiesta.
7. **Portabilità/manutenzione**: nessun modello/provider fissato; motore Python unico; configurazione centralizzata Windows/Linux (inclusi Wine/Proton per SDK); servizi riusabili da Planner senza workflow cache.

### 7.2 Potenziali regressioni da sorvegliare

| Rischio | Perché | Mitigazione/verifica |
|---|---|---|
| Orchestratore “onnivoro” | Assorbe ricerca, planning o scrittura per comodità | Prompt e permessi minimi; test di routing che verificano assenza di lavoro specialistico; delega obbligatoria per competenze |
| Routing errato o loop | Domanda semplice instradata a cache update/planning; escalation ripetute | Matrice §5.1, criteri §5.2, esito terminale unico, registrazione motivo, benchmark di routing |
| Perdita di qualità del Planner | Servizi condivisi rigidi o rimozione eccessiva di ricerca propria | Planner conserva decisioni progetto/architettura; test su piani complessi e code-wins; review confronto con baseline |
| Cache update bypassato | Orchestratore chiama Writer o Triage direttamente, o consultazione scrive cache | Grafo di delega e permessi; Writer applica solo via Updater/utility; test strutturali e cache invariate |
| Doppia sintesi delle fonti | Planner/Orchestratore/Updater consolidano Scout | Research consolida i `scout-result`; Planner usa `research-result`/evidenze per il piano senza produrre un fake cache result |
| Piano o ricerca bloccati dalla cache | Dipendenza obbligatoria da Writer/cache | Servizi read-only separati; assenza cache → limiti e proseguimento; test con cache vuota/non disponibile |
| Modello/provider o V2 assunti | Override model o spawn Built-in non verificato | Nessun campo model; fase runtime V2 dedicata; fallback handoff esplicito |
| Checkpoint eccessivi o mancanti | Approvazioni ripetute per ordinary o assenza su structural/implementazione | Matrice rischi §5.3; structural sempre umano; ordinary senza nuove approvazioni; test di flusso |
| Revisione esterna accoppiata | Invio automatico dati/modello hardcoded | Revisione solo opzionale su richiesta/artefatti espliciti; nessun provider nel codice; privacy |
| Regressione operativa su Windows/Linux | Path SDK/plan/staging/plugin | Configurazione centralizzata e test cross-platform; Wine/Proton per SDK; nessuna dipendenza da shell arbitraria |

## 8. Decisioni ancora aperte

1. **Confini esatti del routing**: confermare la matrice §5.1, in particolare se “technical question” debba usare Research standard o un percorso Planner-light; definire gestione di richieste multi-intento e criterio di chiarimento.
2. **Delegazione Planner → Research/Scout**: decidere se `plan-msfs` può delegare direttamente a Research (e se Research può coordinare Scout in quel ramo) oppure se ogni escalation passa dall'orchestratore; verificare sul runtime profondità/permessi V2 e impatto su step/latenza.
3. **Capacità implementativa e Build**: `general` è adottato preliminarmente (CP04.00) con scope/test/guard; restano da verificare in TUI/Desktop e Windows il comportamento reale, i criteri di rivalutazione di un MSFS-Developer (M7/M9), come passare un piano durevole e quando richiedere handoff/switch a Build.
4. **Visibilità e selettività**: confermare uso di `mode: subagent`, eventuale `hidden`, permessi globali/progetto e catalogo; verificare che l'orchestratore sia l'unico agente MSFS primary e che i built-in non creino confusione nell'interfaccia.
5. **Modello e contesto**: verificare ereditarietà del modello dal genitore e comportamento di costo/contesto; decidere se l'utente possa configurare override per specialista senza hardcoding di repo.
6. **Orchestrazione e servizi**: definire quanta parte di coordinamento (queue, budget, stato, contesti) può essere utilmente offerta dall'utility dopo la verifica V2, senza trasformarla in orchestratore né duplicare logica; il resto resta nell'orchestratore.
7. **Checkpoint e approvazioni**: confermare la matrice di rischio §5.3, in particolare autorizzazione all'implementazione e limiti dell'autonomia ordinaria; nessuna approvazione ridondante ma nessuna scrittura strutturale implicita.
8. **Revisione esterna e privacy**: definire canale/artefatti condivisibili col revisore, chi autorizza l'invio e quali dati non devono uscire; nessun provider/modello esterno cablato.
9. **Refactoring dei prompt**: sostituire in `plan-msfs` le duplicazioni di fallback/cache/gate/Scout con riferimenti ai servizi condivisi, preservando la qualità tecnica; misurare con benchmark prima del cutover.
10. **Soglie di benchmark e criteri di accettazione**: definire quando il routing riduce davvero lavoro umano/agente e quando aggiunge overhead di orchestrazione; nessuna promessa quantitativa prima delle misure.

## 9. Scenari di benchmark

Confrontare il nuovo orchestrazione con la baseline manuale (scelta diretta Planner/Updater/Build) su task equivalenti, stessa cache/SDK/modello, misurando: correttezza della classificazione/routing; step agentici totali e per agente; tool call e chiamate utility; contesto passato tra orchestratore e specialisti; token input/output/reasoning/cache read e compattazioni; riletture/ricerche duplicate; escalation/de-escalation non necessarie; checkpoint e approvazioni; interventi manuali; tempo a esito; qualità del piano/risposta (citazioni, rischi, fasi verificabili); integrità cache/repository e assenza di scritture non autorizzate.

Scenari minimi:

1. **Cache hit semplice**: consultazione diretta → risposta citata, zero Research/Writer/Updater, nessuna modifica cache.
2. **Cache miss tecnico**: technical question con cache non sufficiente → Research standard, risposta citata; nessun piano né scrittura.
3. **Ricerca profonda conflittuale**: deep path con anche un singolo Scout mirato; consolidamento Research; fonti/limiti visibili; nessuna cache modificata.
4. **Piano con cache forte**: development_plan → plan-msfs + lookup condiviso, nessun fan-out/ricerca inutile, piano con architettura/fasi/rischi/documentazione.
5. **Piano con dubbio SDK**: version gate lazy condiviso una sola volta, evidenza `research-result`/`scout-result` consolidata; Planner non duplica il gate.
6. **Cache update ordinario singolo**: richiesta esplicita → Updater/Writer/utility con una apply ordinaria, nessun Planner, checkpoint esistenti, ricevuta completed.
7. **Cache update batch/strutturale**: batch multi-entry senza soglie artificiali; strutturale bloccato senza consenso umano, eseguito dopo approvazione con trail coerente.
8. **Ingestione dump**: Triage invariato in Fase 1, checkpoint CP1-CP3, raw non modificato, nessuna lettura/verifica da Triage.
9. **Implementazione semplice vs complessa**: task implementativo con piano esistente → `general` delegato preliminarmente (CP04.00) con scope/test/guard, oppure handoff/switch a Build; senza piano/architettura → development_plan prima; nessun nuovo Developer automatico; nessuna modifica cache.
10. **Ambiguità e multi-intento**: richiesta “cerca, pianifica e salva in cache” → chiarimento/sequenza esplicita con escalation unica, nessun loop e nessuna scrittura fuori autorizzazione.
11. **Assenza/errore di servizi**: cache non disponibile, gate offline, permesso V2 negato → limite chiaro e fallback (handoff/errore) senza inventare risultati né aggirare permessi.
12. **Revisione esterna opzionale**: esportazione controllata di report/artefatti per revisione, nessun invio automatico o provider cablato.

Questo documento è DRAFT e recepisce le decisioni CP04.00 (perimetro locale, adozione preliminare di `general`, raccomandazioni §8 di `PERMISSION_DESIGN.md`); la progettazione delle responsabilità è completa solo dopo la review congiunta; qualsiasi implementazione e verifica runtime OpenCode V2 resta subordinata all'approvazione di [`ROADMAP.md`](ROADMAP.md).
