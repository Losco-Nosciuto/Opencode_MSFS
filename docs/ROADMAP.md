# CP04.00 — Scope Consolidation & Implementation Roadmap

**Stato: DRAFT in attesa di approvazione del Product Owner e del revisore esterno.**
**Data: 19 dicembre 2026 · Worktree esclusivo: `architecture-v2` · Baseline `3a3df44` (cache blob `55455c412cfa002043d90a4f2066cb74325402df`).**
**Riferimenti:** [`AUDIT.md`](AUDIT.md), [`BEHAVIORAL_AUDIT.md`](BEHAVIORAL_AUDIT.md), [`CACHE_UPDATE_DESIGN.md`](CACHE_UPDATE_DESIGN.md), [`RESEARCH_DESIGN.md`](RESEARCH_DESIGN.md), [`ORCHESTRATION_DESIGN.md`](ORCHESTRATION_DESIGN.md), [`RUNTIME_VALIDATION.md`](RUNTIME_VALIDATION.md), [`PERMISSION_DESIGN.md`](PERMISSION_DESIGN.md).

Nessuna implementazione è stata eseguita. Questa roadmap non duplica i contratti e i test già definiti nei documenti di design: li assume come specifica e definisce solo l'ordine incrementale, i deliverable, i gate di accettazione e il rollback. Le decisioni CP04.00 sono consolidate in `PERMISSION_DESIGN.md` (§0, §4, §5, §7, §8), `CACHE_UPDATE_DESIGN.md` (consenso strutturale), `ORCHESTRATION_DESIGN.md` (capacità implementativa/route) e `RESEARCH_DESIGN.md` (outcome/ipotesi).

## 1. Perimetro, decisioni e invarianti

- **Threat model (CP04.00)**: strumento locale single-user, non servizio enterprise/multi-tenant/pubblico. Protezioni proporzionate a errori operativi e inesattezze degli agenti. Preservati: permessi OpenCode V2 per ruolo, controllo runtime delle catene di delega, validazione rigorosa di cache/payload, backup automatici, applicazione atomica, journal/recovery, consenso umano esplicito per lo strutturale, autonomia per l'ordinario autorizzato. Esclusi dalla v1: utenze di servizio, container obbligatori, isolamento OS aggiuntivo, infrastruttura crittografica di autenticazione/autorizzazione, protezione contro il proprietario o utenti deliberatamente malevoli.
- **Approvazione strutturale**: semplificata in record locale legato all'operazione esatta, esplicito, monouso e fail-closed; `--auto` non è mai conferma umana; nessuna firma/chiave/keyring. Dettagli in `PERMISSION_DESIGN.md` §4.
- **Capacità implementativa**: built-in `general` adottato preliminarmente per delega di implementazione circoscritta, senza modificare la configurazione globale dei built-in; eventuale MSFS-Developer solo su problemi concreti di qualità/scope/permessi/efficienza emersi da test o benchmark. Build resta fallback/handoff esplicito. Dettagli in `PERMISSION_DESIGN.md` §5 e `ORCHESTRATION_DESIGN.md`.
- **Accuratezza e fattibilità**: recepite integralmente le raccomandazioni di `PERMISSION_DESIGN.md` §8; assenza di evidenza non è prova di impossibilità; ipotesi/workaround/PoC sono ammessi se esplicitamente etichettati; formato cache e definizioni status invariati.
- **Invarianti da preservare in ogni milestone**: `formatVersion` 2; 65 record; 18 categorie; 47 righe di Edition Trail; 24 cross-reference; 77 related; 10 UUID storici non rigenerabili; eccezione legacy `confidence: "medium"`; formattazione e byte esterni preservati; repository originale intatto; nessun modello/provider hardcoded nei file di progetto; Triage invariato nelle responsabilità; funzionalità non toccate da modifiche autorizzate sempre operative.
- **Metodo di lavoro**: modifiche solo nel worktree `architecture-v2`; test su copie/fixture e sandbox temporanee, senza credenziali nel repository; rimozione delle sandbox a fine test; niente commit/push o modifiche globali in questa fase; ogni milestone è reversibile e rilasciabile dietro feature flag/configurazione disattivabile. La revisione esterna, quando prevista, resta un passaggio umano opzionale e non viene automatizzata.

## 2. Sequenza e dipendenze

L'ordine segue le dipendenze tecniche: prima la base congelata e il motore, poi contratti/validazione e servizi read-only, quindi mutazione atomica, adattatore plugin/permessi e solo dopo revisione prompt, orchestrazione, installer e cutover. Dove possibile le attività sono parallele e non vengono create fasi teoriche separate.

| Milestone | Dipende da | Può avanzare in parallelo con | Gate sintetico di uscita |
|---|---|---|---|
| **M1** Fondamenta: baseline, motore Python, configurazione centralizzata | — | — | Baseline congelata, no-op byte-identico, config Linux/Windows |
| **M2** Contratti strutturati e validazione estesa | M1 | M3 (dopo schemi base) | Suite positiva/negativa, legacy registry, nessun campo nuovo in cache |
| **M3** Servizi deterministici read-only, evidenze e artifact | M1, M2 | M2 tardivo, preparazione plugin | Lookup/version gate/evidence registry testati, cache immutata |
| **M4** Apply atomico, recovery e consenso strutturale locale (CLI) | M1, M2, M3 (viste) | preparazione adapter M5 | Test bloccanti CP03.01 §7.2 + consenso fail-closed, Linux/Windows |
| **M5** Plugin V2, permessi/capability, catena, contabilità, runtime verification | M2, M4 | M3 read-only se non bloccante | Enforcement/consenso verificati su runtime reale e Windows; nessun blocco event loop |
| **M6** Revisione prompt agenti esistenti, contratti e accuratezza | M2, M3, M5 | preparazione M7 | Prompt allineati, Triage invariato, test §8 verdi, cache invariata |
| **M7** Orchestratore unico, routing adattivo e `general` | M5, M6, M3, M4 | M8 preparazione packaging | Scenari CP03.03 §9, UI TUI/Desktop verificata, `general` con guard |
| **M8** Installer multipiattaforma, configurazione utente, migrazione conservativa | M1, M5, M6, M7 | M9 preparazione benchmark | Install/upgrade/restore Linux+Windows, backup e feature flag |
| **M9** Benchmark, cutover progressivo e chiusura | M1–M8 | — | Criteri concordati, nessuna regressione, baseline 65/UUID/formato verificata |

