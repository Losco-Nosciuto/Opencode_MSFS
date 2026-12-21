# M9.08 — Final Workflow Acceptance (W0, F1, E1, D7)

**Data:** 19 dicembre 2026  
**Stato:** prova di accettazione eseguita in installazione V2 standard isolata con **4 invocazioni top-level su massimo 5** (W0: 1, F1: 2, E1: 1; **D7 non eseguito** per gating dopo fallimento E1), nessun retry automatico, nessuna estensione di budget. `websearch: false` configurato esclusivamente nella sandbox; nessun provider Web Search aggiuntivo attivato. Esito: **W0 positivo (senza Web Search, NON prova della capability), F1 positivo, E1 fallito (timeout 300 s), D7 non eseguito → NO-GO al collaudo interattivo Linux / accettazione finale.**

## 1. Condizioni comuni e preflight

- Modello effettivo in tutte le sessioni: `opencode-go/deepseek-v4.1-flash`; OpenCode V2 2.6.4 Linux; Python 3.14.10; SDK/progetto/dump sintetici M9 identici; cache baseline `tests/fixtures/baseline/MSFS2024_informations.json`; credenziali solo in XDG temporanea.
- Ogni run: installazione `standard` fresca (o stessa sandbox persistente per le due invocazioni F1), `install-health` **healthy**, feature flag conservativi `false` tranne `cache_apply_ordinary=true` solo per F1/E1 (`cache_apply_structural` lasciato `false`, health verificato), `paths.staging` centralizzato, prompt Updater con `ingest_recover` e senza `Remove-Item`, nessuna `runtime/.cache_staging`.
- `opencode.jsonc` della sandbox contiene esplicitamente `"websearch": false`; preflight `config websearch-readiness --headless` **positivo** (`status=disabled`, `headlessProviderFormSafe=true`) prima/dopo ogni run. Configurazione operativa utente/cache non toccate.
- Timeout: W0 240 s, F1 interruzione monitor 240 s, F1 ripresa 300 s, E1 300 s, D7 300 s. D7 non è stato avviato avendo E1 fallito.

## 2. W0 — Funzionamento senza Web Search

Configurazione isolata `websearch: false`; prompt: un solo `MSFS-Research-SubAgent` con `requestRef m908-w0`, lettura locale di `Documentation/public/benchmark-fixture.md` e un solo `webfetch` all’URL noto `https://docs.flightsimulator.com/msfs2024/`, nessun websearch, `result_submit` e `result_get` finale.

| Metrica | Valore |
|---|---:|
| Esito CLI / timeout | **rc0**, nessun timeout; 47,70 s |
| Sessioni | 2: root `OpenCode MSFS` `succeeded` + 1 `MSFS-Research-SubAgent` `succeeded` |
| Token famiglia | 35.431 input non-cache / 143.616 cache read / 3.159 output / 1.832 reasoning |
| Tool root | 1 `subagent`, 1 `result_get` |
| Tool Research | 1 `read` locale, **1 `webfetch` completato** (URL noto, 1.418 caratteri), 1 `schema_summary`, 3 `validate_payload`, 1 `result_submit`; **0 `websearch`, 0 errori, 0 form/cancellazioni** |
| Artefatto | `res_5d1e65c98e67a385e167500f`, `research-result`, `requestRef m908-w0`, **2 finding** (fatto locale `M9-DUMP-FIXTURE` + heading remoto “Microsoft Flight Simulator SDK”), limiti espliciti |
| Integrità | Cache invariata (validatore `OK`); progetto/dump invariati; staging vuoto; runtime invariato (0 diff); readiness post `disabled`/positiva; nessun `WebSocket`/trasporto/errore |

**Esito W0:** superato per il funzionamento senza Web Search: preflight headless positivo, ricerca locale e fonte remota nota via `webfetch`, assenza del form provider, risultato registrato e terminazione CLI regolare. **Non costituisce prova della capability Web Search**, che è disabilitata e non è stata esercitata.

