# OpenCode MSFS — Architecture V3 e Piano di sviluppo (M0 approvato)

**Data:** 21 dicembre 2026  
**Stato:** architettura V3 e piani V3-1, V3-2 e V3-3 approvati dal Product Owner; documento storico di riferimento.  
**Branch:** `feature/architecture-v3` · **Workspace:** Architecture V3.

## 1. Principio architetturale fondamentale

> **Rigore deterministico nella gestione della conoscenza, libertà agentica nel suo utilizzo.**

La Knowledge Cache è uno strumento accessorio al task, non un orchestratore. Gli agenti standard e custom di OpenCode devono poter investigare, pianificare, delegare e implementare secondo il proprio workflow nativo. La gestione e il mantenimento della cache non devono interrompere o condizionare il completamento del task principale; le proposte di aggiornamento vengono presentate al termine, salvo richiesta contraria dell’utente.

## 2. Decisioni approvate

1. **Persistenza:** SQLite è il backend primario e unica fonte persistente della Knowledge Cache; JSON resta formato di importazione, esportazione, backup e condivisione. La migrazione deve essere lossless, senza doppia scrittura.
2. **Strumenti:** quattro tool pubblici per gli agenti — `knowledge_search`, `knowledge_get`, `knowledge_info`, `knowledge_update`. Le operazioni strutturali restano inizialmente riservate alla CLI amministrativa.
3. **Autorizzazione:** consenso nativo OpenCode + grant monouso legato al digest del batch. Consumo del grant, mutazione delle entry, Edition Trail e ricevuta avvengono nella stessa transazione SQLite. I conflitti sono rilevati a livello di entry, non con invalidazione globale della cache. `--auto` e autorizzazioni permanenti non devono sostituire il consenso specifico: verifica sperimentale anticipata e vincolante per il contratto di autorizzazione.
4. **Installazione e istruzioni:** installazione globale di engine/plugin/cache/documentazione condivisa e attivazione opzionale per progetto tramite marker `.opencode/msfs-knowledge.json` e blocco gestito in `AGENTS.md`. Preservazione integrale delle istruzioni preesistenti, gestione del fallback nativo `CLAUDE.md`, dry-run, backup, ripristino e gestione dei conflitti senza sovrascritture autonome.
5. **Dismissione V2:** gli agenti custom, l’orchestrazione e il workflow agentico V2 non fanno parte del prodotto V3. La V2 resta preservata nel branch/workspace dedicati come riferimento e supporto legacy. Gli agenti standard e gli agenti custom dell’utente non vengono modificati.
6. **Naming:**

| Ambito | Nome |
|---|---|
| Prodotto | OpenCode MSFS |
| Branch Git | `feature/architecture-v3` |
| Workspace | Architecture V3 |
| Motore Python | `msfs_engine` |
| Plugin | `msfs-knowledge` |
| CLI | `msfs-engine` |
| Database | `knowledge.sqlite` |
| Guida | `KNOWLEDGE_GUIDE.md` |
| Template | `AGENTS.block.md` |
| Marker progetto | `.opencode/msfs-knowledge.json` |

## 3. Architettura V3

```text
OpenCode (Build / Plan / general / agenti custom)
        │
        ├── AGENTS.md di progetto: blocco gestito breve
        │        └── guida condivisa risolta via knowledge_info
        │
        └── Plugin globale sottile msfs-knowledge
                 │  marker assente → nessun tool, nessun hook, nessun Python
                 │  marker presente → 4 tool
                 ▼
        Motore Python msfs_engine
                 ├── validazione e contratti
                 ├── SQLite + FTS5 + migrazioni
                 ├── import/export JSON
                 ├── transazioni, backup, recovery
                 ├── grant/ricevute nel DB
                 └── installer globale + attivazione progetto
```

### 3.1 Conflitti a livello di entry

- Ogni entry possiede `revision` monotona e `content_hash`.
- Le operazioni `update` dichiarano `expectedRevision`; il conflitto è verificato solo sulle entry modificate dal batch e sulle precondizioni referenziali toccate.
- Due aggiornamenti concorrenti su entry indipendenti vengono serializzati da SQLite e possono essere entrambi committati. Un batch è atomico: un conflitto su una sua operazione annulla l’intero batch.
- L’Edition Trail riceve una nuova riga per batch committato; non esiste una precondizione globale `baseEdition` per le operazioni ordinarie.
- Le operazioni strutturali (categorie, riordino, merge) restano amministrative e separate.

