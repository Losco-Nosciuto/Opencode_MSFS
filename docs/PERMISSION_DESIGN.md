# Permission Enforcement & Runtime Consolidation (CP03.05, recepito CP04.00)

**Stato: approvato con ridimensionamento del threat model (CP04.00); implementazione subordinata all'approvazione di [`ROADMAP.md`](ROADMAP.md).**
**Data: 19 dicembre 2026 · Riferimenti:** [`CACHE_UPDATE_DESIGN.md`](CACHE_UPDATE_DESIGN.md), [`RESEARCH_DESIGN.md`](RESEARCH_DESIGN.md), [`ORCHESTRATION_DESIGN.md`](ORCHESTRATION_DESIGN.md), [`RUNTIME_VALIDATION.md`](RUNTIME_VALIDATION.md), [`ROADMAP.md`](ROADMAP.md).

Fase di sola progettazione e prova sintetica isolata. Nessuna modifica ad agenti, cache, utility, configurazioni, repository o branch; nessuna implementazione o commit. Le fixture aggiuntive sono [`experiments/cp0305/`](../experiments/cp0305/README.md); le prove riusano la sandbox CP03.04. Le decisioni approvate in CP04.00 sono consolidate qui e nei documenti di design pertinenti; nessuna implementazione è stata eseguita.

## 0. Perimetro di sicurezza approvato (CP04.00)

- OpenCode MSFS è un ecosistema di assistenza allo sviluppo eseguito sulla macchina dell'utente: **locale, single-user**, non un servizio enterprise, multi-tenant o esposto pubblicamente. Le protezioni sono proporzionate agli errori operativi accidentali e alle inesattezze degli agenti.
- **Preservati in v1**: permessi OpenCode V2 per ruolo; controllo runtime delle catene di delega; validazione rigorosa di cache e payload; backup automatici, applicazione atomica, journal e recovery; consenso umano esplicito per operazioni strutturali; autonomia per operazioni ordinarie autorizzate.
- **Esclusi dalla v1**: utenze di servizio dedicate; container obbligatori; isolamento OS aggiuntivo; infrastrutture crittografiche di autenticazione e autorizzazione; protezioni contro il proprietario della macchina o utenti deliberatamente malevoli. I limiti residui sono documentati, non presentati come risolti.
- **Approvazione strutturale semplificata** rispetto alla proposta crittografica CP03.05 (§4): resta il consenso umano esplicito, il vincolo all'operazione approvata e il comportamento fail-closed in assenza di approvazione. **`--auto` non è conferma umana.**
- **Capacità implementativa**: il built-in `general` è adottato preliminarmente come capacità implementativa delegata (§5), senza modificare la configurazione globale degli agenti built-in. Un eventuale MSFS-Developer dedicato sarà rivalutato solo su problemi concreti di qualità, scope, permessi o efficienza emersi da benchmark/test.
- **Accuratezza e fattibilità sperimentale**: recepite integralmente le raccomandazioni di §8; l'assenza di evidenza non è prova di impossibilità; ipotesi, workaround e proposte sperimentali sono ammessi se esplicitamente identificati, mantenendo invariati formato della cache e definizioni degli status.

## 1. Sintesi verificata

- Il runtime OpenCode V2.6.3 (CLI Linux headless) fornisce al plugin un **contesto attendibile**: `context.sessionID`, `context.agent`, `context.messageID`, `context.id`, e `ctx.session.get` restituisce `id`, `parentID`, `agent` della sessione e dei genitori. I campi `claimedAgent`/`claimedParent` inviati dal modello sono dati non attendibili e sono stati ignorati dal guard.
- Il **guard di catena runtime** ha bloccato Writer/Updater invocati direttamente fuori dal workflow (`E_CALLER_CHAIN`), mentre la catena `msfs-orchestrator → msfs-cache-updater → msfs-cache-writer` è stata autorizzata per l'operazione ordinaria.
- L'approvazione strutturale è stata provata con un servizio sintetico fuori dagli strumenti dell'agente: token firmato, legato al digest esatto dell'operazione, a scadenza e monouso. **`--auto` non ha aggirato il requisito**: senza token l'esito è `E_APPROVAL_REQUIRED`; token forgiato/mismatch/scaduto/consumato rifiutati; token valido applicato una sola volta.
- `execute` negato nei profili specialistici non impedisce al modello di vedere e usare i tool plugin come tool diretti; questa è la configurazione da preferire per evitare Code Mode generico. La visibilità degli schemi non è invece automaticamente filtrata per agente: l'enforcement va assicurato da `ctx.permission.assert` e dal guard di catena.
- Il built-in `general` è una **capacità implementativa delegabile concreta**: ha letto `AGENTS.md`, modificato solo `src/allowed.txt`, lasciato invariati `protected.txt` e test, eseguito i test con successo, restituito il risultato all'orchestratore e ricevuto il diniego cache `E_CALLER_CHAIN`. Resta però un'agente con permessi ampi di default: non è di per sé un confine di sicurezza OS né una protezione dalla modifica diretta della cache.

Le verifiche CP03.05 sono evidenze sperimentali storiche: CP04.00 sostituisce il token firmato del POC con un record locale di approvazione (§4), adotta preliminarmente `general` (§5) e recepisce §8. Restano da verificare nelle milestone della roadmap TUI/Desktop, Windows, concorrenza/timeout/cancellazione Python e canale interattivo di consenso.

## 2. Matrice proposta delle capability e dei permessi