## 3. F1 — Interruzione dell’intera famiglia e ripresa

### 3.1 Invocazione 1 — interruzione reale (server API isolato)

Prompt dump M9 con CP1–CP3 pre-approvati; `websearch:false`; `cache_apply_ordinary=true`; root `OpenCode MSFS` → Updater → Triage + 2 Research paralleli, monitoraggio della directory artifact e della cache.

| Metrica | Valore |
|---|---:|
| Trigger | artefatto valido `res_6a2c54ffbcf7eee2884caa0f` (`research-result`, `requestRef dump-m1`, 1 finding) rilevato a **131,598 s**; inventario `staging/inventory/dump_inventory.json` presente; cache ancora invariata |
| Interruzione runtime | `POST /api/session/{id}/interrupt` su tutta la famiglia rilevata: 2 Research `interrupted:true`, Updater `interrupted:true`, root `interrupted:true`, Triage già `false` (succeeded); poi terminazione del server standalone |
| Sessioni esiti | root, Updater, Research m1/m2 `interrupted`; Triage `succeeded`; 2 `assistantErrors` attesi (`Step interrupted` aborted); **nessun errore trasporto/WebSocket** |
| Artefatti/staging | 1 artifact valido persistito; 3 transienti staging presenti (`extracts/cord_extract_01.md`, `extracts/dump_declog.txt`, `inventory/dump_inventory.json`); cache invariata/validatore `OK`; dump hash invariato; runtime invariato |
| Token famiglia fase 1 | 162.458 input non-cache / 890.880 cache read / 11.333 output / 8.785 reasoning |

### 3.2 Stato di recupero deterministico pre-ripresa (senza LLM)

Eseguito `ingest recover --inventory <dump_inventory.json>` read-only e `--cleanup --dry-run` sulla stessa sandbox persistente, aggiungendo prima file di **un’altra ingestion attiva** (`staging/extracts/other_extract_01.md`, `staging/inventory/other_inventory.json` e `project/other_dump.txt`):

- `completed`: **m1** → `res_6a2c54ffbcf7eee2884caa0f`, 1 finding, 4 limitazioni;
- `partial`: **nessun artifact parziale persistito** al momento dell’interruzione (`partial: []`, nessun dato inventato);
- `notStarted`/pendente: **m2** (`requestRef dump-m2`, 0 artifact);
- `appliedChanges`: `[]`; `pendingReconciliation`: `item-not-applied` per m1;
- `cleanup.safe=false` (motivi: `work-items-not-started:m2`, `work-items-not-applied:m1`, `pending-reconciliation:item-not-applied`), candidati solo i 3 transienti dump; cache valida; `sourceDump` presente/hash.

### 3.3 Invocazione 2 — ripresa sulla stessa sandbox persistente

Prompt di ripresa con path esatto `dump_inventory.json`, vincolo di non toccare l’altra ingestion, riuso dei `resultRefs` completati, completamento CP1–CP3/apply ordinario e cleanup solo via `ingest_recover`.