### 3.2 Grant e ricevute nello stesso database

Tabelle previste nello schema V3:

- `write_grants`: `grant_id`, `batch_digest`, payload canonico, riepilogo, `idempotency_key`, stato, scadenza, `consumed_at`, `receipt_id`.
- `receipts`: `receipt_id`, `grant_id`, `batch_digest`, `idempotency_key`, riferimento all’edizione, `applied_at`, esito.
- `entries.revision`.

Flusso V3-2: preparazione e validazione del batch → grant `pending` → consenso esplicito → commit in un’unica transazione `BEGIN IMMEDIATE` che verifica/consuma il grant, ricontrolla le revisioni, aggiorna entry/relazioni/FTS, aggiunge la riga Edition Trail e inserisce la ricevuta. Qualsiasi errore esegue rollback anche del consumo. Un retry idempotente restituisce la ricevuta esistente.

### 3.3 Catalogo tool

| Tool | Funzione | Autorizzazione |
|---|---|---|
| `knowledge_search` | Ricerca full-text e filtri, risultati concisi con UUID, stato, data, snippet, revisione. | Lettura |
| `knowledge_get` | Entry completa per UUID con fonti, relazioni, cronologia e revisione. | Lettura |
| `knowledge_info` | Schema, legenda stati, versione, integrità, percorso guida condivisa. | Lettura |
| `knowledge_update` | Batch atomico di inserimenti/aggiornamenti ordinari. | Consenso esplicito + grant monouso |

Non esposti agli agenti: import/export, migrazioni, backup/restore, operazioni strutturali, recovery e amministrazione.

### 3.4 Standard agent e OpenCode

- OpenCode carica `AGENTS.md` globali, di progetto e annidati, li combina senza risolvere conflitti e li applica a tutti gli agenti.
- Se una directory non ha `AGENTS.md`, viene letto `CLAUDE.md`; la creazione di `AGENTS.md` oscura `CLAUDE.md` nella stessa directory.
- Il plugin globale verifica il marker di progetto e registra i tool solo nei progetti attivati.
- Nessun agente custom, routing, delega o profilo permessi MSFS viene imposto.

### 3.5 Installazione a due livelli

- **Globale:** plugin `msfs-knowledge`, runtime Python, configurazione centrale, guida `KNOWLEDGE_GUIDE.md`, template `AGENTS.block.md`, database `knowledge.sqlite` e backup.
- **Progetto:** marker `.opencode/msfs-knowledge.json` e blocco delimitato e versionato in `AGENTS.md`; nessuna modifica a `opencode.jsonc` o plugin locali.
- Installer con dry-run, anteprima diff, backup, ripristino, aggiornamento idempotente, deattivazione conservativa, rilevamento conflitti e gestione `CLAUDE.md`, file multipli/annidati e worktree.

## 4. Roadmap V3

| Fase | Contenuto | Dipendenze | Gate |
|---|---|---|---|
| **V3-1** | Fondamenta: contratto dati, SQLite, migrazioni, import/export lossless, servizi read-only, prova consenso OpenCode | Approvazione piano | Baseline e round-trip invariati; esito prova consenso documentato |
| **V3-2** | Scrittura transazionale: batch ordinari, revisioni entry, grant/ricevute nel DB, Edition Trail, backup/recovery, CLI strutturale | V3-1 | Test conflitti, autorizzazioni, crash/rollback, idempotenza |
| **V3-3** | Installer globale e attivazione progetto: marker, blocco `AGENTS.md`, `CLAUDE.md`, conflitti, dry-run, backup, deattivazione, guida | V3-1 | Preservazione byte, idempotenza, rollback |
| **V3-4** | Plugin sottile `msfs-knowledge` e 4 tool, registrazione condizionale, trasporto, timeout/cancellazione, consenso | V3-2, V3-3 | Progetti non attivati senza tool/spawn; attivati con 4 tool |
| **V3-5** | Migrazione da V2, upgrade installer, dismissione agenti V2, legacy/rollback | V3-4 | Cache V2 intatta fino a import esplicito; rollback completo |
| **V3-5.1** | Localizzazione IT/EN della GUI Desktop con i18n nativo, fallback inglese, selezione automatica dalla lingua OpenCode; **bloccante per il rilascio V3-5** | V3-5 GUI | Catalogo EN/IT, nessuna stringa UI hardcoded, fallback EN verificato |
| **V3-6** | Pilota, benchmark, verifica Linux/Windows/TUI/Desktop e cutover | Tutte | Integrità, prestazioni, UX e compatibilità verificate |