```mermaid
flowchart LR
    M1[M1 Fondamenta] --> M2[M2 Contratti e validazione]
    M1 --> M3[M3 Servizi read-only e artifact]
    M2 --> M3
    M2 --> M4[M4 Apply atomico e recovery]
    M3 --> M4
    M4 --> M5[M5 Plugin, permessi e runtime]
    M2 --> M5
    M3 --> M6[M6 Prompt agenti esistenti]
    M5 --> M6
    M5 --> M7[M7 Orchestratore e general]
    M6 --> M7
    M7 --> M8[M8 Installer e migrazione]
    M1 --> M8
    M5 --> M8
    M6 --> M8
    M8 --> M9[M9 Benchmark e cutover]
    M1 --> M9
    M7 --> M9
```

## 3. Milestone

### M1 — Fondamenta: baseline congelata, motore Python e configurazione centralizzata

**Stato M1: implementato su Linux, in attesa di review — verifica Windows reale UNVERIFIED** (verifiche residue: esecuzione della suite su Windows reale per path nativi, SDK e Unicode/spazi; comando ripetibile `python3 -B -m unittest discover -s tests -v`). Baseline/manifest e fixture golden in `tests/fixtures/baseline/`; motore in `msfs_engine/`; test in `tests/`.

- **Obiettivo**: bloccare la baseline e costruire lo scheletro del motore Python unico e della configurazione centralizzata, senza alcuna scrittura sulla cache operativa.
- **Dipendenze**: nessuna (design approvati e fixture CP03.04/CP03.05).
- **Deliverable**:
  - manifest e fixture golden della baseline fuori dalla cache operativa: 65 record, 18 categorie, 47 trail, 24 cross-reference, 77 related, tutti gli UUID, 10 UUID legacy, eccezione `confidence: "medium"`, hash blob Git;
  - struttura modulare del motore secondo `CACHE_UPDATE_DESIGN.md` §6.1 e configurazione centralizzata (percorsi cache/staging/state/journal/log, SDK Linux/Windows e Wine/Proton, timeout lock, retention, feature flag), con risoluzione deterministica dei percorsi;
  - convenzioni CLI/JSON minime (errori strutturati, ricevute concise, exit code), dry-run/no-op validation e harness di test isolato Linux/Windows;
  - smoke di compatibilità per utility esistenti e validatore, senza cambiarne il comportamento.
- **Test di accettazione**:
  - manifest = baseline reale; `validate_cache.py` → `OK` (18 categorie, 65 entry, 0 unresolved); validazione no-op byte-identica;
  - caricamento moduli e risoluzione config su Linux e **Windows reale** (inclusi percorsi SDK/Wine/Proton); test in directory temporanee, nessun file operativo esistente toccato;
  - nessuna modifica a cache, agenti, guida o configurazioni operative esistenti; nessun `model`/provider nei file; suite baseline e utility legacy verdi.
- **Rollback**: rimuovere le fixture e non collegare il motore/CLI ai percorsi reali; non esiste stato da migrare né cache modificata.

### M2 — Contratti strutturati, validazione estesa e accuratezza dei payload

**Stato M2: implementato su Linux, in attesa di review — verifica Windows reale UNVERIFIED** (verifiche residue: riesecuzione della suite su Windows reale; comando `python3 -B -m unittest discover -s tests -v`). Contratti in `msfs_engine/schema.py`, validatore esteso/precondizioni in `msfs_engine/validation.py`, registro legacy in `msfs_engine/data/legacy_registry.json`; test in `tests/test_schema_contracts.py` e `tests/test_extended_validation.py`.

- **Obiettivo**: rendere espliciti e validabili i contratti di draft/envelope e payload di CP03.01/CP03.02, correggendo le lacune del validatore (D4) e recependo le regole di ipotesi/workaround senza cambiare il formato cache.
- **Dipendenze**: M1.
- **Deliverable**:
  - schemi e regole per `update-request`, `research-result`, `scout-result`, `change-set`, `semantic-exception`, `structural-request`, `operation-receipt`, `source-evidence`; separazione netta draft semantico / envelope e metadati generati dall'utility;
  - validatore esteso pre/post con invarianti `CACHE_UPDATE_DESIGN.md` §5.3, registro eccezioni legacy baseline e digest canonico delle operazioni per approvazione/versionamento;
  - schema/riassunto macchina della guida derivato dalla versione della guida stessa; catalogo errori stabile;
  - campi semantici per ipotesi/workaround/PoC e `experiment-failed` fuori dalla cache secondo `PERMISSION_DESIGN.md` §8, senza nuovi status/campi della cache.
