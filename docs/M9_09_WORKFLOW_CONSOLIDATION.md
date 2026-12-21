# M9.09 — Consolidamento deterministico del workflow (R1–R7)

**Data:** 19 dicembre 2026  
**Stato:** implementazione deterministica R1–R7 completata e verificata con test automatici su Linux; **0 nuove invocazioni LLM/benchmark**, nessun nuovo agente, nessun commit/push/merge/cutover, nessuna installazione globale, nessun Browse; modifiche non committate in attesa di review Product Owner/revisore esterno. **M9.08 resta NO-GO** finché un re-test agentico autorizzato (E1, poi eventuale D7) non dimostra il workflow reale; Windows/TUI/Desktop, verifica agentica reale e prestazioni restano **UNVERIFIED**. Report M9 precedenti preservati.

## 1. Base e obiettivo

La review architetturale successiva a M9.08 ha approvato R1–R7 per togliere agli agenti le responsabilità deterministiche ancora delegate al LLM e consolidarle nei servizi Python esistenti. Il collaudo M9.08 aveva fallito E1 per **timeout a 300,11 s** senza `cache_apply_ordinary`: Research m2 aveva eseguito 17 `validate_payload` con payload di prova e Writer era rimasto in loop di lookup/validazione per 90,6 s; W0 e F1 erano passati. M9.09 non modifica timeout, non forza sequenzialità, non riduce qualità/completezza, non allega nuovi agenti/tool e non tocca semantica dei contratti approvati, formato cache, status o provenienza evidenze.

## 2. R1 — Contratti tipizzati e rimozione dei tool di validazione agentici

- `msfs_engine/schema.py` proietta ora schemi JSON tipizzati derivati dalla guida e dalle regole contrattuali authoritative già esistenti: `result_submit` (`research-result`/`scout-result`, findings/evidence/flags, `cacheObservations` con `entryId` UUID e soli `title`/`match`/`relation`/`notes`, enum di statusValues/confidence/outcome, metadata envelope ammessi), `cache_apply_ordinary` (`change-set` completo, enum `sourceContracts`, `editionTrail`, `decisions`, `approvalRef` vuoto e tutte le operazioni ordinarie tipizzate con campi obbligatori/proprietà chiuse), `cache_apply_structural` (operative strutturali tipizzate), `update-request` e `source-evidence`. Le proprietà delle entry derivano dai campi/required/kinds/status/confidence della guida; `openQuestion.resolve.owningEntryUpdate.changes` non richiede `updated`, mentre `entry.update` sì.
- `msfs_engine/tooling.py` usa queste proiezioni come unica fonte per il manifest/plugin; il plugin continua a caricare gli schemi da `schema tools` e non duplica regole. I tool agentici `validate_payload`/`validate_preconditions` sono rimossi da catalogo, policy, profili permessi, frontmatter e prompt normali (18 → **16 tool**, nessun nuovo tool). Restano disponibili i comandi CLI amministrativi `validate payload`/`validate preconditions` e la validazione interna di submit/apply; gli errori diretti sono strutturati e indicano path/codice correggibile (`E_TOOL_ARGUMENT` con `details.errors`, `E_CONTRACT_INVALID`/`E_PAYLOAD_INVALID` con report indicizzato).
- I prompt Research/Scout/Updater/Writer richiamano il contratto tipizzato esposto dal tool e l’assenza di loop di pre-validazione; non duplicano più elenchi completi di campi dove il tool schema è la fonte (es. `scout-result`).

## 3. R2 + R5 — Servizio di ingestione engine-managed, inventario atomico e cleanup