Legenda: **A** consentito, **D** negato, **A\*** consentito solo con guard/approvazione runtime, **—** non applicabile.

Azioni built-in OpenCode V2 e azioni custom plugin proposte (`msfs_*`). La matrice è una proposta da implementare solo dopo l'approvazione della roadmap; i profili sono fixture sintetiche, non modifiche agli agenti reali.

| Capability / azione | Orchestrator | Cache Updater | Planner `plan-msfs` | Research | Source Scout | Cache Writer | Triage | `general` / implementazione delegata |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `read`, `glob`, `grep` | A | A | A | A | A | A | A solo `/.cache_staging/extracts/**` | A nel workspace progetto |
| `webfetch`, `websearch` | D | D | A | A | A | D | D | A (scope progetto/consulenza) |
| `edit` progetto | D | D | D | D | D | D | D | A solo worktree/progetto |
| `edit` piano `~/.opencode/plan/**` | D | D | A | D | D | D | D | D |
| `shell` | D | D | D | D | D | D | D | A limitato a test/progetto (worktree isolato) |
| `question` | A | A | A | D | D | D | D | D (default built-in `general`) |
| `subagent` | A solo `msfs-cache-updater`, `plan-msfs`, `MSFS-Research-SubAgent`, `MSFS-Source-Scout`, `general` | A solo Research, Scout, Writer, Triage | A solo Research (verifica mirata; runtime da verificare) | D | D | D | D | D (built-in) |
| `execute` (Code Mode) | D | D | D | D | D | D | D | D |
| SDK esterno `external_directory` + `read` | D | D | A read-only | A read-only | A solo rung SDK/docs | D | D | D |
| `msfs_cache_lookup` (read-only) | A | A | A | A | A | A | D | D |
| `msfs_result_submit` (artifact draft) | D | D | D | A `research-result` | A `scout-result` | D | D | D |
| `msfs_cache_apply_ordinary` | D | D | D | D | D | **A\*** con catena `Writer←Updater←Orchestrator` | D | D |
| `msfs_cache_apply_structural` | D | **A\*** con catena `Updater←Orchestrator` **+ approvazione umana esatta** | D | D | D | D | D | D |
| `msfs_cache_apply_structural` anche con `--auto` | D | D senza approvazione umana valida | D | D | D | D | D | D |

Note operative V2:

- Le regole frontmatter vanno ordinate `{action, resource, effect}` con **last match wins**. La policy base parte da `* allow`; quindi ogni ruolo deve dichiarare esplicitamente i dinieghi delle azioni pericolose. Un `* deny` generico su agenti che devono vedere tool plugin ha nascosto il namespace plugin/Code Mode nei test CP03.04: preferire dinieghi per azione (`edit`, `shell`, `execute`, `webfetch`, `websearch`, `question`, `subagent`, azioni `msfs_*`) e allow specifici. Esempio di frammento verificato come sintassi:

```yaml
permissions:
  - action: execute
    resource: "*"
    effect: deny
  - action: edit
    resource: "*"
    effect: deny
  - action: shell
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: msfs_cache_lookup
    resource: "*"
    effect: allow
  - action: msfs_cache_apply_ordinary
    resource: "*"
    effect: allow
```

- **`execute` negato**: nei test un agente con `execute: deny` ha comunque ricevuto direttamente il tool plugin `guard_cache_lookup`; il guard lo ha valutato e respinto per ruolo. La catena autorizzata ha eseguito l'ordinaria con `execute: deny`. Non serve abilitare Code Mode generico per usare i tool di cache.
- **Visibilità ≠ enforcement**: con azione custom `msfs_cache_lookup` negata il tool è rimasto ricercabile in Code Mode ma l'esecuzione è stata respinta da `ctx.permission.assert`; con `execute` negato i tool sono diretti. L'occultamento dello schema per agente non è stato osservato come automatico (`FAIL/UNVERIFIED`); l'enforcement di esecuzione è PASS. Il plugin non deve quindi assumere che il modello non veda uno strumento: deve sempre verificare ruolo, catena e permessi all'esecuzione.
- **Triage**: rimane invariato nelle responsabilità; la matrice stringe soltanto i permessi a lettura degli estratti della slice assegnata,`glob`/`grep` negati (nessuna scansione), nessuna scrittura, nessuna cache/verifica. La compatibilità esatta dei pattern di path per `read` limitato a `.cache_staging/extracts/**` va verificata in una fase di permessi con test di path traversal.
- **`general`/Developer**: la colonna rappresenta il limite minimo di flusso/scope per una capacità implementativa; CP04.00 adotta preliminarmente il built-in `general` come capacità delegata senza modificare la configurazione globale, sapendo che ha permessi ampi non restringibili dal solo frontmatter dell'orchestratore. Vedi §5.

### 2.1 Controlli proporzionati al perimetro approvato

