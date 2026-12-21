# M9.12.01 — Chiusura mirata della capability filesystem

**Data:** 20 dicembre 2026  
**Stato:** chiusura mirata della capability filesystem implementata e verificata deterministicamente su Linux; **Auditor indipendente: PASS WITH NOTES** dopo cicli preliminari **BLOCK**; nessuna nuova invocazione LLM/benchmark, E1/D7 non rieseguiti senza autorizzazione esplicita, nessun commit/stage/push/merge/cutover/installazione globale/Browse; Triage, cache, contratti, workflow E1 e M9.09 preservati; report precedenti preservati senza modifiche.

## 1. Perimetro e chiarimento M9.12 B2

M9.12 aveva documentato B2 come limite fail-closed: i root SDK/Docs/Samples o REPO/STAGING contenuti nel workspace non erano autorizzabili dai pattern frontmatter perché il runtime restituisce risorse workspace-relative. Il Product Owner ha richiesto che i root configurati siano accessibili **sia dentro sia fuori dal workspace**, mantenendo l'isolamento dei path omonimi non correlati.

M9.12.01 sostituisce quel limite. La verifica è stata eseguita su OpenCode V2 **2.6.5**, registrato come nuovo baseline di runtime: il binario esatto 2.6.4 non è più presente nel percorso atteso, quindi la parità esatta 2.6.4 resta **UNVERIFIED**. Il cambio di versione del runtime è distinto dalle modifiche di prodotto; non sono state eseguite misure di prestazione agentica.

## 2. Risultanze runtime (OpenCode 2.6.5, non-LLM)

- `FileAccess.resolve` restituisce risorse **workspace-relative** per path dentro il workspace e risorse **assolute + gating `external_directory`** per path esterni.
- Il frontmatter statico non può esprimere in modo sicuro root configurati relativi al workspace, che dipendono dalla sessione; wildcard/suffix relativi ampi violerebbero l'isolamento di path omonimi non correlati.
- Non esiste una API non persistente di elevazione per singola chiamata. L'hook `permission.evaluate` può forzare `deny` ma non elevare un iniziale deny.
- Il runtime supporta:
  - `ctx.session.get` con `location.directory`;
  - `ctx.session.update` con regole sessione persistenti e last-match-wins; gli aggiornamenti applicano **`metadata` e poi `permissions` in modo sequenziale, non atomico**;
  - `ctx.session.list` per sessioni attive e archiviate;
  - `ctx.event.subscribe` per `session.agent.selected`, eventi tool/lifecycle e shutdown;
  - hook `permission.evaluate` con `sessionID`, `agent`, `action`, `resources`, `source`, `effect`.
- Evidenza ottenuta tramite ispezione read-only del sorgente embedded 2.6.5 e probe isolati non-LLM in XDG temporanea, poi rimossi.

## 3. Modifiche di prodotto

Nessun nuovo servizio, livello, agente o tool oltre all'azione `msfs_root_search` nel catalogo/policy/profili esistenti; nessuna modifica a schema/contratti/ingest.

### 3.1 Root configurati e filesystem guard

- Aggiunto comando CLI read-only `config roots` in `msfs_engine/cli.py` per restituire i root risolti SDK/docs/samples/staging; il plugin li carica in `setup` con `loadConfiguredRoots`.
- Aggiunto `createFilesystemGuard` in `plugin/msfs-cache/runtime.mjs` e hook in `plugin/msfs-cache/index.ts` con scope per ruolo:
  - Research/Scout: SDK/docs/samples configurati;
  - Updater: REPO (`engineRoot`) + staging;
  - Planner: workspace + root configurati;
  - Orchestrator: workspace;
  - Writer: nessun accesso filesystem (solo tool plugin).
- Controlli realpath/tilde/symlink e contenimento: rifiutati path host non autorizzati, traversal e escape via symlink; preservati accesso workspace Orchestrator/Planner e autorizzazioni frontmatter per root esterni.
- Per target di root configurati **dentro il workspace** viene aggiunta solo una regola sessione `read` **esatta** workspace-relative; nessun grant wildcard/suffix e nessuna autorizzazione per path omonimi non correlati. I root esterni restano autorizzati dalle regole frontmatter esatte radice/`root/*`.

### 3.2 Grant sessione transazionali e recovery