- `msfs_engine/ingest.py` estende il servizio esistente senza nuova persistenza: l’inventario JSON in staging resta l’unico stato persistente. Sono aggiunte le operazioni deterministiche:
  - `prepare`: risolve il path del dump (sola lettura), esegue le utility canoniche `declog_chat.py` e `split_extracts.py` dal runtime/checkout, crea digest/extract e scrive l’inventario atomicamente; riusa lo stesso dump (stesso hash) e rifiuta una sorgente diversa sullo stesso stem; recupera eventuali extract orfani di una preparazione interrotta prima dell’inventario.
  - `consolidate`: accetta solo metadati semantici (rifiuta campi engine-managed), genera ID stabili (`m1`, `m2`, …) e `requestRef` (`<stem>-mN`), calcola e salva snapshot candidati con `viewRef` dal servizio `views`, scrive l’inventario atomicamente e non sovrascrive item già consolidati.
  - `sync`: riconcilia stato inventario con artifact registry/journal/ricevute, aggiorna atomicamente gli stati, restituisce status, `readyItems`, `flushReady`, `batch` deterministico (`batchId`, `itemIds`, `resultRefs`, `cacheViewRef`, `currentViewRef`, `viewStale`, candidati) e dati di recovery; non ricostruisce risultati né auto-classifica DROP.
  - `resolve`: registra una disposizione terminale esplicita `dropped`/`no-mutation` con `itemId`, `reason` semantico non vuoto e `resultRefs` tracciati (finali/parziali derivati dall’inventario); disposizioni/ragioni mancanti o non valide falliscono senza modificare l’inventario.
  - `record_receipt`: collega una ricevuta completata verificata nel journal al batch e agli item applicati (`itemIds` espliciti o batch intero), impedisce collegamenti a item già dropped/no-mutation o a ricevute incoerenti, è idempotente e non duplica applicazioni.
  - `recover` (preesistente): resta read-only di default e con `cleanup=true` rimuove solo transienti dichiarati dell’inventario quando lo stato calcolato prova sicurezza (terminale, nessuna pendenza/transazione, cache valida); preserva artifact, dump grezzo e ingestion parallele.
- CLI: aggiunti `ingest prepare|consolidate|sync|resolve|record-receipt` accanto a `ingest recover`; il tool Updater `ingest_recover` (azione `msfs_ingest_recover`, sola catena Updater/Updater←Orchestrator) espone le stesse operazioni tipizzate, evitando proliferazione di tool.
- L’Updater non ha più né l’allow di modifica dell’inventario né l’allowlist shell per le utility di shaping: non può editare l’inventario JSON, eseguire utility/cleanup via shell o leggere config/profili permessi per scopi operativi. Prompt e test richiedono path/ID esclusivamente restituiti dal servizio. Restano invariati i doveri semantici dell’Updater, CP1–CP3, Contract-A, consenso strutturale, registrazione authority e delega ai subagenti esistenti; nessun dispatch Python di subagenti.

## 4. R3 + R4 — Un Writer per batch compatibile, riuso osservazioni, stale view e DROP esplicito

- Un solo `MSFS-Cache-Writer-Subagent` per batch compatibile: `sync` restituisce un `batch` unico con tutti gli item pronti, `batchId` deterministico e criteri stabili; il prompt Updater vieta un Writer per entry o Writer concorrenti e vieta Writer per decisioni terminali già risolte. Writer gestisce l’intero batch in una sola integrazione semantica e un solo `change-set`; piano/ricevuta riportano gli `itemIds` applicati. I test coprono batch multi-item con due entry e due righe `editionTrail` inserite atomicamente (granularità una riga per entry logica, storico preservato).
- Riuso osservazioni: `consolidate` produce candidati con `viewRef`; Updater li passa a Research e Writer; Research riusa `cacheViewRef`/osservazioni con lookup mirati solo se necessari; Writer riusa il pacchetto del batch con lookup mirato solo su necessità semantica. I risultati completati sono riusati per `requestRef`/`resultRef` senza duplicati; i parziali restano esplicitamente parziali.
- Stale view: `sync` confronta la view dei candidati con la view corrente e segnala `viewStale: true` con `currentViewRef`, senza aggiornare silenziosamente candidati né fare rebase automatico. Il test verifica che un apply con `viewRef` stale fallisce `E_BASE_CONFLICT`, i candidati restano invariati, e solo dopo ri-verifica semantica esplicita sul `currentViewRef`/lookup fresco Writer applica un nuovo change-set. Writer e Updater hanno istruzioni esplicite di onorare `viewStale` e di non fare rebase automatico.
- DROP/nessuna mutazione: il motore **non** deduce più DROP da finding `unknown`/`silent`/`incomplete`/esperimento; in particolare è rimossa l’inferenza M9.07 che trattava automaticamente un `scout-result` `silent`/`source-unavailable` come prova di nessuna mutazione (il report M9.07 resta preservato come storico; il comportamento M9.09 è più restrittivo). Tali item restano pronti/parziali finché l’Updater non registra esplicitamente `resolve` con disposizione e motivo tracciabile; i test coprono hypothesis/unknown, scout silent e scout incomplete. Writer conserva dedupe semantico e costruzione finale del change-set; il motore non interpreta finding né produce DROP autonomi.

## 5. R6 + R7 — Misurazioni e rimozione di ridondanze

Misure deterministiche prima/dopo (file `/tmp/opencode/m9_09_measure_before.json` e `/tmp/opencode/m9_09_measure_after.json`):