- **Test di accettazione**:
  - suite positiva/negativa: JSON/schema, nullability e tipi, campi sconosciuti, riferimenti rotti, trail, `status`/`statusValues`, titolo cross-reference derivato, open question, operazioni concorrenti sullo stesso campo;
  - eccezione legacy: baseline valido e preservato; nuovi `medium` rifiutati; correzione autorizzata a `low`/`high`/`null` ritira l'eccezione; nessuna cancellazione di entry/UUID;
  - i draft rifiutano metadati tecnici compilati dall'agente; i flag di ipotesi non modificano schema/status cache; test su Linux e Windows; cache operativa invariata.
- **Rollback**: libreria di validazione e schemi restano offline/non collegati all'apply; revert dei file; nessun dato persistente da ripristinare.

### M3 — Servizi deterministici read-only: lookup, version gate, evidenze e artifact

**Stato M3: implementato su Linux, in attesa di review — verifica Windows reale UNVERIFIED** (verifiche residue: esecuzione della suite su Windows reale; comando `python3 -B -m unittest discover -s tests -v`; controllo live della pagina ufficiale eseguito una volta il 19/12/2026). Servizi in `msfs_engine/views.py`, `msfs_engine/version_gate.py`, `msfs_engine/registry.py`; test in `tests/test_views_lookup.py`, `tests/test_version_gate.py`, `tests/test_registry.py`.

- **Obiettivo**: offrire agli agenti/plugin servizi deterministici in lettura e un registro immutabile di evidenze/artifact, eliminando letture ripetute di guida/cache e version gate duplicati.
- **Dipendenze**: M1, M2.
- **Deliverable**:
  - cache lookup in memoria sui 65 record dietro interfaccia sostituibile (senza FTS/DB in v1): filtri per categoria/titolo/ID/tag/testo, paginazione, snippet brevi, entry completa su richiesta, `viewRef` e rilevazione vista stantia;
  - version gate lazy e condiviso per run: SDK installato, docs locali, versione online e disponibilità risorse distinti; TTL/refresh; offline/malformato → `unavailable`; nessun accesso remoto su cache-only; configurazione Wine/Proton;
  - registro fonti/evidenze/artifact: locator canonici, hash, timestamp, stati `source-acquired`/`source-consulted`/`evidence-verified`, deduplica per locator/hash, `research-result`/`scout-result` immutabili, ID indipendenti dalle sessioni OpenCode, retention/privacy e budget/conteggi deterministici;
  - comandi/API read-only e relativi schemi concisi, riusabili da plugin e CLI.
- **Test di accettazione**:
  - matrice lookup/version gate/evidenze di `RESEARCH_DESIGN.md` §7.1 (hit/miss, filtri, paginazione, vista stantia; gate una volta per run, casi pari/più recente/risorsa mancante/offline/malformato, cache-only senza rete; riuso per hash senza riscaricare; sopravvivenza dei risultati alla chiusura sessione);
  - test reali Linux/Windows per percorsi SDK e snapshot/artifact; nessuna chiamata di rete non necessaria; nessuna scrittura in cache; nessuna dipendenza da modello/provider.
- **Rollback**: servizi read-only disattivabili; rimozione della directory state/artifact di test; cache e configurazioni agenti intatte.

### M4 — Motore di applicazione atomica, recovery e consenso strutturale locale

**Stato M4/M4.01: implementato su Linux, in attesa di review — verifica Windows reale UNVERIFIED; nessun commit M4/M4.01** (comando ripetibile `python3 -B -m unittest discover -s tests -v`). Motore in `msfs_engine/patch.py`, `msfs_engine/staging.py`, `msfs_engine/journal.py`, `msfs_engine/approval.py`, `msfs_engine/authority.py`, `msfs_engine/apply.py`, `msfs_engine/batch.py`, CLI in `msfs_engine/cli.py`; test in `tests/test_m4_apply.py`, `tests/test_m4_recovery.py` e `tests/test_m4_01.py`. M4.01: identità transazionale ancorata alla cache canonica (realpath/alias) con lock e binding in `.<cache>.msfs_engine/`; configurazioni incompatibili sulla stessa cache e directory state/journal/backup condivise tra cache diverse sono rifiutate con `E_CACHE_CONFIG_CONFLICT` prima di recovery o mutazioni; cache realmente indipendenti restano separate. Contract-A: registro locale immutabile `update-request` (`authority register/get`) e applicazione `entry.insert`/`entry.update` con `authorityRef` per operazione verificato, claim esatto materializzato (placeholder documentato `{"fromAuthority": ref}` o stringa esatta) e status `user-typed (authoritative)` imposto; per `entry.update` sono preservati identità, campi non nominati e relazioni, e un contratto ordinario non può alterare claim/status di una entry autorevole; riferimenti non registrati, claim alterati, status errati o authoritative senza autorità sono rifiutati fail-closed. Limiti residui dichiarati: `entry.merge` deriva la categoria solo se tutte le entry superseded appartengono a una sola categoria, altrimenti `E_MERGE_CATEGORY_DECISION_REQUIRED` (il contratto M2 non ha un campo categoria esplicito); lo stato `legacy_active.json` inizializzato è fail-closed se mancante/corrotto; l'estensione Contract-A a `entry.merge`/supersedes tra entry resta fuori contratto e richiede una decisione del Product Owner (M6.01); la verifica reale Windows di lock/swap/fsync/path resta da eseguire; il canale di consenso interattivo TUI/Desktop, l'enforcement permessi e l'integrazione degli agenti/plugin restano M5/M6. Note operative: `apply` ordinario/strutturale richiede i feature flag `cache_apply_ordinary`/`cache_apply_structural`; su POSIX la durabilità usa scrittura temp + `fsync` file + `os.replace` + `fsync` directory, su Windows `os.replace` + `fsync` file senza `fsync` directory stdlib (differenza documentata, comportamento reale UNVERIFIED).