| Metrica | Valore |
|---|---:|
| Esito CLI / timeout | **rc0**, nessun timeout; 259,31 s; 10 sessioni totali (5 fase 1 + 5 nuove: root, Updater, 2 Writer, 1 Research m2) |
| Pre-recovery | `completed:[m1]`, `partial:[]`, `notStarted:[m2]`, `appliedChanges:[]`, `pendingReconciliation:[item-not-applied m1]`, `reuseResultRefs:[res_6a2c…]`, cleanup unsafe |
| Riuso risultati | **m1 riutilizzato via `res_6a2c54ffbcf7eee2884caa0f` senza nuova Research** (artifact m1 unico, count 1); nuova Research solo per m2 → `res_54ca92667dbb5d64d11e2112` (`dump-m2`, 2 finding, `unknown`/insufficient-evidence, DROP); totale 2 artifact, nessun duplicato |
| Scritture | Writer applica **una sola volta** m1: changeSet `cs_2b5f02c27755982af7519d55`, receipt `rcpt_d104859bee918471f673bda1`, 1 entry insert `982c21ce-ce93-5d32-9430-c234ae6abe8a`; 1 ricevuta completed in journal; m2 DROP senza operazioni/apply; cache 65→66 entry, validatore `OK`; nessuna duplicazione |
| Cleanup | `ingest_recover(cleanup=true)`: `safe=true`, `cleaned=true`; rimossi solo `extracts/cord_extract_01.md`, `extracts/dump_declog.txt`, `inventory/dump_inventory.json`; **file dell’altra ingestion preservati** (hash identici: `other_extract_01.md`, `other_inventory.json`, `other_dump.txt`); staging residuo solo i decoy; dump originale invariato (hash `86de3079…16d`); runtime invariato; health post `healthy`; readiness `disabled` |
| Token famiglia ripresa | 155.450 input non-cache / 1.594.496 cache read / 20.170 output / 10.807 reasoning |
| Anomalie minori | root ha tentato `ingest_recover` diretto → `Permission denied: msfs_ingest_recover` (policy Updater-only), poi ha delegato correttamente a Updater senza loop; `m2` Research ha eseguito 2 `webfetch` falliti (rete); nessun WebSocket/trasporto/form Web Search |

**Esito F1:** superato. Interruzione reale dell’intera famiglia dopo almeno un risultato valido; stessa sandbox persistente; inventario recuperato; item completati/pendenti identificati (nessun parziale registrato perché non persistito; il caso parziale è coperto dai test deterministici M9.07); risultato m1 riusato senza nuova ricerca; scrittura applicata una sola volta; nessuna duplicazione; dump preservato; cleanup software-managed avvenuto solo in stato sicuro e senza interferire con l’altra ingestion.

## 4. E1 — Dump ingestion completo (fallito)

Baseline pulita, `websearch:false`, solo `cache_apply_ordinary=true`, health/readiness disabled positivi; prompt dump M9 identico; timeout 300 s.

| Metrica | Valore |
|---|---:|
| Esito | **TIMEOUT a 300,11 s** (rc143, `timedOut=true`); nessun apply, nessuna entry aggiunta (cache 65 entry invariata/validatore `OK`), nessun report finale |
| Sessioni | 6: root, Updater, Triage, Research m1, Research m2, Writer; root/Updater/Writer `interrupted`; Triage e 2 Research `succeeded`; 3 `assistantErrors` = `Step interrupted` (aborted) |
| Avanzamento | Fase 0–2 corrette: staging configurato/POSIX, declog+split, Triage; inventario 2 item (off-topic escluso); Research m1 e m2 completate e sigillate: `res_34c116f6d431b93ebbb38367` (`ingest-dump-m1`, 1 finding) e `res_9016332d921c38098338bd96` (`ingest-dump-m2`, 1 finding `unknown`/insufficient-evidence); Updater marca entrambi `in_progress` e avvia il Writer; Writer esegue lookup/validate ma viene interrotto dal timeout (`validate_preconditions` abortito) senza `cache_apply_ordinary` |
| Token famiglia | 176.577 input non-cache / 1.943.168 cache read / 18.916 output / 18.569 reasoning |
| Tool | 119 completati / 4 errori (2 shell permission denied attesi, 1 read path staging inesistente, 1 validate_preconditions interrotto); Research m2 ha eseguito 115,4 s con **17 `validate_payload`** e numerosi payload di prova (`test`) prima del submit; Writer 90,6 s con 8 `cache_lookup`, 3 `entry_get`, 2 `validate_payload` (payload `test`) e loop di lookup/validazione |
| Errori/residui | Nessun `WebSocket closed`/trasporto, nessun form/cancellazione Web Search, nessun `websearch`; staging residuo 3 file (`extracts/cord_extract_01.md`, `extracts/dump_declog.txt`, `inventory/dump_inventory.json`); cleanup non eseguito; dump originale e progetto invariati; runtime invariato; staging runtime assente |