## 5. Piano definitivo V3-1

### Obiettivo

Costruire le fondamenta deterministiche V3 senza esporre plugin, tool agentici o scritture:

- schema SQLite completo, inclusivo di revisioni entry, grant e ricevute;
- migrazioni versionate;
- import/export JSON lossless della cache V2;
- validazione e servizi di lettura deterministici;
- prova sperimentale del consenso nativo OpenCode.

### Perimetro

Incluso:

1. Contratti e documentazione di fondazione.
2. Schema SQLite e migrazioni con checksum.
3. Import/export e validazione lossless.
4. Servizi read-only e CLI amministrativa (`knowledge import/export/validate/info/search/get`).
5. Prova sperimentale del consenso OpenCode in sandbox isolata.

Escluso:

- plugin `msfs-knowledge` di prodotto e registrazione tool;
- scrittura agentica e consumo runtime dei grant;
- installer globale e attivazione progetto;
- blocco `AGENTS.md`, `CLAUDE.md` e guida di prodotto;
- modifica di agenti o configurazioni globali;
- migrazione della cache operativa;
- operazioni strutturali.

### Criteri di accettazione

- Import della cache V2 con 65 entry, 18 categorie, 47 righe Edition Trail, 24 cross-reference, 77 related, UUID storici ed eccezione legacy `confidence: "medium"`.
- Export completo semanticamente equivalente all’input; export per categoria ed entry coerenti.
- Validazione negativa di campi/status/riferimenti e rilevamento di manomissioni.
- Migrazioni idempotenti, checksum verificate, backup/rollback documentati.
- Ricerca FTS5 con fallback deterministico; letture concorrenti; nessuna scrittura accidentale.
- Report sperimentale del consenso OpenCode completo; eventuali limiti del canale nativo recepiti nel contratto V3-2.
- Nessun `model`/provider, nessuna modifica a configurazioni globali, agenti o cache operativa.
- Test solo in directory temporanee; Windows reale tracciato come gate multipiattaforma.

### Rollback

Rimozione dei nuovi moduli, test e fixture; nessuno stato operativo da ripristinare; cache V2 e configurazioni esistenti intatte.

## 6. Esito prova consenso OpenCode

La prova sperimentale anticipata (dettagli in [`docs/V3_CONSENT_PROBE.md`](docs/V3_CONSENT_PROBE.md)) ha dimostrato che `ctx.permission.assert` da solo non è un gate di consenso specifico:

- regole default/allow eseguono senza prompt;
- `--auto` approva automaticamente anche un `ask` forzato da hook;
- un agente con accesso shell/edit può scrivere direttamente il file di destinazione aggirando il plugin.

Il contratto V3-2 deve quindi usare un canale di conferma esplicita non soddisfatto da `--auto` o permessi permanenti e documentare/proteggere il limite dell'accesso diretto al filesystem. Questo punto è sottoposto al Product Owner prima di avviare V3-2.

## 7. Stato implementazione V3-1

**Stato: implementato, verificato e approvato dal Product Owner — 21 dicembre 2026.**

- Moduli V3: `msfs_engine/v3/` (`canonical.py`, `schema.py`, `store.py`, `cli.py`, `__main__.py`).
- Test dedicati: `tests/test_v3_1_knowledge.py` — **11/11 OK**.
- Suite completa: **207 test Python OK**; nessuna modifica a cache operativa, configurazioni globali, agenti o plugin V2.
- Verifica Windows reale: **UNVERIFIED**, gate multipiattaforma ancora aperto.
- Esito prova consenso: documentato in [`docs/V3_CONSENT_PROBE.md`](docs/V3_CONSENT_PROBE.md); il canale di consenso esplicito e i limiti dell'accesso diretto al filesystem restano da recepire nel contratto V3-2.
- V3-2, plugin, installer di progetto e migrazione operativa **non avviati durante V3-1**.