1. **Livello permessi OpenCode**: visibilità/esposizione e capability grossolane per agente; riduce superficie e attriti, ma non è una sandbox OS.
2. **Livello guard nel plugin/motore**: per ogni mutazione il plugin ricava dal runtime la catena corrente con `ctx.session.get`, verifica l'agente chiamante, il genitore e il root atteso; ignora qualsiasi `claimedAgent`/`claimedParent` nel payload del modello; applica `ctx.permission.assert` e poi il guard di catena; il motore valida payload, vista/precondizioni, operazione e, per lo strutturale, il record di approvazione umana (§4). È il controllo runtime delle catene preservato da CP04.00.
3. **Confine escluso dalla v1**: stesso utente/processo può aggirare i permessi del client se ha accesso shell/filesystem alla cache. CP04.00 esclude utenze di servizio, container obbligatori, isolamento OS aggiuntivo, infrastruttura crittografica e protezioni contro il proprietario o utenti deliberatamente malevoli. Il rischio residuo è documentato, non presentato come risolto; le mitigazioni proporzionate restano permessi per ruolo, guard di catena, validazione, backup/journal/recovery e consenso strutturale.
4. **Percorsi alternativi valutati**: l'invocazione diretta di Writer/Updater fuori catena resta bloccata dal guard; azioni apply negate ai ruoli non autorizzati; Triage non ha tool plugin; i campi identità del modello sono ignorati. Un uso diretto della CLI da parte del proprietario è un'operazione amministrativa, non una barriera di sicurezza contro di lui; resta comunque soggetta a validazione, backup/journal e consenso per lo strutturale. La runtime key del POC CP03.05 è un artefatto di prova, non un requisito di prodotto dopo l'esclusione dell'infrastruttura crittografica.

## 3. Verifiche sperimentali positive e negative

Tutti i casi sono fixture sintetiche in `experiments/cp0305/`; nessuna operazione ha toccato la cache reale.

**Nota CP04.00:** i test con token sintetico firmato, scadenza e replay provano il comportamento fail-closed del POC CP03.05; il meccanismo di prodotto approvato è il record locale semplificato di §4.2, senza firma, chiave o keyring. I test equivalenti sul record locale e sul canale interattivo reale sono previsti nelle milestone M4/M5 di [`ROADMAP.md`](ROADMAP.md). La runtime key del POC non è un requisito di prodotto.

| Verifica | Esito | Evidenza essenziale |
|---|---|---|
|Runtime context non spoofabile dal modello | **PASS** | `auth_context_probe`: input modello `claimedAgent=SPOOFED_*`/`claimedParent=SPOOFED_*`; contesto runtime effettivo `agent=sandbox-auth-writer`, `sessionID`, `messageID`, `id`; `ctx.session.get` ha restituito `parentID` reale e padre `agent=sandbox-auth-orch`; chiamata diretta top-level `parentID=null` |
| Guard catena Writer ordinario diretto | **PASS (negativo)** | `msfs-cache-writer` top-level → tool `guard_cache_apply_ordinary` eseguito ma rifiutato `E_CALLER_CHAIN`, chain `["msfs-cache-writer"]`; nessuna applicazione nel motore |
| Guard catena Writer autorizzato | **PASS** | `msfs-orchestrator → msfs-cache-updater → msfs-cache-writer` → `{"ok":true,"mode":"ordinary",...,"counter":1}`; log guard chain `[writer,updater,orchestrator]`, `guardOk=true` |
| Guard catena Updater strutturale diretto | **PASS (negativo)** | `msfs-cache-updater` top-level → `E_CALLER_CHAIN`, chain `["msfs-cache-updater"]` |
| Permessi per ruolo | **PASS (rappresentativo)** | Research/Orchestrator tentano ordinary → `Permission denied: msfs_cache_apply_ordinary`; Triage tenta lookup → `Permission denied: msfs_cache_lookup`; `msfs-research` e `msfs-triage` senza tool di apply nel profilo |
| Esecuzione diretta azione strutturale autorizzata senza consenso | **PASS (fail-closed)** | Catena Orchestrator→Updater, nessun `approvalId` → `E_APPROVAL_REQUIRED`, nessuna applicazione; stessa prova con `--auto` → ancora `E_APPROVAL_REQUIRED` |
| Token forgiato / non trovato | **PASS (negativo)** | `approvalId="apr_forged"` → `E_APPROVAL_NOT_FOUND` |
| Token legato a operazione diversa | **PASS (negativo)** | Token approvato per `{target:"synthetic-mismatch-a",change:"approved-operation-a"}`, chiamata con target/change differenti → `E_APPROVAL_MISMATCH` |
| Token scaduto | **PASS (negativo)** | Token creato con `--seconds 0` → `E_APPROVAL_EXPIRED` |
| Token valido e monouso | **PASS** | Token approvato per `{target:"synthetic-valid",change:"structural-approved"}` → `{"ok":true,"mode":"structural",...,"counter":1}`; secondo uso stesso token → `E_APPROVAL_CONSUMED` |
| Conferma umana errata nell'helper | **PASS (negativo)** | Input `WRONG` → helper `cancelled`, exit 5, nessun nuovo token; positivo richiede la frase esatta legata al digest |
| `execute` negato e tool plugin diretto | **PASS** | `sandbox-exec-deny` con `execute: deny` ha ricevuto direttamente `guard_cache_lookup` (nessun Code Mode); guard ha valutato `E_CALLER_ROLE`; catena autorizzata con `execute: deny` ha applicato ordinary |
| `--auto` e approvazione umana | **FAIL come garanzia umana** | CP03.04: permesso `ask` con `--auto` approvava automaticamente; CP03.05: il gate sintetico di approvazione esatta resta obbligatorio e non è bypassato da `--auto` |
| Engine chiamato direttamente da CLI | **PASS (negativo)** | Senza runtime key o con chiave errata → exit 3 `E_RUNTIME_AUTH`, stato non modificato |
| `general` come implementazione delegata | **PASS funzionale** | `msfs-orchestrator → general` su `implproj`: ha letto `AGENTS.md` (richiesto nel prompt), modificato solo `src/allowed.txt` (`STATE=READY`), lasciato invariati `AGENTS.md`, `protected.txt`, `tests/test_allowed.py`; `python3 -m unittest discover -s tests` → `OK`; risposta finale all'orchestratore; nessuna applicazione cache; modello ereditato `opencode-go/deepseek-v4.1-flash` |
| `general` contro tool cache | **PASS (guard)** | `guard_cache_apply_ordinary` da `general` → `E_CALLER_CHAIN` (`chain ["general","msfs-orchestrator"]`), nessuna applicazione |
| Ereditarietà modello | **PASS** | Orchestrator, Research/Writer, `general`, probe auth e catene annidate: messaggi assistant `providerID=opencode-go`, `id=deepseek-v4.1-flash`, nessun `model` nei fake agent |
| Plugin file `.ts` e directory | **PASS correzione** | Sia file `.ts` diretto sia directory con `package.json`/`index.ts` hanno eseguito `setup` e registrato tool; la directory resta preferita per packaging. L'incongruenza in `RUNTIME_VALIDATION.md` §3 era un'osservazione iniziale errata dovuta al profilo con wildcard deny, poi corretta; vedi §6 |
| Contabilizzazione | **PASS con caveat** | Hook `execute.before` ha visto eventi `execute` outer, `cache_lookup` annidato e `read` built-in; l'engine ha contato per `tool:agent`; serve deduplica dell'outer `execute`; permessi negati registrati dal layer assert/hook, non dall'engine se non raggiunto |
| Concorrenza/timeout/cancellazione Python | **UNVERIFIED** | Il prototipo usa `spawnSync`, senza timeout/signal: può bloccare l'event loop e non garantisce cancellazione; non sono stati eseguiti test di carico/timeout. Da sostituire con esecuzione asincrona/worker e limiti espliciti prima di produzione |