- Ordine grant: ledger metadata **prima**, poi regola permesso esatta con update separato, con verifica after-write e rollback difensivo se il ledger risultasse mancante dopo la scrittura permesso.
- Ordine revoca/cleanup: rimozione della regola permesso **prima**, mantenendo il ledger; solo dopo successo rimozione del ledger metadata con update separato.
- Nessun aggiornamento combinato metadata+permissions usato per ownership; fallimenti o esiti ambigui restano pending/releasing e vengono ritentati.
- Riconciliazione ispeziona lo stato reale di permessi e metadata, rimuove solo regole esatte possedute dal ledger e preserva regole/metadata utente non correlati.
- All'avvio la riconciliazione scansiona sessioni attive e archiviate prima di esporre i tool; un fallimento della lista sessioni resta visibile (`listPending`/`listError`) e viene ritentato via hook, eventi e timer.
- Con le scritture ordinate un hard SIGKILL nel percorso normale lascia solo stato ledger-only senza autorità oppure ledger+regola, quest'ultima rimossa dalla riconciliazione al successivo startup; non viene creato un rule senza ledger.

### 3.3 Scadenza, recupero e agent switch

- `onPermissionEvaluate` scade i grant prima dei ritorni anticipati e riconcilia qualunque stato plugin-ledger/grant/pending per la sessione, inclusi ruoli non scoped.
- Se la lettura corrente era consentita da un grant scaduto/pending/releasing/stale o da una regola rimossa dal cleanup, l'evaluate forza `deny`; un cleanup fallito forza `deny`. Un grant attivo valido mantiene `allow`.
- I grant registrano ruolo/agente; mismatch vengono rilasciati. L'evento runtime `session.agent.selected` è sottoscritto e rilascia tutti i grant plugin della sessione.
- Aggiunto timer TTL/retry limitato e `unref`, con cleanup allo shutdown; la riconciliazione periodica copre anche pending e fallimenti lista.

### 3.4 `root_search`

- Aggiunto tool plugin `root_search` / azione `msfs_root_search` in `msfs_engine/tooling.py` (catalogo/policy/profili, **17 tool** totali), ruoli `research`, `scout`, `planner`.
- Ricerca deterministica, bounded, read-only in modalità `content` e `files`, con `root`/`path`/`include`/`caseSensitive`/`maxResults`/`maxFileBytes`/`maxTotalBytes`.
- Contenimento rigoroso nei root configurati: rifiuto di path assoluti/traversal/NUL, skip di componenti/file symlink; mai workspace o path host.
- Match compatti con `path` = **path assoluto risolto direttamente usabile da `read`**, più `root`/`relativePath` e, per content, `line`/`snippet`.
- Root sovrapposti deduplicati ancestor-first in modo indipendente dall'ordine; root configurati symlink risolti coerentemente al target reale. Descrizione tool allineata a `path` assoluto + `relativePath`.
- Prompt Research/Scout aggiornati per usare `root_search` e poi `read` sul path assoluto restituito; `glob`/`grep` built-in restano final-deny per loro. Planner preserva workspace `glob`/`grep` e usa `root_search` per i root configurati.
- Regole permessi/installer M9.12 preservate con root esatti e deny traversal precisi; profili plugin rigenerati a 17 tool.

## 4. Gap `research-result` parziale (#3)

Nessuna modifica a contratti/schema/ingest. Analisi conclusiva:

- `research-result` non possiede un marcatore esplicito `outcome`/parzialità; `ingest` riconosce esplicitamente solo `partialResultRefs` o `scout-result` con `outcome=incomplete`. Un `research-result` parziale con `limitations` può quindi classificarsi come completato/pronto.
- Non esiste mutazione automatica della cache né cancellazione dell'artifact: l'artifact resta immutabile e sigillato; senza ricevuta valida si ottiene `item-not-applied`/pending reconciliation che blocca il cleanup sicuro; `resolve` richiede una disposizione esplicita semanticamente motivata; `apply` richiede un change-set valido esplicito e preserva stati/evidenze/note dei finding.
- Il residuo è quindi di classificazione/UX e possibile omissione del modello nel riportare le limitazioni nelle note cache, non mutazione impropria deterministica o perdita di evidenza.
- Mitigazione operativa: l'Updater registra `partialResultRefs`/stato attivo per i risultati Research parziali finché il lavoro completo non viene risolto. Un intervento contrattuale è fuori scope.

## 5. Verifica deterministica ed evidenze