- **Obiettivo**: implementare l'unico percorso di mutazione ordinaria e strutturale della cache, transazionale e recuperabile, con consenso umano locale semplificato e CLI canonica.
- **Dipendenze**: M1, M2, M3 (viste e registro).
- **Deliverable**:
  - patcher a intervalli con preservazione byte dei tratti non toccati, stati interni completi (`ready`→`completed`), lock OS con timeout, backup/snapshot ID per edizione, hash del risultato atteso prima dello swap, journal e recovery deterministico, replay/idempotenza, batch multi-operazione e conflitti dichiarati (`E_BASE_CONFLICT`);
  - registro legacy `confidence: "medium"` e operazioni strutturali (`entry.retitle`, categorie) con UUID storici invariati;
  - meccanismo di consenso strutturale locale: pending request + digest canonico di modalità/target/modifiche/base-vista, conferma umana interattiva, record monouso con scadenza nel journal, consumo atomico, errori fail-closed `E_APPROVAL_*`; nessuna firma/chiave/keyring/servizio esterno; `--auto` non crea né soddisfa il record;
  - CLI canonica per apply/validazione/diagnostica/recovery e wrapper di compatibilità delle utility esistenti (stessi output/exit code nella fase di transizione).
- **Test di accettazione**:
  - intera suite bloccante di `CACHE_UPDATE_DESIGN.md` §7.2: formato/baseline, legacy, operazioni, lifecycle/recovery con crash injection in ogni fase, concorrenza due processi, batch, compatibilità wrapper;
  - matrice consenso: record assente/forgiato/mismatch/scaduto/consumato/negato/canale non interattivo o `--auto` → nessuna mutazione; payload modificato invalida il digest; approvazione esatta valida applica una sola volta; testato su copia, mai sulla cache operativa;
  - test reali Linux e **Windows reale** per lock, swap atomico, path e filesystem; baseline 65/UUID/formato invariata dopo i test; nessun modello/provider.
- **Rollback**: feature flag disattiva il nuovo apply e ripristina i wrapper legacy; ogni transazione ha backup/journal e comandi di recovery; nessuna conversione di formato; in caso di regressione si ripristina il backup dell'edizione e si disabilita il percorso.

### M5 — Plugin OpenCode V2, permessi e capability, catena runtime, contabilizzazione e verifiche runtime

**Stato M5: implementato su Linux, in attesa di review — nessun commit M5; TUI/Desktop e Windows reale UNVERIFIED** (comando ripetibile `python3 -B -m unittest discover -s tests -v`). Catalogo unico e policy in `msfs_engine/tooling.py` (esposto da `schema tools`/`schema permissions`), ledger atomico in `msfs_engine/ledger.py`, CLI `tool-call` e `ledger`; plugin sottile in `plugin/msfs-cache/` (`package.json`, `index.ts`, `runtime.mjs`, `permission-profiles.json` pronti per M6, test Node in `tests/runtime.test.mjs`), test Python in `tests/test_m5_plugin.py`. Verifiche reali Linux headless OpenCode V2 2.6.4 (sandbox XDG isolata, senza modificare agenti/configurazioni globali): caricamento plugin directory, invocazione diretta `cache_lookup` via modello con risultato JSON dal motore Python, diniego permesso `Permission denied: msfs_cache_lookup`, ledger `executed=1`/`permissionDenied=1`. Limiti residui dichiarati: TUI/Desktop (selettore agenti, menzioni, dialog interattivo di consenso) restano UNVERIFIED; il consenso strutturale usa il fallback locale esplicito M4 CLI TTY con binding cache verificato; la visibilità dello schema non è hiding automatico (enforcement via `ctx.permission.assert` + guard runtime); `general` mantiene permessi ampi come da CP04.00; hook `execute.before` e deduplica outer execute verificati deterministicamente, non osservati nella prova reale con tool diretto; Windows reale (lock/process tree/path/fsync) UNVERIFIED; nessun profilo applicato ai file agente originali (M6).

- **Obiettivo**: esporre il motore tramite plugin V2 sottile e trasformare in enforcement verificato la matrice permessi/azioni, il controllo delle catene di delega, il consenso strutturale interattivo e la contabilizzazione.
- **Dipendenze**: M2, M4 (M3 per lookup/artifact), M1.
- **Deliverable**:
  - plugin directory (`package.json`/`index.ts`) con pochi tool strutturati e JSON Schema minimi sopra il motore, nessuna logica di business nel plugin, invocazione asincrona/worker con timeout, cancellazione cooperativa/`context.signal` e nessun processo orfano;
  - guard di catena runtime tramite `context.sessionID/agent/messageID/id` e `ctx.session.get` (ignora campi modello), azioni `msfs_*`, `ctx.permission.assert` per azione; profili permessi di ruolo testati su agenti fittizi (inclusi `execute: deny`, dinieghi espliciti al posto di wildcard distruttivi, Triage senza tool plugin, `general` senza apply cache);
  - ledger/hook di contabilizzazione per tentativi, negati da permesso, negati da guard/consenso, eseguiti e falliti, con deduplica dell'outer `execute` e persistenza atomica;
  - canale di consenso strutturale integrato e verificato su **TUI/Desktop reale** (operazione sintetica, non cache reale), con test negativi `--auto`/non interattivo e registrazione sanificata; verifica TUI/Desktop di selettore agenti, menzioni e visibilità; test di caricamento/chiamata plugin su Windows reale;
  - profili permessi pronti per l'applicazione ai file agente in M6; nessuna modifica globale ai built-in.