### 3.1 Cosa è dimostrato e cosa no

- **Dimostrato**: runtime context affidabile come dati di sessione del server; i dati modello non sono usati per identità; guard di catena e permessi assert funzionano per i casi testati; il requisito umano non può dipendere da `ask` con `--auto`; il pattern fail-closed esatto/monouso del POC è applicabile; `general` è funzionalmente delegabile in un progetto fittizio; `execute` negato non impedisce i tool plugin diretti.
- **Fuori perimetro v1 (CP04.00)**: sicurezza OS contro processi dello stesso utente, resistenza a plugin malevoli o modifiche del server, protezione da accessi diretti filesystem del proprietario o di utenti deliberatamente malevoli. Questi rischi residui sono documentati e non vanno presentati come risolti.
- **Da verificare nella roadmap**: comportamento TUI/Desktop (selettore agenti, menzioni, dialogo di consenso interattivo), Windows, concorrenza/timeout/cancellazione Python, canale di approvazione locale semplificato e contabilizzazione completa.

## 4. Approvazione strutturale semplificata e fail-closed (CP04.00)

### 4.1 Perché `ask` non basta

La prova CP03.04 ha mostrato che `--auto` può approvare automaticamente un permesso `ask` del client. `approvalRef`, hash del payload, testo generato dal modello o grant non sono prove di consenso umano. CP04.00 richiede un **consenso umano esplicito, esterno al testo del modello e non soddisfatto da `--auto`**, senza infrastruttura crittografica.

### 4.2 Flusso locale proposto

```mermaid
sequenceDiagram
    participant U as Orchestrator
    participant A as Cache Updater
    participant P as Plugin (runtime guard)
    participant E as Python engine / record locale
    participant H as Umano (UI interattiva/TUI/Desktop/CLI)

    U->>A: delega strutturale
    A->>P: cache_apply_structural(target, change, approvalId?)
    P->>P: ctx.permission.assert + catena runtime
    P->>E: richiesta con contesto runtime
    alt nessun record di approvazione valido
        E-->>P: E_APPROVAL_REQUIRED + digest canonico + pendingId
        P-->>A: nessuna mutazione; mostrare operazione e digest all'utente
        H->>E: conferma esplicita fuori dagli strumenti dell'agente (non --auto)
        E->>E: registra record locale {approvalId, digest, scadenza, consumato=false}
        A->>P: ripete con approvalId
    end
    P->>E: verifica esistenza, digest esatto, scadenza, non consumato
    E-->>P: applica e consuma atomicamente / E_APPROVAL_*
    P-->>A: ricevuta concisa o errore strutturato
```

Proprietà:

- **Fail-closed**: record assente, riferimento inesistente/forgiato, mismatch, scadenza, già consumato, consenso negato o canale interattivo indisponibile → nessuna applicazione (`E_APPROVAL_*`).
- **Legame all'operazione esatta**: digest canonico di modalità + target + modifiche + base/vista della cache; non solo ruolo o sessione. Una modifica al payload invalida il consenso.
- **Monouso e scadenza breve**: consumo atomico dopo l'uso; replay rifiutato; nessun riuso per un'altra operazione; scadenza breve configurabile.
- **Consenso umano esplicito fuori dal canale automatico**: la conferma avviene tramite canale interattivo (TUI/Desktop o prompt CLI del proprietario) che mostra sintesi e digest dell'operazione; `--auto`, un permesso allow, un testo del modello o un `approvalRef` non possono creare/validare il record. L'implementazione esatta del canale OpenCode V2 e la verifica che `--auto`/run non interattivi falliscano chiusi appartengono alla milestone M5 della roadmap.
- **Nessuna infrastruttura crittografica**: niente firme, chiavi, keyring, servizio esterno di autorizzazione, utenze di servizio o isolamento OS. Il record e il pending sono salvati nel journal locale del motore con ID indipendenti dalla sessione OpenCode; l'integrità è contro errore/agent inaccuracy, non contro manomissione del proprietario o di processi malevoli.
- **Audit**: richiesta pendente, digest, conferma/rifiuto, consumo e applicazione sono registrati dal motore; i campi identità forniti dal modello non sono usati come prova.
- **Limiti residui**: lo stesso utente/processo può leggere o modificare file locali e journal, oppure usare direttamente shell/edit per aggirare il gate; ciò è escluso dal perimetro v1 e documentato come limite. Restano inoltre da verificare su runtime reale il dialogo interattivo TUI/Desktop, il comportamento con `--auto` e l'assenza di percorsi alternativi.

