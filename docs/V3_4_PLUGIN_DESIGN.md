# V3-4 — Plugin `msfs-knowledge` e quattro tool

**Stato:** implementato, verificato e accettato dal Product Owner — 21 dicembre 2026; consolidamento post-benchmark completato e verificato; Windows reale `UNVERIFIED`.  
**Base:** `7b11bf4` (V3-3).  
**Gate multipiattaforma:** Windows reale `UNVERIFIED`.

## Perimetro

V3-4 aggiunge il plugin sottile `msfs-knowledge`, quattro tool, trasporto verso
il motore, timeout/cancellazione, permessi nativi e installazione/health del
plugin. Non introduce agenti custom, routing, tool amministrativi o modifiche
a `opencode.jsonc`/agenti.

## Plugin

File: `plugin/msfs-knowledge/{package.json,index.ts,runtime.mjs}`.

- ID plugin `msfs-knowledge`; namespace `msfs`.
- Marker assente/invalido → nessun tool, nessun hook, nessun processo Python.
- Marker valido → quattro tool, caricati dal runtime installato tramite
  `install.json` generato dall'installer.
- Trasporto: `python -I <central>/bin/msfs-engine.py knowledge …`; nessuna
  dipendenza dal checkout o dal `cwd`.
- `knowledge_update` invia stdin JSON a `knowledge submit --file -`; nessuna
  applicazione, approvazione o scrittura di entry.

## Tool

| Tool | Azione permesso | Uso |
|---|---|---|
| `knowledge_search` | `msfs_knowledge_search` | Ricerca read-only con filtri e snippet |
| `knowledge_get` | `msfs_knowledge_get` | Entry completa per `id` (UUID) e revisione |
| `knowledge_info` | `msfs_knowledge_info` | Schema, integrità, conteggi, `guidePath` |
| `knowledge_update` | `msfs_knowledge_update` | Solo proposta ordinaria `pending` |

`knowledge_info` include `guidePath` risolto dalla configurazione installata.

## Plan read-only

- `knowledge_search/get/info` restano disponibili a `Plan`.
- `Plan` non può usare `knowledge_update`:
  - regola runtime `deny` sull'azione `msfs_knowledge_update` aggiunta in
    memoria all'agente standard `plan` tramite `ctx.agent.transform` (nessun
    file o configurazione modificati);
  - hook di permesso nativo che converte in `deny` l'azione per `plan`;
  - guard fail-closed nel tool eseguito prima di `permission.assert` e prima di
    qualsiasi spawn del motore (`E_PLAN_READ_ONLY`).
- Nessuna proposta `pending` può essere creata da `Plan`; lo schema
  `knowledge_update` non è presente nel catalogo Plan nell'ambiente verificato.
- `Build` e agenti custom mantengono il comportamento approvato (proposta
  pending; approvazione sempre CLI TTY V3-2).

## Installer

- `installer.py` aggiunge i file plugin in `<opencode-config>/plugins/msfs-knowledge/`
  e genera `install.json` con `centralDir`, `engineConfig` e `python`.
- Manifest e health includono il componente plugin; `pendingComponents` è vuoto
  a installazione completa.
- Rollback e uninstall rimuovono solo i file plugin gestiti e preservano plugin
  estranei, database e backup; nessuna modifica a `opencode.jsonc` o agenti.

## Consolidamento V3-4 da benchmark

- **Fan-out suggerito:** `docs/AGENTS.block.md` contiene, alla fine del blocco
  gestito, l'esatto paragrafo della variante B del benchmark V3; resta un
  suggerimento con piena autonomia dell'agente. Nessun'altra modifica al
  template. L'installer distribuisce il template in
  `<central>/templates/AGENTS.block.md`; i progetti attivati con il template
  precedente restano disattivabili byte-identici dopo l'aggiornamento centrale
  e possono aggiornare il blocco solo con `project update` esplicito.
- **Contratto `knowledge_get`:** l'input univoco è `id` (UUID), coerente con
  `results[].id` di `knowledge_search`, `entry.id`, il contratto della cache e
  `knowledge get --id`. Il precedente `entryId` è rifiutato; nessuna modifica a
  motore, CLI, schema database o contratto V3-2 delle proposte.

## Verifiche

- Test Python dedicati: `tests/test_v3_4_plugin.py` — **5/5 OK**.
- Test Node: `node --test plugin/msfs-knowledge/tests/runtime.test.mjs` — **8/8 OK**.
- Test V3-3 aggiornati per template e disattivazione con template precedente:
  `tests/test_v3_3_installer.py` — **9/9 OK**;
  `tests/test_v3_3_project.py` — **13/13 OK**; V3-1/V3-2 invariati.
- Verifica end-to-end reale del contratto plugin: `knowledge_search` →
  `results[].id` → `knowledge_get({id})`; rifiuto di `{entryId}`.
- Disattivazione di progetto attivato con template precedente dopo
  aggiornamento del template centrale: riuscita senza `project update` e
  ripristino byte-identico; blocco manomesso resta in conflitto fail-closed.
- Smoke runtime OpenCode 2.6.6 in XDG temporanea:
  - progetto attivato, `Build`: `msfs_knowledge_info` riuscito e
    `msfs_knowledge_update` ha creato una proposta `pending` (`grants=1`,
    `receipts=0`, entry invariata);
  - progetto attivato, `Plan`: `msfs_knowledge_info` riuscito;
    `msfs_knowledge_update` assente dal catalogo e rifiutato; nessuna proposta
    creata (`grants=0`);
  - progetto non attivato: nessun tool `msfs_*` esposto;
  - sandbox con credenziali rimossa dopo la verifica.
- Suite completa Python: **250 test OK**; test Node plugin: **8/8 OK**
  (suite Node completa 33/33 OK). Windows reale resta `UNVERIFIED`.
- Smoke consolidamento OpenCode 2.6.6 in XDG temporanea isolata: schema
  `knowledge_get` esposto con campo richiesto `id`; flusso reale
  `knowledge_search` → `results[].id` → `knowledge_get({id})` completato con
  successo; `write_grants=0`, `receipts=0`, nessuna modifica al progetto.