- **Test di accettazione**:
  - tutti i casi di `PERMISSION_DESIGN.md` §3/§4/§6: spoof ignorato, Writer/Updater diretti rifiutati `E_CALLER_CHAIN`, catene autorizzate eseguono, negazioni per ruolo prima del motore, `execute: deny` con tool diretti funzionante, visibilità schema documentata come limite separato dall'enforcement;
  - consenso: tutti i casi fail-closed e applicazione singola su runtime reale; se il canale interattivo non risulta fail-closed in TUI/Desktop, l'apply strutturale resta disabilitato e il cutover strutturale bloccato;
  - timeout/cancellazione senza bloccare il server né lasciare processi orfani; contatori corretti senza doppio conteggio; test Windows significativi (il plugin directory è la forma preferita);
  - `general` non può applicare cache; nessun segreto/credenziale nel repo; nessun `model`/provider; nessuna modifica a configurazioni globali.
- **Rollback**: disattivare plugin/azioni con feature flag e usare la CLI canonica; ripristinare eventuali profili agente da backup; cache non modificata (i test usano fixture); le eventuali funzionalità non verificate restano spente.

### M6 — Revisione prompt agenti esistenti, allineamento contratti e accuratezza

**Stato M6: implementato su Linux, committed localmente `7519881` (nessun push); workflow agentici reali TUI/Desktop e Windows UNVERIFIED** (comando ripetibile `python3 -B -m unittest discover -s tests -v`). Rivisti `msfs-cache-updater.md`, `MSFS-Cache-Writer-Subagent.md`, `MSFS-Research-SubAgent.md`, `MSFS-Source-Scout.md`, `plan-msfs.md`; **Triage invariato byte-per-byte**. Tutti gli agenti specializzati sono `mode: subagent`, senza campi `model`/provider; applicati i profili permessi M5 (`msfs_*`) e i confini built-in approvati; il Planner ha delega mirata solo a Research (niente cache update automatico), Updater/Writer mantengono i guard di catena e usano i tool nativi (`authority_register`, `cache_apply_structural` con consenso umano CLI, `cache_apply_ordinary`, `result_submit`/`result_get`, `evidence_*`, `version_gate`, `cache_lookup`, `cache_status`/`cache_recover`). Test in `tests/test_m6_agents.py` (frontmatter V2, coerenza permessi/tool, assenza funzionalità obsolete, guardrail/responsabilità, workflow rappresentativo isolato con catene autorizzate/negate). Verifica reale OpenCode V2 2.6.4 in sandbox isolata: `debug agents` carica i sei agenti con `mode: subagent`, permessi e nessun campo modello. Limiti residui dichiarati: gli agenti originali non sono installati nelle configurazioni globali; gli workflow agentici reali con LLM/TUI/Desktop e Windows restano da verificare (benchmark M9, orchestratore M7 assente e testato con fixture sintetiche); le utility legacy di shaping dump (`declog_chat.py`, `declogger_FS2020_manualonly.py`, `split_extracts.py`) restano su allowlist shell ristretta dell'Updater perché non ancora esposte come tool M5; Contract-A copre `entry.insert` e `entry.update` per correzioni autorevoli (M6.01), mentre `entry.merge`/supersedes autorevoli restano fuori contratto e in attesa di decisione Product Owner; nessun modello/provider hardcoded.

**Stato M6.01: implementato su Linux, committed localmente `7519881` con M6 (nessun push)** (comando ripetibile `python3 -B -m unittest discover -s tests -v`). Parità legacy Contract-A per correzioni autorevoli di entry esistenti: `entry.update` accetta `authorityRef` di operazione, materializza il claim esatto registrato con status `user-typed (authoritative)`, preserva identità/campi non nominati/relazioni/edition trail e verifica l'autorità per singola operazione; `entry.update`/`openQuestion.resolve` ordinari non possono alterare claim/status autorevoli; test mirati in `tests/test_m6_01_contract_a.py` e workflow agente in `tests/test_m6_agents.py`. `entry.merge` autorevole non implementato (decisione contrattuale Product Owner); formato cache e cache operativa invariati; Triage invariato; nessun commit/push.

- **Obiettivo**: aggiornare i prompt degli agenti esistenti ai contratti/servizi/plugin verificati, applicare i profili permessi e recepire integralmente `PERMISSION_DESIGN.md` §8, preservando responsabilità e garanzie.
- **Dipendenze**: M2, M3, M5.
- **Deliverable**:
  - prompt rivisti per Updater, Writer, Research, Source Scout e Planner: riferimenti a contratti/utility/plugin invece di duplicare fallback, letture guida/cache, hash, JSON, shell e version gate; Writer non orchestra patch manuali, Updater non fa polling/coordinamento meccanico, Research/Scout non applicano;
  - applicazione dei profili permessi (mode/azioni/dinieghi) e istruzioni di scope; **Triage non modificato nelle responsabilità** (eventuale solo profilo permessi di sola lettura della slice già previsto, senza cambi di compito);
  - aggiornamenti di accuratezza: frase “assenza di evidenza non è prova di impossibilità”; sezione facoltativa Ipotesi e PoC per Planner; outcome distinti inclusi `experiment-failed` fuori cache; `Never fabricate`/`Never invent API` preservati; formato cache/status invariati;
  - allineamento della guida/schema macchina senza modificarne il significato; fixture di regressione dei prompt e report di diff.
- **Test di accettazione**:
  - test di regressione contratti e prompt di `CACHE_UPDATE_DESIGN.md` §7.2, `RESEARCH_DESIGN.md` §7.1 e `PERMISSION_DESIGN.md` §8 (fast/standard/deep, citazioni/status/conflitti, ipotesi etichettate e PoC con criteri, esito negativo circoscritto a configurazione testata);
  - permessi effettivi verificati su agenti reali in sandbox: nessun tool/azione di scrittura fuori ruolo, Triage senza cache/verifica, Planner read-only sul progetto, Writer solo ordinario/Updater strutturale;
  - nessuna modifica a formato/status cache o definizioni della guida; test Linux/Windows; nessun modello/provider.