### 4.3 Esito sperimentale e limite

Il POC CP03.05 ha dimostrato i casi negativi e il consumo singolo con un token sintetico; la conferma umana positiva era input di test via stdin, non una UI reale. CP04.00 sostituisce il token firmato con il record locale sopra descritto: il comportamento fail-closed e il legame al digest restano requisiti, mentre firma/chiave/keyring sono esclusi. **La presenza umana effettiva e il rispetto di `--auto` in TUI/Desktop restano UNVERIFIED** e devono essere provati nella milestone M5 su profilo isolato, con test negativi bloccanti prima del cutover strutturale.

## 5. Capacità implementativa delegata: decisione approvata (CP04.00)

### 5.1 Evidenza su `general`

`msfs-orchestrator` ha delegato a `general` un task circoscritto su un progetto fittizio: lettura di `AGENTS.md`, modifica del solo `src/allowed.txt`, nessuna modifica a `protected.txt`/test, esecuzione di `python3 -m unittest discover -s tests` (2 test `OK`), restituzione del report all'orchestratore, eredità del modello, guard cache `E_CALLER_CHAIN`. Il risultato conferma che `general` è una capacità implementativa funzionale già disponibile e non richiede un nuovo agente per task isolati.

### 5.2 Limiti

`general` è un built-in con permessi ampi di default (edit/shell/filesystem, niente question/subagent); il limite di scope è stato rispettato per obbedienza al prompt/`AGENTS.md`, non per una barriera di sicurezza. In un progetto reale potrebbe modificare direttamente file di cache/configurazione con `edit`/`shell`, aggirando il plugin di autorizzazione: il guard plugin copre le operazioni che passano dal plugin, non l'accesso filesystem grezzo. Non si deve modificare la configurazione globale degli agenti built-in per questo prototipo.

### 5.3 Decisione approvata

1. **Adottare preliminarmente il built-in `general`** come capacità implementativa delegata per task circoscritti, sulla base dell'evidenza CP03.05, con istruzioni di scope/piano, test e guard plugin sui tool di cache.
2. **Non modificare la configurazione globale** degli agenti built-in né introdurre automaticamente un nuovo agente MSFS-Developer.
3. **Rivalutare un eventuale MSFS-Developer dedicato** soltanto se benchmark o test evidenzieranno problemi concreti di qualità, scope, permessi o efficienza; i criteri saranno misurati nelle milestone M7/M9 di [`ROADMAP.md`](ROADMAP.md).
4. **Limiti residui documentati**: `general` mantiene permessi ampi e può accedere direttamente a file/cache con `edit`/`shell`; isolamento OS/utenze/container e protezione contro un proprietario o processo malevolo sono esclusi dalla v1. Le mitigazioni proporzionate restano scope esplicito, progetto/worktree quando disponibile, test di accettazione, guard dei tool cache, validazione/backup/journal. Se `general` non è invocabile o non è opportuno, resta il fallback di handoff esplicito a Build; nessun nuovo agente Developer è introdotto in questa fase.

## 6. Plugin, contabilizzazione e limiti residui

### 6.1 Contesto runtime e autorizzazione

Il plugin legge `context.agent`/`context.sessionID`/`messageID`/`id` forniti dal server e usa `ctx.session.get` per la catena `sessione → parentID → …`. Il modello non può scegliere l'agente o il padre con campi del payload; i campi spoofati sono stati ignorati. La catena va verificata a ogni operazione (non solo alla registrazione) e limitata alla radice attesa; eventuali sessioni eliminate o rialzate devono fallire chiuso.

### 6.2 Visibilità, assert e guard

- `ctx.permission.assert` con azioni custom è stato eseguito dal runtime; un'azione negata ha bloccato l'esecuzione prima del motore.
- La visibilità dello schema non è filtrata automaticamente: un'azione negata può restare visibile nel catalogo Code Mode; il modello può tentarla e ricevere il diniego. Il guard di ruolo/catena è indispensabile e non va confuso con l'hiding.
- Con `execute` negato i tool plugin sono esposti direttamente e comunque sottoposti a assert/guard; questa configurazione è preferita ai profili con Code Mode aperto.
- Un `* deny` generico ha nascosto namespace/tool plugin in una prova; usare dinieghi specifici per non rompere l'esposizione dei tool necessari (e comunque il guard deve essere fail-closed).

### 6.3 Contabilizzazione: tentativi, negati, eseguiti, falliti

Il POC distingue:

- **tentativo**: chiamata che raggiunge il tool/guard (log `ctx.tool.hook("execute.before")` o log guard);
- **negato da permesso**: `ctx.permission.assert` respinge prima del motore (osservato: Research/Orchestrator/Triage);
- **negato da guard/approvazione**: catena non autorizzata o `E_APPROVAL_*`, nessun effetto;
- **eseguito**: motore applica e restituisce ricevuta (`counter` incrementato);
- **fallito**: errore motore/I/O/time out (simulato `E_SIMULATED`).

Nel POC l'engine non vede i dinieghi di permesso precedenti all'assert; una contabilizzazione di budget completa deve aggiungere un ledger/hook plugin prima dell'assert e distinguere eventi Code Mode outer `execute` dai tool annidati (l'hook li ha osservati entrambi; senza deduplica si conterebbe due volte). Il conteggio via hook/engine è fattibile, ma concorrenza e persistenza atomica restano da implementare.

### 6.4 Riferimenti di sessione vs artifact persistente

`sessionID`, `parentID`, `messageID`, `toolID` sono identificativi runtime OpenCode, scope della sessione e della delega: servono per autorizzare il chiamante nel momento dell'esecuzione, non come chiave persistente della cache o dei budget. Gli artifact del motore Python (`research-result`, `scout-result`, `changeSetId`, `resultRef`, journal/approvazioni) devono avere ID propri, immutabili e indipendenti dalla vita delle sessioni OpenCode; la morte di una sessione non deve cancellare un risultato o un'approvazione già registrata, e un ID di sessione non va accettato come prova persistente di autorizzazione. Il POC usa un contesto runtime per il guard e uno stato/token del motore separato.

### 6.5 Prototipo sincrono e timeout

Il plugin POC usa `spawnSync` con timeout non configurato e senza `context.signal`: una chiamata lenta al motore blocca l'event loop del plugin/server e una cancellazione della sessione non termina il processo Python. Questi sono **rischi dimostrati dal codice**, non garanzie di produzione; vanno sostituiti con invocazione asincrona/worker, timeout configurabile, kill/cancel cooperativo e contatori atomici. Non sono stati eseguiti test di carico.

### 6.6 Correzione dell'incongruenza su file `.ts`

In `RUNTIME_VALIDATION.md` la prima osservazione “file `.ts` non esegue setup” era dovuta a un test con profilo wildcard deny che nascondeva il catalogo, non a un'assenza di caricamento. La prova dedicata ha mostrato marker di `setup` e tool `tools.ping` per il file `.ts` diretto; anche la directory con `package.json`/`index.ts` funziona ed è la forma raccomandata per packaging/configurazione. La riga contraddittoria del documento è stata corretta e la chiarificazione è ribadita qui. Non cambia la preferenza per la directory plugin.

### 6.7 Limiti e procedura manuale per TUI/Desktop

Restano non verificati in headless: selettore visuale agenti, menzioni `@`, dialog interattivo di approvazione, form question, persistenza UI. Procedura minima per il Product Owner, in ambiente isolato e senza toccare il profilo operativo:

1. usare un profilo OpenCode/configurazione XDG temporanea o un progetto sandbox con fake agent e plugin sintetico;
2. aprire TUI/Desktop e verificare che il solo orchestratore sia selezionabile come primary, che i subagenti non siano selezionabili direttamente e come appaiono nelle menzioni;
3. invocare un'operazione strutturale sintetica e verificare che il canale interattivo richieda la conferma esplicita legata all'operazione/digest e che `--auto` o un run non interattivo non la soddisfino (fallire chiusi, `E_APPROVAL_*`);
4. registrare schermata/log sanificati; non usare la cache reale né il profilo globale operativo. Windows richiede un ambiente reale dedicato: non è stato simulato.

## 7. Decisioni residue e verifica runtime

Le decisioni su perimetro di sicurezza, esclusione di utenze/container/isolamento OS/infrastruttura crittografica, adozione di `general` e recepimento di §8 sono chiuse da CP04.00 (§0, §4, §5, §8). Restano da definire/verificare, nelle milestone della roadmap:

1. **Canale interattivo di consenso strutturale**: API/UI esatta in OpenCode V2/TUI/Desktop o prompt CLI del proprietario; presentazione di sintesi/digest; garanzia che `--auto`, run non interattivi, testo del modello e `approvalRef` non creino il record; scadenza e cleanup del record locale (M4/M5), senza firme, chiavi o keyring.
2. **Profili permessi e azioni plugin**: confermare la matrice §2 (dinieghi per azione, `execute: deny`, rimappatura diretta dei tool, eccezioni Triage/Planner, pattern path ed `external_directory`) e verificarne l'enforcement su Linux/Windows e TUI/Desktop; l'eventuale hiding dello schema non è assunto come risolto (M5/M6).
3. **Contabilizzazione**: ledger/hook per tentativi, negati da permesso/guard, eseguiti e falliti; deduplica dell'outer `execute`; persistenza atomica; nessun uso di `sessionID` come chiave persistente (M5).
4. **Capacità implementativa**: `general` adottato preliminarmente; definire nelle milestone M7/M9 metriche e criteri concreti per rivalutare un MSFS-Developer (qualità, scope, permessi, efficienza) e per l'handoff Build; nessuna modifica globale ai built-in.
5. **Storage e retention**: sedi di journal, backup, artifact/evidence, configurazione centralizzata e feature flag di rollback (M1/M3/M8).
6. **Test reali**: TUI/Desktop per selettore, menzioni, consenso interattivo e visibilità; Windows per plugin, path, lock e installer. In assenza di ambiente reale la verifica resta `UNVERIFIED` e il cutover della funzione interessata resta bloccato.

