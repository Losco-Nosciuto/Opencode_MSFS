# M9.07 — Web Search Readiness & Interrupted Workflow Recovery

**Data:** 19 dicembre 2026  
**Stato:** correzioni deterministiche M9.06 implementate e verificate con test automatici; **0 nuove invocazioni LLM** (piano agentico non eseguito in attesa di approvazione), nessun nuovo agente/architettura, nessuna modifica alla cache operativa/cutover/installazione globale/commit-push-merge/Browse. Suite: **160 test Python + 11 test Node OK**; Triage invariato.

## 1. Web Search opzionale e preflight headless

### Implementazione

- Nuovo modulo read-only `msfs_engine/websearch.py` + CLI:
  `python -m msfs_engine config websearch-readiness --opencode-config-dir <dir> --directory <project> [--headless] [--require-websearch]`.
- Classificazione deterministica:
  - `configured`: `websearch` è oggetto con `provider` stringa non vuota (qualsiasi provider compatibile scelto dall'utente, incluso `random`; `{env:VAR}` risolto senza acquisire credenziali);
  - `absent`: nessuna sorgente effettiva definisce `websearch`;
  - `disabled`: `websearch` è esattamente `false`;
  - `invalid`: JSONC/JSON malformato, radice non oggetto, tipo/shape non supportato, provider mancante/vuoto/non stringa o campi extra.
- Il controllo è **read-only**: non modifica `opencode.jsonc`, non crea/acquisisce credenziali, non hardcoda provider, non espande permessi e non usa `--auto`. Supporta JSON/JSONC (commenti e virgole finali), precedenza globale → project direct (antenati→location) → `.opencode` (antenati→location) → system POSIX se presente, coerente con le fonti OpenCode V2.
- Preflight fail-closed in headless:
  - `--headless`: rifiuta `absent` (`E_WEBSEARCH_HEADLESS_UNSAFE`) e `invalid` (`E_WEBSEARCH_CONFIG_INVALID`); consente `configured` e `disabled` (`headlessProviderFormSafe=true`).
  - `--require-websearch`: richiede `configured` (`E_WEBSEARCH_NOT_READY` per `absent`/`disabled`/`invalid`).
  - Senza flag restituisce sempre il report classificato, utile a client interattivi/diagnostica.
- **Responsabilità prodotto vs harness:**
  - *Prodotto*: espone verifica e classificazione deterministiche; nessuna configurazione/credenziale viene attivata o modificata; le fonti locali SDK e `webfetch` restano indipendenti da Web Search; i profili Research/Scout restano invariati (`websearch allow`, nessun ampliamento).
  - *Harness headless*: deve invocare il preflight `--headless` (e `--require-websearch` solo per prove che richiedono davvero Web Search) prima di avviare run che possono chiamare `websearch`, e non deve avviare la run se fallisce. Se non esiste un provider già configurato e autorizzato, non deve attivarne uno autonomamente né modificare silenziosamente l'`opencode.jsonc` dell'utente: riporta la condizione e può eseguire una prova di compatibilità con Web Search esplicitamente disabilitata (`websearch: false`), che **non** dimostra il funzionamento della capability Web Search.
- **Limiti espliciti:** `configured` verifica la configurazione/default selection, non la presenza di credenziali valide, quota o disponibilità di rete del provider; `absent`/`invalid` sono bloccanti solo per harness headless (TUI/Desktop può mostrare il form interattivo); `disabled` elimina il tool Web Search ma lascia intatte fonti locali e `webfetch`; provider e credenziali restano scelte/autorizzazioni del Product Owner.

## 2. Recupero deterministico dell’ingestione dump

### Implementazione

- Nuovo modulo `msfs_engine/ingest.py` con funzione read-only `recover_state` e `recover_ingest(..., cleanup=...)`, comando CLI:
  `python -m msfs_engine ingest recover --config <engine.json> [--inventory <path>] [--cleanup] [--dry-run]`
  e tool plugin `ingest_recover` (azione `msfs_ingest_recover`, solo Updater diretto o `Updater <- Orchestrator`), senza nuovo agente o persistenza concorrente.
- Fonti riutilizzate esclusivamente: inventory JSON in staging (`staging/inventory/*_inventory.json` o path esplicito sempre dentro lo staging configurato), `ArtifactRegistry` (per `requestRef`/`resultRef`, con verifica integrità), `JournalStore`/`journal/completed/*.json` e ricevute `operation-receipt` validate. Nessun nuovo file di stato viene scritto.
- Classificazione alla ripresa:
  - `notStarted`: nessun artifact/ref e stato inventory non attivo/terminale;
  - `partial`: solo artifact parziali (es. `scout-result outcome=incomplete` o `partialResultRefs` dichiarati) oppure item attivo senza resultado finale; i `partialResultRefs` sono preservati e non reinterpretati;
  - `completed`: presenti artifact finali verificati (`research-result` o `scout-result` terminale); `resultRefs` esposti per riuso;
  - `terminalNoMutation`: esito terminale verificabile senza mutazione (inventory `cancelled`/`dropped`/`excluded`/`no-mutation` senza artifact, oppure soli Scout `silent`/`source-unavailable`);
  - `appliedChanges`: ricevute completate valide, deduplicate per `changeSetId` tra journal corrente e indice `completed`;
  - `pendingReconciliation`: transazione journal pending/escalated/rolled-back, artifact/ref dichiarati mancanti o incoerenti, ricevute mancanti/invalide, item completati non coperti da ricevuta di applicazione.
- Output di ripresa: `notStarted`/`partial`/`completed`/`terminalNoMutation`, `items[]` con stato inventario originale, `resultRefs`/`partialResultRefs`, `appliedReceipts`, `appliedChanges`, `pendingReconciliation`, `resume` (`reuseResultRefs`, `preservePartialResultRefs`, `appliedChangeSetIds`, `pending...`) e `sourceDump` con hash/confronto opzionale `sourceDumpSha256`. Nessun testo di finding/claim/snippet viene copiato o interpretato; il dump originale e gli artifact non vengono mai modificati.

## 3. Cleanup software-managed

- Rimosse le regole shell `Remove-Item` dal profilo Updater e l’istruzione manuale dal prompt; il tool `ingest_recover` (con `cleanup=true`) e il comando CLI `ingest recover --cleanup` decidono il cleanup in modo deterministico. In caso di interruzione/stato incompleto lo staging e gli artifact restano intatti per ripresa/diagnostica.
- Il cleanup è consentito solo se: inventory valido e almeno un work item; nessun item `notStarted`/`partial`; nessun `pendingReconciliation`; ogni item completato con possibile mutazione è coperto da ricevuta di applicazione valida (link esplicito `changeSetId`/`receiptId` per item o top-level) oppure ha prova terminale di nessuna mutazione; cache validata (`validate_cache_file` ok). In caso contrario restituisce `cleanup.safe=false` con motivi e `cleaned=false` senza toccare alcun file.
- Quando sicuro rimuove solo candidati transienti dichiarati/dedotti dentro `paths.staging` (inventory file, digest/extract elencati in `shaping.extracts`/`extracts`), escludendo sempre `paths.artifact`, state/journal/backup/log, cache e `sourceDump`; rimuove solo directory transienti diventate vuote. `--dry-run` riporta il piano senza cancellare.

## 4. Test deterministici aggiunti

Nuovo file `tests/test_m9_07_corrections.py` (6 test), oltre agli aggiornamenti mirati ai test M5/M9.01/M9.03 per il cleanup software-managed e al catalogo Node (18 tool):

1. `test_websearch_readiness_states_and_headless_preflight`: stati `configured/absent/disabled/invalid`, CLI e preflight `--headless`/`--require-websearch`, fail-closed.
2. `test_websearch_jsonc_project_precedence_and_interactive_compatibility`: JSONC commenti/virgole finali, override project/direct/`.opencode`, compatibilità interattiva, placeholder `{env:...}`, immutabilità byte di `opencode.jsonc`.
3. `test_ingest_recovery_classifies_interrupted_family_without_semantic_copy`: fixture famiglia interrotta con item `notStarted`/`partial`/`completed`/`terminalNoMutation`, artifact verificati, `requestRef` riuso, assenza di copia semantica di claim/snippet, preservazione dump/artifact/staging/cache, idempotenza.
4. `test_ingest_safe_cleanup_after_completed_receipt_preserves_artifacts_dump`: ricevuta applicazione valida + receipt dedupe, `--cleanup --dry-run` senza modifiche, cleanup reale solo transienti staging, cache/artifact/dump invariati e validati.
5. `test_ingest_cleanup_blocks_on_pending_transaction_and_allows_terminal_no_mutation`: receipt mancante e transazione journal attiva/rolled-back bloccano cleanup e preservano staging; esiti terminali no-mutation consentono cleanup sicuro.
6. `test_ingest_recover_tool_permissions_and_prompt_use_software_cleanup`: policy `msfs_ingest_recover` solo Updater, catena, prompt senza `Remove-Item`, Triage invariato.

**Verifiche eseguite:** `python3 -B -m unittest discover -s tests` → **160 test OK**; `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **11 test OK**. Test installazione/permessi esistenti (M5–M9.03, M8 installer, Node) verdi; cache operativa invariata `55455c41…`/validatore `OK`; Triage `eaac2d06…` invariato.

## 5. Piano minimo di verifiche agentiche (nessuna esecuzione senza approvazione)

**Stato attuale readiness operativa:** il check read-only sul workspace/config utente restituisce **`absent`** (nessun `websearch.provider` configurato; nessun provider attivato autonomamente). Quindi **W1/W2 non sono eseguibili come prova di Web Search** finché il Product Owner non configura/authorizza esplicitamente un provider compatibile; non verranno attivate credenziali né sottoscrizioni.

Piano proposto, da autorizzare esplicitamente (nessun retry automatico, stop su fallimento):

- **W0 — compatibilità senza Web Search (alternativa immediata, esplicitamente NON prova di Web Search):** 1 invocazione top-level in sandbox isolata con `websearch: false`; preflight `--headless` superato; `OpenCode MSFS` deve rispondere usando fonti locali/`webfetch` noto nella catena autorizzata Research/Scout; asserzioni: nessun form/cancellazione Web Search, fonti locali e webfetch utilizzabili, nessuna cache write. Riportare chiaramente che la capability Web Search non è stata esercitata.
- **W1 — CLI headless con Web Search configurato (solo se il Product Owner fornisce un provider già configurato e autorizzato):** 1 invocazione top-level; `config websearch-readiness --headless --require-websearch` verde in sandbox isolata con `websearch.provider` esplicito; singolo Scout/Research con brief che esegue esclusivamente una `websearch`; verificare websearch completata/errore provider esplicito (mai form cancellato), exit 0, nessun WebSocket error, nessuna cache write.
- **W2 — Server API con gestione form provider (solo con provider autorizzato):** 1 invocazione top-level su `opencode serve` isolato senza default; il client risponde a `form.created` (`Web Search`) via `POST /api/session/{id}/form/{formID}/reply` e verifica esito; distingue server/API da CLI headless. Se W1 è sufficiente e il Product Owner accetta il default configurato, W2 è opzionale.
- **W3 — TUI/Desktop isolato (opzionale, prova del Product Owner):** solo se serve distinguere il comportamento interattivo; richiede autorizzazione esplicita e sandbox XDG, mai configurazione globale.
- **F1 — interruzione dell’intera famiglia + ripresa (2 invocazioni top-level, sandbox con `websearch: false` se non disponibile provider, altrimenti provider configurato):**
  1. esecuzione dump sintetico M9 con checkpoint CP1–CP3 pre-approvati e harness in grado di osservare inventory/artifact; interrompere l’intera famiglia via API supportate (interrupt di root/figli/job rilevati con `experimental.job` o terminazione del server standalone) dopo che almeno un `resultRef` valido è persistito; verificare persistenza artifact/staging, dump hash invariato, cache invariata, nessuna duplicazione;
  2. nuova sessione di ripresa autorizzata: `ingest_recover` read-only classifica `completed`/`partial`/`notStarted`/`pendingReconciliation`, riusa i `resultRefs` già registrati senza nuovo dispatch per item completati, preserva i parziali e gli staging; completare coerentemente con Writer una sola volta; cleanup solo via `ingest_recover(cleanup=true)` se sicuro, cache validata, artifact/dump preservati.
- **E1 — dump end-to-end M9 (1 invocazione top-level):** solo dopo F1 (e W0/W1/W2 secondo disponibilità provider), con Web Search esplicitamente disabilitato se nessun provider autorizzato; verificare report finale, Writer/apply atomico una sola volta, cache validata, cleanup sicuro dei transienti, nessun errore form/WebSocket, artifact preservati.

Budget indicativo minimo con provider assente: **W0=1, F1=2, E1=1** (4 top-level) più eventuale W3 interattivo; con provider già autorizzato aggiungere **W1=1** e **W2=1 opzionale**. Nessuna invocazione LLM sarà eseguita prima di approvazione esplicita del piano.

## 6. Vincoli e igiene

- Nessun nuovo agente/architettura; Triage invariato; funzionalità legacy non rimosse (solo cleanup manuale Updater sostituito dal tool software-managed); report M9 precedenti preservati; `docs/ROADMAP.md` aggiornato.
- Nessuna modifica alla cache operativa (`55455c41…`, validatore `OK`), nessun cutover, nessuna installazione globale, nessun commit/push/merge, nessun Browse; nessuna credenziale/provider attivato o modificato.
- Modifiche non committate in attesa di review.