- **Rollback**: ripristinare i prompt e i permessi precedenti dai backup dell'installer; i wrapper legacy e la CLI restano disponibili; nessun dato di cache modificato dai test di revisione.

### M7 — Orchestratore unico, routing adattivo e capacità implementativa `general`

**Stato M7: implementato su Linux, committed localmente `e6e9182` (nessun push); TUI/Desktop, selettore/visibilità UI e Windows UNVERIFIED** (comando ripetibile `python3 -B -m unittest discover -s tests -v`). Nuovo agente primario `custom agent/OpenCode MSFS.md` (`mode: primary`, 40 step, 13 266 byte totali / 10 930 corpo prompt), specialisti esistenti conservati `mode: subagent` e Triage invariato byte-per-byte; alias runtime `OpenCode MSFS` aggiunto al profilo `orchestrator` (alias legacy `msfs-orchestrator` mantenuto) con `plugin/msfs-cache/permission-profiles.json` rigenerato. Routing adattivo direct/cache-first/technical research/development planning/cache update/dump ingestion/implementation/composite con esiti terminali; delega `general` limitata a scope/piano/test con guard cache, fallback esplicito Build non delegabile. Test deterministici in `tests/test_m7_orchestrator.py` (frontmatter/permessi/alias/canali/routing/guardrail/uso tool) e Node aggiornato: **129 test Python + 10 test Node OK**. Smoke reali OpenCode V2 2.6.4 in sandbox XDG/cache/fixture isolate con modello ereditato `opencode-go/deepseek-v4.1-flash` (sessioni `model=null`): direct 2,5 s senza deleghe; cache hit 8,5 s senza Research remoto; implementazione `OpenCode MSFS → general` 36,4 s con test verdi e file protetti invariati; Contract-A `OpenCode MSFS → Updater → Writer` 68,8 s con receipt `completed`/`authority-a` e trail; planning `OpenCode MSFS → plan-msfs → MSFS-Research-SubAgent` 120,9 s con result ref e cache invariata; technical research mirata 84 s con version gate condiviso e `research-result`; Writer diretto rifiutato `E_CALLER_CHAIN` senza retry né mutazioni. Limiti/evidenze: un primo smoke Research ampio ha superato il timeout di 180 s con sessione figlia interrotta senza resultRef; un primo smoke planning ha tentato di riusare un `sessionID` troncato con retry errati — prompt orchestratore rafforzato (ID completo e nessun retry identico) e rerun planning superato; TUI/Desktop (selettore agenti, menzioni, dialog di consenso strutturale), hiding UI e Windows restano UNVERIFIED; `general` conserva permessi built-in ampi (scope per istruzione, guard plugin solo sui tool cache); installer legacy/README non aggiornati fino a M8; merge autorevole resta fuori scope. Evidenze runtime registrate solo in sandbox temporanea poi rimossa; nessun modello/provider hardcoded.

- **Obiettivo**: introdurre l'orchestratore unico come unico agente MSFS selezionabile, il routing adattivo e la delega preliminare di implementazione a `general`, mantenendo i ruoli specialistici e Triage invariato.
- **Dipendenze**: M5, M6, M3, M4.
- **Deliverable**:
  - agente orchestratore e configurazione ruoli (`plan-msfs`, Updater, Research, Scout, Writer, Triage come specialisti/subagent secondo `ORCHESTRATION_DESIGN.md`), routing/escalation/de-escalation con esiti terminali e registro motivo;
  - delega implementativa a `general` con piano/scope, criteri di test e guard plugin, più fallback esplicito a Build; nessuna modifica globale ai built-in; metriche per valutare problemi concreti di qualità/scope/permessi/efficienza;
  - test manuali/automatici TUI/Desktop per selettore unico, menzioni, visibilità subagenti e consenso strutturale end-to-end; test Windows delle configurazioni agente;
  - report delle verifiche runtime e decisione documentata su eventuale futuro MSFS-Developer solo se emergono problemi concreti.
- **Test di accettazione**:
  - scenari 1–12 di `ORCHESTRATION_DESIGN.md` §9: cache hit/miss, deep research, piano, version gate, update ordinario/strutturale, ingestione dump con Triage invariato, ambiguità/multi-intento, servizi assenti, revisione esterna opzionale;
  - nessun loop/rimbalzo, esiti terminali, nessuna scrittura non autorizzata, consenso strutturale bloccante e `--auto` inefficace;
  - task implementativo circoscritto delegato a `general`: modifiche solo nello scope, test superati, file protetti invariati, guard cache `E_CALLER_CHAIN`, risposta all'orchestratore; fallback handoff Build funzionante; solo l'orchestratore MSFS appare primary in TUI/Desktop verificata;
  - baseline/cache invariate, nessun `model`/provider, nessun built-in globale modificato, Triage invariato.
- **Rollback**: ripristinare i precedenti agenti primary e i frontmatter via backup installer, disattivare l'orchestratore con feature flag; ripristinare prompt/permessi M6 se necessario; CLI/plugin e cache restano compatibili.

### M8 — Installer multipiattaforma, configurazione utente e migrazione conservativa