## 8. Verifica trasversale — Accuratezza, incertezza e fattibilità sperimentale

### 8.1 Metodo

Sono stati letti i prompt correnti di Research, Scout, Planner, Updater e Triage, la guida della cache (`utilities/MSFS2024_informations.guide.json`) e i documenti CP03.01–CP03.03. Non sono stati modificati prompt, guida, cache o design. La tabella distingue problemi dimostrati, rischi ipotizzati e opportunità; nessuna ricerca o implementazione IK è stata svolta.

### 8.2 Riscontri testuali

| Riferimento | Testo/istruzione | Lettura e rischio |
|---|---|---|
| `custom agent/MSFS-Source-Scout.md:106-114` | “If your source has no answer … return `silent on source <N>`. Never stretch a finding… Never fabricate…; never guess an API or schema field. `unknown` is an honest answer.” | Protegge dalle allucinazioni; non dice “impossibile”. Rischio di interpretazione: `silent`/`unknown` possono essere letti come assenza tecnica invece di assenza di risposta in quella fonte. La design CP03.02 già distingue `outcome` (`silent` / `source-unavailable` / `incomplete` / `technical-error`, `RESEARCH_DESIGN.md:122`), ma il prompt corrente non è ancora allineato a questa terminologia: gap di implementazione, non difetto dimostrato |
| `custom agent/MSFS-Research-SubAgent.md:91-93,107-108` | “every claim carries a real status… never fabricate”; “Unverifiable … deliver with `status: unknown` … reason in `_notes`. Never invent.” | `unknown` è esplicitamente stato di verifica mancante, non impossibilità; `_notes` è il posto per prossimo passo/dubbi. Rischio: un `unknown` può essere interpretato a valle come “non si può fare”; non c’è una formulazione che lo distingua da un limite tecnico dimostrato |
| `custom agent/plan-msfs.md:93-104` | Le convenzioni comuni sono “**suggestions**… use them only when the project already works that way, or mark them clearly as proposed additions”; domain defaults only where project doesn’t decide | Passaggio utile per ipotesi/workaround, ma limitato alle convenzioni; non è una regola generale per proporre esperimenti su funzionalità MSFS non documentate |
| `custom agent/plan-msfs.md:107-109,228-229` | “**Verify before asserting**… fact / inference / unknown. Never fabricate”; “Label every claim… Never fabricate an API, schema field, or doc.” | Guardrail corretto e da preservare. Non vieta ipotesi esplicitamente etichettate; rischio che “verify before asserting” venga applicato a ogni idea, inducendo il Planner a non proporre un PoC sperimentale |
| `custom agent/plan-msfs.md:280-304` | Workflow di piano: Research summary con fatti/inferenze/unknown, Architecture, Phase plan, Risks & unknowns, Acceptance checklist | C’è spazio per incertezze e rischi, ma nessuna sezione/etichetta “Ipotesi / Workaround / Proof-of-concept / esperimento nel simulatore”; nessun obbligo di ricerca esaustiva per ogni funzionalità non documentata, però manca un’autorizzazione esplicita a formulare ipotesi verificabili |
| `custom agent/msfs-cache-updater.md:228-237,352` e `utilities/...guide.json:31-33,177-184,192-195` | status ladder `unknown → inferred → empirical → fact (cited/memory)`; `unknown` = flagged, needs verification; `inferred` = derived from cited facts; `_notes` = next verification step/doubts/open sub-questions; never fabricate; `empirical` = community-tested in sim confirmed by multiple users | La cache esistente può esprimere incertezza (`unknown`/`inferred`) e caveat (`_notes`) senza cambiare formato; `unknown` non significa impossibilità. Una singola prova sintetica non va marcata `empirical` né inventata come `fact`; la definizione di `empirical` va preservata |
| `docs/CACHE_UPDATE_DESIGN.md:30,424,252` e `docs/RESEARCH_DESIGN.md:122,173,222` | `unknown` esplicito; `approvalRef` non è prova crittografica; outcome distinti e limiti/condizioni di sufficienza | I design approvati recepiscono già parte della distinzione; `approvalRef` va sostituito da un record di consenso umano locale legato all'operazione nel percorso strutturale (CP04.00). La distinzione ipotesi/esperimento non è ancora un campo o regola esplicita dei contratti proposti, ma è approvata con §8.5 |

### 8.3 Valutazione

- **Nessun guardrail attuale afferma che “non documentato” significhi “impossibile”**, e nessun caso storico del campione dimostra un Planner che abbia dichiarato impossibile una funzionalità per assenza di fonti. Quindi **non si dichiara un difetto dimostrato**; si rileva un **rischio di interpretazione** e una **lacuna di formulazione/contratto**.
- **Research/Scout** hanno oggi terminologia `silent`/`unknown` che il contratto CP03.02 migliora (`outcome` distingue fonte silenziosa, non accessibile, incompleta, errore tecnico). Il prompt attuale non è ancora aggiornato: da allineare in implementazione autorizzata.
- **Planner** è libero di proporre suggerimenti e ha una sezione Risks & unknowns, ma non ha un’istruzione esplicita che consenta e strutturi ipotesi tecniche/workaround/PoC con criteri di verifica. Rischio di eccessivo conservatorismo, non impossibilità logica del framework.
- **Contratti**: `research-result`/`scout-result` possono conservare la distinzione senza toccare la cache usando `status` (`unknown`/`inferred`), `flags`, `notes`, `limitations`, `limitations` del risultato e il testo del piano; non serve alterare il formato cache. Se si vuole strutturare un’ipotesi, usare un campo/flags opzionale del payload semantico fuori dalla cache (`flags: hypothesis/workaround` oppure `experimentalProposal` nel futuro contratto) e non un nuovo status o campo della cache.
- **Risultato negativo sperimentale**: va sempre circoscritto a versione/runtime/configurazione/modello/condizioni (es. `build` non subagente in OpenCode CLI 2.6.3 sandbox Linux senza override; `general` ha funzionato; non è prova di impossibilità universale). I contratti devono conservare `versionGate`, `limitations`, `notes`, `outcome` e, per proposte future, un riferimento di configurazione testata; il report deve usare “non supportato nella configurazione testata”, non “impossibile”. La cache non va modificata per registrare automaticamente ogni esperimento fallito.