| Metrica | Prima | Dopo | Delta |
|---|---:|---:|---:|
| Tool nel manifest | 18 | 16 | −2 (`validate_payload`, `validate_preconditions`) |
| Caratteri totali schemi tool (JSON compatto) | 9.655 | 23.597 | +13.942 (contratti completi, fonte unica) |
| `result_submit` | 275 | 6.007 | schema completo |
| `cache_apply_ordinary` | 936 | 11.335 | schema completo con operazioni tipizzate |
| `cache_apply_structural` | 560 | 1.999 | schema completo |
| `ingest_recover` | 152 | 808 | operazioni tipizzate |
| `authority_register` / `evidence_register` | 678 / 533 | 678 / 533 | derivati da `schema.py` |

| Prompt (caratteri file) | Prima | Dopo | Delta |
|---|---:|---:|---:|
| `OpenCode MSFS.md` | 14.878 | 14.753 | −125 |
| `msfs-cache-updater.md` | 18.539 | 18.730 | +191 |
| `MSFS-Cache-Writer-Subagent.md` | 8.510 | 9.102 | +592 |
| `MSFS-Research-SubAgent.md` | 8.041 | 8.184 | +143 |
| `MSFS-Source-Scout.md` | 7.861 | 7.643 | −218 |
| `plan-msfs.md` | 10.237 | 10.091 | −146 |
| **Totale** | **68.066** | **68.503** | **+437 (+0,64%)** |

Rimozioni R6/R7: regole permessi/metadati `validate_payload`/`validate_preconditions` da tutti i frontmatter e profili; allowlist shell utility e permesso edit inventario dall’Updater; duplicazioni di campi contratto nei prompt Research/Scout/Writer coperte dallo schema tool; riferimenti testuali obsoleti. Gli aumenti riflettono solo le nuove istruzioni necessarie R2–R4 (workflow engine-managed, batch unico, stale view, disposizione esplicita). L’overhead di catalogo netto è limitato alla rimozione di 2 tool e a schemi completi in un’unica fonte (nessuna duplicazione Python/plugin/prompt, nessun nuovo layer/tool). Non sono cambiati semantica dei contratti, formato cache, status, provenienza o permessi di scrittura del cache.

## 6. Test deterministici e verifiche

Nuovo `tests/test_m9_09_workflow_consolidation.py` (7 test) copre tutti i punti richiesti:

1. `test_typed_contracts_remove_agent_validation_tools_and_accept_direct_calls`: coerenza schemi plugin/Python su draft validi/invalidi, assenza tool/profili/policy di validazione, enum status/operazioni/`cacheObservations`, CLI admin conservata, submit/apply diretti senza pre-validazione con errori indicizzati e correzione immediata.
2. `test_software_managed_dump_preparation_and_atomic_inventory_lifecycle`: preparazione software-managed, recupero orfano da preparazione interrotta, path/staging/hash dump, riuso stesso dump, rifiuto sorgente diversa, consolidamento ID/`requestRef`/candidati, rifiuto campi engine-managed, atomicità su scrittura fallita e non-sovrascrittura.
3. `test_single_writer_batch_candidate_reuse_and_multi_entry_trail`: batch unico deterministico, riuso `resultRef`/candidati/viewRef, idempotenza sync, un solo change-set Writer per due entry, granularità trail/storico, `record_receipt` multi-item/idempotente, cleanup bloccato finché non terminale.
4. `test_stale_view_signal_without_automatic_semantic_rebase`: segnalazione `viewStale`/`currentViewRef`, candidati non aggiornati automaticamente, `E_BASE_CONFLICT` su view stale, ri-verifica semantica esplicita e apply corretto.
5. `test_engine_never_infers_drop_and_records_explicit_traceable_disposition`: unknown/hypothesis, scout silent e incomplete non diventano DROP; validazione disposizione/ragione; `resolve` esplicito con motivo/`resultRef`, nessun batch Writer per terminali, cleanup ancora bloccato dal parziale/incomplete.
6. `test_interrupted_apply_recovery_no_double_apply_and_cleanup_preserves_other_ingestions`: Writer applica e interrompe prima di `record_receipt`; recovery mostra receipt applicato/pending; ripresa collega la ricevuta senza doppia applicazione; cleanup solo dopo completamento verificato, preservando ingestion parallela (inventario/extract/digest decoy), dump grezzi e artifact.
7. `test_agent_prompts_reflect_engine_workflow_without_validation_tools`: assenza riferimenti tool validazione, istruzioni engine-owned/workflow/batch/stale/DROP, assenza shell utility/edit inventario Updater, Triage byte-identico e CLI admin funzionante.

