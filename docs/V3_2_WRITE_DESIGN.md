# V3-2 — Scrittura transazionale e approvazione amministrativa

**Stato:** implementato, verificato e approvato dal Product Owner — 21 dicembre 2026.  
**Gate multipiattaforma:** Windows reale `UNVERIFIED`.

## Decisioni recepite

- Separazione netta tra proposta agentica e approvazione amministrativa.
- L'approvazione è indipendente da `--auto` e dai permessi permanenti di OpenCode.
- Canale amministrativo separato in V3-2; integrazione nativa OpenCode da valutare in V3-4.
- Nessun nuovo agente custom e nessun quinto tool.
- Modello di rischio locale, senza chiavi, firme, keyring, daemon o sandbox OS.

## Flusso

1. `submit_proposal` valida forma, contratto semantico, riferimenti e `expectedRevision`
   contro lo stato corrente, senza modificare entry, FTS o Edition Trail.
2. La proposta viene salvata in `write_grants` con stato `pending`, payload canonico,
   digest, riepilogo, `idempotency_key` e scadenza.
3. L'utente esamina la proposta con `proposals`/`review` e decide con
   `approve`/`deny` in un terminale interattivo.
4. `approve` acquisisce `BEGIN IMMEDIATE`, ricontrolla stato, digest, scadenza,
   revisioni e contratto, crea il backup dello stato committato precedente,
   applica le mutazioni, aggiorna FTS, aggiunge la riga Edition Trail, inserisce
   la ricevuta e consuma il grant nella stessa transazione.
5. Qualsiasi errore annulla tutto; SQLite gestisce recovery e atomicità.

## TTY come protezione operativa

Il requisito TTY è una barriera operativa contro invocazioni accidentali o
automatiche, non una prova dell'origine umana dell'approvazione. `approve` e
`deny` rifiutano stdin non interattivo, pipe e `/dev/null`; la frase di conferma
è legata al digest. Non esistono `--auto`, `--yes` o variabili d'ambiente che
sostituiscano la conferma.

Limite dichiarato: un processo dello stesso utente che alloca un PTY o accede
direttamente al filesystem/DB può superare la barriera. `decisionChannel` è un
metadato di audit, non un'attestazione di identità.

## Idempotenza uniforme

- Prima approvazione di una proposta `pending`: applica e restituisce la ricevuta
  con `replayed: false`.
- Approvazioni ripetute o concorrenti della stessa proposta già `consumed`:
  restituiscono la stessa ricevuta con `replayed: true`, exit 0, nessuna nuova
  mutazione e nessun nuovo backup.
- `deny` ripetuto su proposta `revoked`: replay idempotente.
- `approve` su `revoked`: `E_PROPOSAL_NOT_PENDING`; su `expired`:
  `E_PROPOSAL_EXPIRED`; su proposta inesistente: `E_PROPOSAL_NOT_FOUND`.
- Stesso `idempotencyKey` con payload identico: restituisce la proposta esistente;
  con payload diverso: `E_IDEMPOTENCY_CONFLICT`.

## Backup pre-scrittura

Il backup viene creato **dopo** l'acquisizione di `BEGIN IMMEDIATE` e prima di
qualsiasi mutazione, tramite una connessione di lettura separata. Poiché il lock
di scrittura SQLite è detenuto, nessun altro scrittore può interporsi: il backup
rappresenta esattamente l'ultimo stato committato precedente alla transazione.

- Concorrenza sulla stessa proposta: un solo commit e un solo backup; i replay
  non creano backup.
- Concorrenza su proposte diverse: i commit sono serializzati; il backup della
  seconda contiene il commit della prima.
- Backup fallito: rollback, nessuna mutazione.
- Rollback/crash dopo il backup: può restare un backup valido non referenziato.
- Il ripristino è un comando amministrativo manuale con conferma TTY; può
  scartare commit successivi e non è automatico.
- Directory predefinita dei backup: `<database>.backups/`.

## Operazioni

Ordinarie (proposta):

- `entry.insert` in categoria esistente; UUIDv5 generato dal titolo.
- `entry.update` con `expectedRevision`; solo campi semantici mutabili
  (`claim`, `status`, `statusValues`, `confidence`, `sources`, `user`, `updated`,
  `resolved`, `related`, `supersedes`, `tags`, `_notes`); identità, titolo,
  `kind`, `added` e campi non nominati preservati.

Strutturali (solo proposta/cli amministrativa, mai tool agentico):

- `category.add`, `category.rename`, `category.reorder`
- `entry.retitle` con preservazione UUID e aggiornamento dei titoli derivati
- `entry.merge` con inserimento della nuova entry e conservazione delle vecchie

## CLI amministrativa

Comandi V3-2 (sviluppo: `python -m msfs_engine.v3 knowledge ...`):

- `submit --db PATH --file PATH|- [--ttl-seconds N]`
- `proposals --db PATH [--status ...]`
- `review --db PATH --id PROPOSAL_ID`
- `approve --db PATH --id PROPOSAL_ID` — TTY + frase `APPROVE <digest[:12]>`
- `deny --db PATH --id PROPOSAL_ID [--reason TEXT]` — TTY + `DENY`
- `receipt --db PATH --proposal ID | --receipt ID`
- `backup --db PATH [--output PATH]`
- `restore --db PATH --backup PATH` — TTY + `RESTORE <nome-backup>`

Nessun comando di approvazione è esposto a plugin, tool o agenti. Il futuro
`knowledge_update` di V3-4 potrà solo chiamare la sottomissione proposta.

## File

- `msfs_engine/v3/write.py` — proposta, validazione, simulazione, persistenza,
  approvazione/rifiuto, ricevute, backup pre-scrittura.
- `msfs_engine/v3/cli.py` — comandi amministrativi e canale TTY.
- `tests/test_v3_2_write.py` — 16 test dedicati.

## Verifiche

- 16/16 test V3-2 OK: submit senza mutazioni, idempotenza submit, validazione
  negativa, approvazione insert/update, replay sequenziale/concorrente, TTY
  non interattivo, PTY positivo, deny/scadenza/tamper, conflitti entry,
  batch atomico, backup esatto sotto concorrenza, fallimento backup, operazioni
  strutturali, CLI submit/review/proposals/receipt/backup/restore guard.
- Suite completa Python: **verde** (223 test al momento della verifica).
- Cache operativa, agenti, configurazioni globali e plugin V2 invariati.
- Windows reale: `UNVERIFIED`, gate multipiattaforma ancora aperto.