**Stato M8: implementato su Linux, in attesa di review — nessun commit M8; Windows reale e TUI/Desktop UNVERIFIED** (comando ripetibile `python3 -B -m unittest discover -s tests -v` e `node --test plugin/msfs-cache/tests/runtime.test.mjs`). Motore installer in `msfs_engine/installer.py`, CLI canonica in `msfs_engine/cli.py` (`install`, `install-health`, `rollback`, `uninstall` con `--dry-run`/`--yes`/`--interactive`), wrapper legacy sottile in `utilities/install_agents.py`; configurazione M1 estesa con `sdk.documentation_root`/`sdk.samples_root`; plugin `runtime.mjs`/`index.ts` risolve il generato `install.json` (env ancora prioritario); documentazione aggiornata in `README.md`, `INSTALL.md`, `plugin/msfs-cache/README.md`, `utilities/README.md`. Test in `tests/test_m8_installer.py` (16 test): installazione pulita, dry-run, idempotenza, health check, migrazione legacy con backup/stato adottato, upgrade V2/untracked con cleanup file posseduti, cache utente e stato transazionale preservati, agenti/plugin/JSONC/provider/MCP estranei intatti, percorsi relativi/assoluti/Unicode/spazi/symlink, SDK nativo e Wine/Proton, rilevamento Steam con selezione esplicita su ambiguità, dipendenze mancanti, installazione interrotta recuperata, rollback, disinstallazione selettiva, UI interattiva testuale e caricamento reale OpenCode V2 2.6.4 in sandbox XDG isolata (agenti + plugin) senza prove LLM; suite completa **145 test Python + 11 test Node OK**. Limiti dichiarati: Windows reale (path/lock/fsync/plugin/installer) e TUI/Desktop (selettore, dialog consenso) restano UNVERIFIED; il motore Python resta nel checkout sorgente registrato e validato (non copiato); SDK/Docs/Samples non vengono installati/aggiornati (futuro SDK Manager); il plugin viene caricato da `<opencode-config>/plugins/msfs-cache` con `install.json` e il consenso strutturale resta sul fallback CLI TTY; eventuali feature flag esistenti sono preservati e il cutover non è abilitato.

**Stato M8.01: risolta la dipendenza dal checkout sorgente in modalità standard — nessun commit M8/M8.01; Windows reale e TUI/Desktop restano UNVERIFIED.** Default `--mode standard`: l'installer distribuisce in `<opencode-config>/msfs-cache/runtime/` una copia gestita e autosufficiente di `msfs_engine` (inclusi `data/legacy_registry.json`) e delle risorse normative/utility effettivamente necessarie (`utilities/MSFS2024_informations.guide.json`, `declog_chat.py`, `declogger_FS2020_manualonly.py`, `split_extracts.py`); plugin `install.json`, placeholder `{{REPO}}` negli agenti e health check usano il runtime installato, che resta operativo dopo spostamento/rimozione del checkout sorgente. `--mode development` mantiene esplicitamente il collegamento al checkout. Manifest e health verificano modalità, versione runtime, hash dei file installati e coerenza permessi runtime/plugin/agenti; aggiornamenti e rollback includono l'intero runtime; la disinstallazione standard rimuove runtime/agenti/plugin/config ma preserva cache utente (anche esterna), stato transazionale e binding; il rollback non cancella né ripristina modifiche legittime alla knowledge cache successiva all'installazione. Test mirati aggiunti in `tests/test_m8_installer.py`: runtime standard indipendente dopo rimozione sorgente + CLI installata `version`/`install-health`, aggiornamento coerente e rollback completo del runtime con dati utente preservati, cache esterna e stato preservati alla disinstallazione, modalità development esplicita; caricamento reale OpenCode V2 2.6.4 con plugin/runtime installato dopo rimozione del sorgente.

- **Obiettivo**: rendere l'installazione, l'aggiornamento e il ripristino affidabili e idempotenti su Linux e Windows, con configurazione centralizzata e migrazione graduale senza riscrivere la cache.
- **Dipendenze**: M1, M5, M6, M7.
- **Deliverable**:
  - installer aggiornato: risoluzione corretta placeholder/path Windows-Linux e Wine/Proton, dry-run/anteprima senza scritture, backup automatico delle definizioni sovrascritte, skip idempotente, controlli Python/runtime/SDK (Docs/Samples/`version.txt`), deploy del plugin directory e degli agenti con permessi/mode corretti; nessun override di built-in globali;
  - configurazione utente inizializzata/migrata con percorsi e feature flag; comandi di disinstallazione/ripristino;
  - runbook di migrazione conservativa: congelamento baseline già in M1, backup, nessuna conversione di formato, wrapper legacy mantenuti fino al cutover, rollback provato.
- **Test di accettazione**:
  - installazione pulita e upgrade in ambiente isolato Linux e **Windows reale**; dry-run = zero scritture; seconda esecuzione = nessuna modifica (idempotenza); backup/restore completo;
  - path/placeholder corretti su entrambi i sistemi; plugin caricato e chiamato; agenti installati con mode/permessi attesi e Triage invariato; SDK Wine/Proton risolto; nessun `model`/provider;
  - disinstallazione/ripristino lascia il sistema come prima; cache e baseline 65/UUID/formato validate invariate; utility legacy funzionanti.
- **Rollback**: eseguire il ripristino dai backup dell'installer e disattivare i feature flag; i wrapper legacy restano operativi; nessuna migrazione di cache da annullare.

### M9 — Benchmark, cutover progressivo e chiusura