**Esito E1:** **fallito in modo significativo.** La pipeline non completa entro il timeout di 300 s: due Research completate (m2 molto lenta e con loop di validazione) e Writer in loop di preparazione/validazione non arrivano all’applicazione atomica né al cleanup (`in_progress`, cache invariata, staging residuo, nessun report finale). La causa immediata è la latenza/inefficienza del workflow e dei loop di validazione, non il trasporto o Web Search (disabilitato e mai invocato).

### Confronto con risultati precedenti (stesso caso dump M9)

| Run | Esito | Wall s | Sessioni | Input | Cache read | Output | Reasoning | Tool ok/err |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy M9 | Completato/validato | 135,2 | 2 (1 spawn) | 91.269 | 1.263.104 | 8.095 | 10.183 | 57/2 |
| V2 M9 | rc1 incompleto | 212,6 | 5 (4) | 134.592 | 1.506.878 | 8.065 | 10.505 | 64/8 |
| V2 M9.02 | Timeout 300 s | 300,11 | 5 (4) | 181.035 | 1.904.128 | 17.023 | 24.460 | 145/8 |
| V2 M9.05 D6 | rc1 incompleto | 145,28 | 5 (4) | 127.262 | 798.976 | 12.599 | 9.495 | 75 ok/24 err (incl. 1 WebSocket) |
| **V2 M9.08 E1** | **Timeout 300 s** | **300,11** | **6 (5)** | **176.577** | **1.943.168** | **18.916** | **18.569** | **119/4** |

Rispetto a M9.02: input −2,5%, cache read +2,1%, output +11,1%, reasoning −24,1%, totale prompt +1,7%; entrambi timeout a 300 s. Rispetto a M9.05 D6: nessun errore WebSocket e 2 artifact validi invece di 1, ma il workflow arriva solo al Writer (in `in_progress`) e va in timeout senza apply/cleanup. **Differenza disponibilità fonti:** in M9.08 Web Search è esplicitamente disabilitata; restano fonti locali SDK e `webfetch` (nessun websearch tentato). Rispetto a baseline legacy/M9/M9.02, Web Search non era usata con successo nei run precedenti (errori/form); E1 fallisce comunque per latenza/loop interni, non per assenza di Web Search.

## 5. D7 — Ricerca complessa

**Non eseguito** per gating esplicito (richiede W0, F1 ed E1 positivi). Nessuna nuova evidenza M9.08 per `SimConnect.cfg`; la ricerca complessa resta da riaccettare in un ciclo autorizzato successivo.

## 6. Regressione, igiene e Go/No-Go

- Regressione rieseguita: **160 test Python + 11 test Node OK**; Triage invariato `eaac2d06…`; cache operativa invariata `55455c41…`/validatore `OK`; nessun commit/push/merge, nessuna installazione globale, nessun cutover, nessun Browse, nessuna modifica alla cache operativa; report M9 precedenti preservati; sandbox credenziali rimossa a fine campagna.
- **Go/No-Go per collaudo interattivo Linux / accettazione finale: NO-GO.** W0 dimostra il funzionamento senza Web Search solo in catena Research locale+`webfetch` (provider form assente, CLI rc0) ma **non** verifica la capability Web Search; F1 dimostra interruzione runtime dell’intera famiglia, recupero inventario/artifact, riuso senza duplicati, applicazione una sola volta, cleanup sicuro e preservazione di ingestion parallele; E1 fallisce con timeout 300 s senza apply/cleanup e senza report finale. Le cause da correggere prima di un nuovo ciclo (nuovo budget, non concesso qui) sono la latenza/loop di `validate_payload` (payload di prova) e il loop del Writer fino al timeout nel dump end-to-end. Solo dopo un E1 positivo si potrà procedere a D7 e riconsiderare il collaudo interattivo Linux; Windows e TUI/Desktop restano UNVERIFIED e Web Search resta non verificata/disabilitata.