Aggiornati anche `tests/test_m5_plugin.py`, `test_m6_agents.py`, `test_m7_orchestrator.py`, `test_m9_01_corrections.py`, `test_m9_03_corrections.py` (preparazione dump engine-managed in installazione standard senza checkout sorgente) e `plugin/msfs-cache/tests/runtime.test.mjs` (16 tool, schemi tipizzati esposti, validatori assenti). `permission-profiles.json` rigenerato dalla fonte unica.

**Verifiche eseguite:** `python3 -B -m unittest discover -s tests -p 'test_*.py'` → **167 test OK**; `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **11 test OK**; validatore cache operativa `OK`; cache operativa invariata (git blob `55455c412cfa002043d90a4f2066cb74325402df`, file SHA-256 `9e86abc1…`); fixture baseline invariata; Triage invariato `eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5`; nessuna modifica a cache operativa, config globale, commit/push/cutover, credenziali/provider. Nessuna nuova invocazione LLM o benchmark è stata eseguita; la readiness Web Search operativa resta `absent` e invariata.

## 7. Rischi residui e UNVERIFIED

- Il miglioramento di latenza/affidabilità del workflow agentico non è ancora misurato: la rimozione dei tool di validazione e il consolidamento engine-owned sono verificati deterministicamente, ma E1 reale non è stato rieseguito (nessuna autorizzazione a nuove invocazioni LLM). **M9.08 NO-GO resta valido** fino a E1 positivo.
- Gli schemi tool completi aumentano il manifest di ~14 k caratteri (una sola fonte, nessuna duplicazione); i prompt sono sostanzialmente stabili (+0,64% totale) con riduzioni su orchestratore/Scout/Planner e aumenti mirati su Updater/Writer/Research per il nuovo workflow. Monitorare l’impatto reale nel prossimo run autorizzato.
- L’aderenza degli agenti reali a un solo Writer per batch, riuso candidati, `viewStale` e `resolve` esplicito resta da dimostrare in E1/D7; i test deterministici coprono l’engine, i permessi, gli schemi e il contenuto dei prompt.
- Windows reale, TUI/Desktop e canale consenso interattivo restano UNVERIFIED; il cleanup è software-managed e conserva dump/artifact/altre ingestion, ma non è stato provato in un run agentico post-M9.09.
- Non sono emersi problemi transazionali/integrità/state-persistence tali da richiedere una review Auditor separata in questa fase; nessuna modifica a journal/backup/apply atomico o al consenso strutturale.

## 8. Piano minimo di re-test (solo dopo autorizzazione esplicita)

Nessuna invocazione LLM sarà eseguita senza autorizzazione del Product Owner; budget/tempi non sono promessi prima della misura.

1. **E1 — dump end-to-end (1 invocazione top-level, prioritaria):** installazione V2 standard isolata, `websearch:false` (provider resta assente), `cache_apply_ordinary=true`, dump sintetico con checkpoint CP1–CP3 gestiti dall’harness; verificare assenza di chiamate `validate_payload`/`validate_preconditions` (tool non esistono più), preparazione/consolidamento/sync via `ingest_recover`, un solo Writer per batch compatibile con apply diretto senza loop di validazione, eventuale DROP registrato via `resolve` esplicito motivato, `record_receipt`, cleanup sicuro finale, report completo, cache validata e staging/artifact/dump preservati come previsto. Se E1 fallisce, fermarsi e riportare senza retry automatici.
2. **D7 — solo condizionale e solo se E1 è positivo e il Product Owner lo autorizza:** verifica interattiva/TUI-Desktop o scenario aggiuntivo concordato; Windows reale resta una verifica separata da pianificare.

## 9. File principali modificati

`msfs_engine/schema.py`, `msfs_engine/tooling.py`, `msfs_engine/ingest.py`, `msfs_engine/cli.py`, `msfs_engine/installer.py`/`config.py`/`registry.py` (integrazioni M9.07/M8 già in working tree più adeguamenti M9.09), `custom agent/msfs-cache-updater.md`, `custom agent/MSFS-Cache-Writer-Subagent.md`, `custom agent/MSFS-Research-SubAgent.md`, `custom agent/MSFS-Source-Scout.md`, `custom agent/OpenCode MSFS.md`, `custom agent/plan-msfs.md`, `plugin/msfs-cache/permission-profiles.json`, `plugin/msfs-cache/tests/runtime.test.mjs`, `plugin/msfs-cache/README.md`, `README.md`, `INSTALL.md`, test M5/M6/M7/M9.01/M9.03 e nuovo `tests/test_m9_09_workflow_consolidation.py`, `docs/ROADMAP.md`. Nessun report M9 precedente modificato; `custom agent/triage-dump.md` byte-identico.