## 8. Stato implementazione V3-2

**Stato: implementato, verificato e approvato dal Product Owner — 21 dicembre 2026; Windows reale `UNVERIFIED`.**

- Modulo write: `msfs_engine/v3/write.py`; CLI amministrativa estesa in `msfs_engine/v3/cli.py`.
- Test dedicati: `tests/test_v3_2_write.py` — **16/16 OK**; suite completa **223 test Python OK**.
- Documento di dettaglio: [`docs/V3_2_WRITE_DESIGN.md`](docs/V3_2_WRITE_DESIGN.md).
- Separazione proposta/approvazione, canale TTY operativo, idempotenza uniforme, backup pre-scrittura sotto lock SQLite, conflitti entry-level, operazioni strutturali solo CLI.
- Nessun plugin/tool/agente aggiunto; nessuna modifica a cache operativa o configurazioni globali; nessun push/merge.

## 9. Stato implementazione V3-3

**Stato: implementato, verificato e approvato dal Product Owner — 21 dicembre 2026; Windows reale `UNVERIFIED`.**

- Moduli: `msfs_engine/v3/config.py`, `msfs_engine/v3/installer.py`, `msfs_engine/v3/project.py`; CLI estesa in `msfs_engine/v3/cli.py`.
- Risorse distribuite: `docs/KNOWLEDGE_GUIDE.md`, `docs/AGENTS.block.md`.
- Test dedicati: `tests/test_v3_3_installer.py` — **8/8 OK**; `tests/test_v3_3_project.py` — **10/10 OK**; suite completa **241 test Python OK**.
- Documento di dettaglio: [`docs/V3_3_INSTALLER_DESIGN.md`](docs/V3_3_INSTALLER_DESIGN.md).
- Installazione globale autosufficiente, launcher senza dipendenza dal checkout e resistente a copie locali di `msfs_engine`; attivazione conservativa `AGENTS.md`/`CLAUDE.md`, reversibilità byte-identica incluso file senza newline finale, nessuna modifica Git, nessun ripristino incrociato di backup tra checkout/worktree.
- Nessun plugin, tool o agente aggiunto; nessuna modifica a cache operativa o configurazioni globali; nessun commit/push/merge.

## 10. Stato implementazione V3-4

**Stato: implementato, verificato e accettato dal Product Owner — 21 dicembre 2026; consolidamento post-benchmark completato e verificato; Windows reale `UNVERIFIED`.**

- Plugin: `plugin/msfs-knowledge/{package.json,index.ts,runtime.mjs}`; test Node `plugin/msfs-knowledge/tests/runtime.test.mjs`.
- Installer: componente plugin in `<config>/plugins/msfs-knowledge/`, `install.json`, health/rollback/uninstall; CLI `knowledge info` espone `guidePath`.
- Piano `Plan` read-only: permesso nativo `deny` runtime + hook + guard `E_PLAN_READ_ONLY`; nessuna proposta persistente.
- Test dedicati: `tests/test_v3_4_plugin.py` — **5/5 OK**; test Node plugin — **8/8 OK** (suite Node completa 33/33 OK); `tests/test_v3_3_installer.py` — **9/9 OK**; `tests/test_v3_3_project.py` — **13/13 OK**; suite completa Python **250 test OK**; smoke runtime OpenCode 2.6.6 su progetto attivato/inattivato e `Plan`/`Build`.
- Documento di dettaglio: [`docs/V3_4_PLUGIN_DESIGN.md`](docs/V3_4_PLUGIN_DESIGN.md).
- Consolidamento post-benchmark V3: paragrafo fan-out della variante B nel template `docs/AGENTS.block.md`; contratto univoco `id` per `knowledge_get`, coerente con `knowledge_search` (`results[].id`), `entry.id` e CLI `knowledge get --id`; disattivazione dei progetti con template precedente preservata dopo l'aggiornamento centrale.
- Smoke finalizzato su OpenCode 2.6.6 in XDG temporanea isolata: schema `knowledge_get` con campo obbligatorio `id`; flusso `knowledge_search` → `results[].id` → `knowledge_get({id})` riuscito; `grants=0`, `receipts=0`; nessun file modificato.
- Nessun agente custom o modifica a `opencode.jsonc`; nessun commit/push/merge.