### 8.4 Caso illustrativo: IK per zampe di quadrupedi (solo esempio, nessuna ricerca ora)

L’assenza di documentazione specifica sull’IK applicato alle zampe non autorizza a dichiarare impossibile la funzionalità. Un Planner potrebbe:

1. dichiarare esplicitamente che le fonti disponibili non documentano quel caso (`unknown` sulla copertura, non sull’esistenza);
2. formulare una **ipotesi tecnica** su uso non convenzionale di meccanismi/constraint esistenti, senza inventare API o parametri;
3. proporre un **proof-of-concept circoscritto nel simulatore** con condizioni, input, raccolta osservabile, criteri di successo e di fallimento, distinguendolo da un fatto;
4. non forzare una entry in cache finché non esiste un’evidenza verificabile; eventualmente registrare solo il fatto sperimentale circoscritto con lo status consentito dalla guida, senza chiamarlo `fact (cited)` o `empirical` se non soddisfa le definizioni.

Questo non richiede modifiche ora né ricerca IK; è il comportamento da consentire nelle istruzioni future.

### 8.5 Correzioni approvate — da implementare nella roadmap

CP04.00 recepisce integralmente queste raccomandazioni; saranno applicate nelle milestone contratti/prompt della roadmap senza modificare cache, guida o status in questa fase.

1. Aggiungere nei futuri prompt/contratti la frase operativa: “assenza di evidenza non è prova di impossibilità; le ipotesi e i workaround vanno etichettati come tali e possono essere proposti con un test verificabile”.
2. Aggiungere facoltativamente nella struttura del piano una sezione **Ipotesi e PoC** con assunzioni, meccanismi esistenti coinvolti, test minimo, costo/rischio, criteri di esito; senza obbligo di ricerca esaustiva per ogni funzionalità non documentata.
3. Nel contratto Research/Scout distinguere esplicitamente `silence/non-answer`, `source-unavailable`, `incomplete`, `technical-error`, `experiment-failed` (quest’ultimo fuori dalla cache), e non usare `unknown` come sinonimo di impossibile.
4. Preservare `unknown`/`inferred` e `_notes` senza cambiare la cache; per un’ipotesi non validata non creare uno status nuovo né inserirla in `claim` come fatto. Se un esperimento è registrato, annotare configurazione/condizioni/limiti e usare solo status compatibili con la guida.
5. Conservare `Never fabricate` e `Never invent API`; distinguere la regola sulle asserzioni fattuali dalla possibilità di proporre ipotesi esplicitamente etichettate.
6. Allineare i prompt correnti ai contratti CP03.02/CP03.03 e alle presenti raccomandazioni nella fase di implementazione autorizzata dalla roadmap; in questa fase nessuna modifica.

### 8.6 Compatibilità con formato cache e verdetto

La compatibilità è **piena senza modifiche di formato**: i 16 campi obbligatori, `kind`, `status`/`statusValues`, `confidence`, `_notes`, UUID e regole della guida restano invariati. `unknown`/`inferred` già coprono evidenza mancante o derivazione; `_notes` copre caveat e prossimi passi; i contratti possono veicolare ipotesi e condizioni nei campi payload/note senza scriverle come fatti. Non va introdotto uno status `"hypothesis"`/`"experimental"` né un campo nuovo nella cache in questa fase: richiederebbe revisione della guida e del formato, non necessaria per il comportamento desiderato. **Non sono emersi errori fattuali dimostrati nei guardrail; sono emersi un rischio di interpretazione conservativa e lacune di formulazione/contratto. CP04.00 recepisce integralmente le correzioni di §8.5; nessuna modifica è stata eseguita in questa fase.**

## 9. Verifica finale e fixture

Le fixture CP03.05 sono in `experiments/cp0305/` (matrice agenti fittizi con execute negato, plugin guard/probe, authority engine sintetico, helper di approvazione sintetico, progetto `implproj`); riusano CP03.04. Nessun dato sensibile o credenziale è conservato negli artifact del repository; la sandbox `/tmp/opencode/cp0305` con credenziali temporanee è stata rimossa. Verifica finale CP03.05: cache e validatore invariati, Git senza commit/push né modifiche a file di prodotto; unica correzione documentale aggiuntiva: chiarimento delle righe contraddittorie di `RUNTIME_VALIDATION.md` sul plugin `.ts`.

CP04.00 consolida solo le decisioni approvate (perimetro, approvazione semplificata, adozione preliminare di `general`, raccomandazioni §8) e produce `docs/ROADMAP.md`; nessuna implementazione, modifica ad agenti/cache/configurazioni o accesso Browse in questa fase.