- `python3 -B -m unittest discover -s tests -p 'test_*.py'` → **176 test Python OK** (exit 0).
- `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **17 pass, 0 fail** (exit 0).
- `node --check` su `runtime.mjs`/`index.ts` superato; nessuna `__pycache__`/`.pyc` o probe temporaneo residuo.
- Copertura deterministica nuova/aggiornata:
  - `config roots`, `root_search` content/files/literal/case/include/limiti/symlink/traversal/ruoli, round-trip path assoluto, overlap in entrambi gli ordini di root inclusi child-before-parent;
  - guard e permessi sessione: scritture ordinate, fallimenti parziali grant/revoca, stati crash/restart, refcount concorrente, riconciliazione startup attive+archiviate, preservazione regole utente, agent switch, timer TTL, retry lista startup via hook/eventi/timer;
  - lettura di path da `root_search` per root workspace-contained, esterni, symlink, spazi/Unicode/apostrofi;
  - prompt, catalogo 17 tool, garanzie Triage/cache/M9.09.
- Probe isolati non-LLM: campi evento permission evaluate, payload `session.agent.selected`, installazione standard temporanea con ledger+regola stale persistiti: `ctx.permission.assert` reale nega la lettura stale e lascia solo la regola utente `USER.md` e il metadata utente; `debug agents` carica il plugin senza errori; probe rimossi.
- Invarianti: Triage `eaac2d06…`; cache operativa/baseline SHA-256 `9e86abc1…`; blob git operativo `55455c41…`.

## 6. Audit

- Prima review: **BLOCK** per B1 (`root_search` restituiva path relativi non usabili da `read`) e B2 (grant sessione stale/cancellazione non recuperabile).
- Seconda review: **BLOCK** per B2-a (update metadata-first non atomico poteva orfanizzare una regola) e B2-b (scadenza/evaluate/ruoli non scoped/agent switch potevano bypassare TTL/recupero).
- Correzioni applicate: scritture ordinate ledger-first/revoca permission-first, deny in evaluate per grant stale o cleanup fallito, timer TTL/retry, eventi agente/lifecycle/shutdown, riconciliazione e retry lista; corretto anche il mirror B1/test.
- **Verdetto finale Auditor indipendente: PASS WITH NOTES**, nessun difetto bloccante.

## 7. Limiti, UNVERIFIED e note non bloccanti

- Baseline dichiarato OpenCode 2.6.5 vs parità esatta 2.6.4 **UNVERIFIED**.
- Esecuzione reale con modello, Windows reale, TUI/Desktop e simulazione reale di crash restano **UNVERIFIED**.
- Note non bloccanti Auditor: rara race concorrente read-modify-write su metadata/permission di sessione o fallimento rollback (runtime privo di update CAS); ambiguità di ownership per regola utente esatta identica; possibile loop di retry su sessione cancellata; tetto scansione startup (50 pagine × 100 per passata); cleanup dopo hard SIGKILL demanda al successivo startup; snippet content limitato ai primi 240 caratteri della riga e non centrato sul match; filename contenenti `*`/`?` fail-closed per grant controllati; descrizione `root_search` allineata.
- Residuo `research-result` parziale descritto al §4.
- Nessuna promessa di prestazioni/timeout prima di misure agentiche.

## 8. Piano minimo di re-test (non eseguito; solo dopo autorizzazione esplicita del Product Owner)

1. **D7 mirato** in sandbox standard isolata con baseline OpenCode 2.6.5 (o versione esplicitamente scelta): verificare nessuna scoperta host SDK/limite concreto per root configurati assenti, `root_search` + `read` dei path restituiti, sigillatura progressiva/ricevute concise, riuso senza reread ridondanti, risposta finale completa entro timeout invariato; includere caso root configurato dentro il workspace se fattibile in sandbox.
2. **Regressione E1 minima** solo se separatamente autorizzata, dato il cambio plugin/agenti; nessun aumento timeout o riduzione completezza; distinguere effetti prodotto da cambio versione 2.6.5; nessun risparmio prestazionale dichiarato prima di misurazioni.

## 9. File modificati

- `msfs_engine/cli.py`
- `msfs_engine/tooling.py`
- `plugin/msfs-cache/index.ts`
- `plugin/msfs-cache/runtime.mjs`
- `plugin/msfs-cache/permission-profiles.json`
- `plugin/msfs-cache/README.md`
- `plugin/msfs-cache/tests/runtime.test.mjs`
- `custom agent/OpenCode MSFS.md`
- `custom agent/msfs-cache-updater.md`
- `custom agent/MSFS-Cache-Writer-Subagent.md`
- `custom agent/MSFS-Research-SubAgent.md`
- `custom agent/MSFS-Source-Scout.md`
- `custom agent/plan-msfs.md`
- `tests/test_m5_plugin.py`
- `tests/test_m9_09_workflow_consolidation.py`
- `tests/test_m9_12_deep_research_corrections.py`
- `docs/M9_12_01_FILESYSTEM_CAPABILITY_CLOSURE.md` (questo report)
- `docs/ROADMAP.md` (paragrafo di stato M9.12.01)

Le modifiche installer/permessi M9.12 restano preservate; `docs/M9_12_DEEP_RESEARCH_CORRECTIONS.md` e tutti gli altri report M9/benchmark restano invariati. Nessun commit/staging.