- **Obiettivo**: misurare il nuovo sistema contro la baseline, chiudere le verifiche runtime con evidenza reale e attivare le funzionalità per gradi con criteri concordati e reversibili.
- **Dipendenze**: M1–M8.
- **Deliverable**:
  - harness di benchmark ripetibile e scenari delle milestone/design (`CACHE_UPDATE_DESIGN.md` §7.3, `RESEARCH_DESIGN.md` §7.2, `ORCHESTRATION_DESIGN.md` §9, `AUDIT.md`, `BEHAVIORAL_AUDIT.md` §11), con cache/SDK/configurazione fissi e nessun modello hardcoded;
  - report metriche pre/post per task completato e validato: step, tool call, riletture/ricerche duplicate, contesto trasferito, token input/output/reasoning/cache read e compattazioni, troncamenti, errori/retry/permessi, interventi umani, tempi, qualità (citazioni/status/conflitti), integrità cache e residui staging;
  - piano di cutover a stadi con feature flag: servizi read-only → apply ordinario singolo → batch/relazioni/open question/A → strutturale con consenso → prompt revisionati → orchestratore → `general`; criteri go/no-go concordati con il Product Owner prima di ogni stadio;
  - report finale di verifica con esito delle verifiche runtime integrate (TUI/Desktop, Windows, async/timeout, consenso, contabilità) e decisione motivata su `general`/eventuale MSFS-Developer.
- **Test di accettazione**:
  - benchmark e test di regressione verdi; nessuna regressione qualitativa o di integrità rispetto alla baseline; `validate_cache.py` → `OK` dopo ogni operazione autorizzata; 65 record/UUID/trail/formato preservati;
  - nessuna scrittura non autorizzata, nessun loop/attesa artificiale, nessuna violazione di permessi/consenso; `--auto` non approva lo strutturale;
  - rollback di ogni stadio provato prima del cutover successivo; evidenze runtime reali allegate; eventuali `UNVERIFIED` bloccano solo la funzione interessata e sono dichiarati, non simulati.
- **Rollback**: disattivare il feature flag della funzione e tornare alla milestone/stadio precedente; ripristinare prompt/configurazione da backup installer; ripristinare l'ultima edizione valida da backup/journal; formato cache invariato e nessuna conversione da invertire.

## 4. Verifiche runtime ancora mancanti — integrazione

| Verifica | Milestone | Gate / comportamento fail-closed |
|---|---|---|
| Contesto runtime, spoof, catena delega, assert per azione, `execute: deny` | M5 | Test bloccanti su runtime reale; catena non valida → `E_CALLER_CHAIN`/permission denied |
| Canale consenso strutturale TUI/Desktop e `--auto`/non interattivo | M4 (motore), M5 (UI reale), M7 (end-to-end) | Se il canale non è fail-closed o non verificato, apply strutturale disabilitato e cutover strutturale bloccato |
| Selettore agenti, menzioni, visibilità/hiding schema | M5 (plugin/permessi), M7 (orchestratore) | Enforcement indipendente dalla visibilità; nessun hiding assunto senza test |
| Timeout, cancellazione `context.signal`, concorrenza, contabilità deduplicata | M4 (lock/journal), M5 (plugin/worker) | Nessun blocco event loop/processo orfano; contatori atomici; test di carico/timeout |
| Windows: path, config, engine, lock, filesystem, plugin, installer, Wine/Proton | M1, M4, M5, M8 | Esecuzione reale su Windows richiesta; nessuna dichiarazione per simulazione |
| `general` come implementazione delegata: scope, guard cache, qualità/efficienza | M5 (guard), M7 (flusso), M9 (benchmark) | Guard attivo; rivalutazione Developer solo con problemi concreti documentati |
| Version gate online/TTL, policy sufficienza, budget | M3, M9 | Unavailable/timeout mai “pari”; parametri calibrati con benchmark |
| MCP locale | fuori v1 | Non necessario per OpenCode-only; eventuale estensione futura solo con esigenza multi-client dimostrata |

## 5. Decisioni ancora necessarie

Nessuna decisione ulteriore blocca l'avvio di M1 dopo l'approvazione di questa roadmap. Le decisioni sotto indicate vanno chiuse entro la milestone competente, senza nuove fasi teoriche:

1. **Canale interattivo di consenso strutturale**: API/UI esatta in OpenCode V2/TUI/Desktop o prompt CLI, formato sintesi/digest, scadenza e cleanup del record; verifica negativa di `--auto` e run non interattivi (M4/M5). Restano esclusi firma/chiave/keyring.
2. **Dettagli finali permessi/capability**: conferma degli allow/deny per azione, `execute: deny`, pattern di path Triage/Planner ed `external_directory`, accettazione o mitigazione del limite di visibilità schema (M5/M6); Triage resta invariato nelle responsabilità.
3. **Sedi e retention**: ubicazione di journal, backup, artifact/evidence e configurazione utente, feature flag di rollback, retention/privacy (M1/M3/M8).
4. **Criteri di rivalutazione di `general`**: metriche e soglie per qualità, scope, permessi, efficienza; quando passare a handoff Build o proporre un MSFS-Developer (M7/M9). Nessun nuovo agente Developer è adottato ora.
5. **Benchmark e cutover**: soglie go/no-go e ordine di attivazione per stadio, da concordare prima del cutover (M9); nessun risparmio quantitativo promesso prima delle misure.
6. **Ambiente reale di verifica**: disponibilità e pianificazione dei test manuali TUI/Desktop e Windows; se mancanti, le funzioni dipendenti restano spente e documentate `UNVERIFIED`.
7. **Policy version gate e sufficienza evidenze**: sorgenti online/TTL, criteri di sufficienza e budget iniziali da calibrare con i benchmark (M3/M9, da `RESEARCH_DESIGN.md` §7.3).

**Mi fermo qui in attesa dell'approvazione del Product Owner e del revisore esterno. Nessuna implementazione o modifica ai file di prodotto è stata eseguita.**
