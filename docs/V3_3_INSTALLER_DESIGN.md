# V3-3 — Installer globale e attivazione per progetto

**Stato:** implementato, verificato e approvato dal Product Owner — 21 dicembre 2026.  
**Gate multipiattaforma:** Windows reale `UNVERIFIED`.

## Perimetro

V3-3 installa globalmente motore, runtime, configurazione, guida, template,
launcher e database iniziale, e attiva/disattiva l'esperienza MSFS in un
progetto tramite marker e blocco gestito. **Non installa plugin, non registra
tool e non modifica agenti o configurazioni OpenCode**: plugin e quattro tool
restano V3-4.

## Layout globale

```text
<opencode-config>/msfs-knowledge/
  engine.json
  installation.json
  install-backups/
  runtime/                  copia gestita di msfs_engine + guida di validazione
  docs/KNOWLEDGE_GUIDE.md
  templates/AGENTS.block.md
  bin/msfs-engine           launcher POSIX
  bin/msfs-engine.py        launcher Python portabile
  bin/msfs-engine.cmd       launcher Windows
  user/knowledge.sqlite
  user/backups/
```

`engine.json` contiene percorsi relativi alla directory centrale. Il database
viene creato dalla cache baseline solo se assente; un DB esistente non viene
mai sovrascritto. Nessuna migrazione V2 automatica.

## Launcher `msfs-engine`

- Percorso canonico: `<central>/bin/msfs-engine` (POSIX) o
  `<central>\bin\msfs-engine.cmd` (Windows).
- L'installer **non modifica il PATH** né profili shell: comunica il percorso
  esatto; l'utente può aggiungere `<central>/bin` al PATH manualmente.
- Il launcher calcola la directory centrale dalla propria posizione, imposta
  `MSFS_ENGINE_CONFIG` e avvia il runtime installato con `python -I`.
- `bin/msfs-engine.py` inserisce `<central>/runtime` in testa a `sys.path`:
  eventuali copie di `msfs_engine` nella directory di lavoro o in PYTHONPATH
  non vengono usate.
- Funziona dopo spostamento/rimozione del checkout sorgente e da qualsiasi cwd.

## Attivazione progetto

File scritti (portabili, senza percorsi macchina):

- `.opencode/msfs-knowledge.json`;
- blocco delimitato `<!-- msfs-knowledge:begin v1 -->` … `<!-- msfs-knowledge:end -->`
  nel file di istruzioni effettivo.

Scelta del file effettivo:

- `AGENTS.md` se esiste;
- altrimenti `CLAUDE.md` se esiste (fallback nativo OpenCode, senza creare
  `AGENTS.md` che lo oscurerebbe);
- altrimenti crea `AGENTS.md`.

Se esistono entrambi, modifica solo `AGENTS.md`, lascia `CLAUDE.md` intatto e
lo segnala. File annidati `AGENTS.md`/`CLAUDE.md` vengono scansionati e
segnalati, mai modificati; marker duplicati o token prodotto non marcati
producono conflitto fail-closed. I token rilevati sono stretti:
`msfs-knowledge`, `KNOWLEDGE_GUIDE.md`, `msfs_engine`, `msfs-engine`.

### Reversibilità byte-identica

Il marker registra metadati portabili:

```json
{
  "schemaVersion": 1,
  "product": "OpenCode MSFS",
  "activationId": "act_<id>",
  "instructionsFile": "AGENTS.md",
  "instructionsFileCreated": true,
  "opencodeDirectoryCreated": true,
  "blockLeadingNewlines": 0,
  "templateSha256": "<sha256>"
}
```

L'attivazione appende il blocco preservando BOM, CRLF/LF e newline finale.
`blockLeadingNewlines` permette alla deattivazione di rimuovere esattamente il
separatore inserito:

- file esistente senza newline finale → 2 newline inserite e rimosse, byte
  originali ripristinati;
- file esistente con newline finale → 1 newline;
- file esistente vuoto → 0 newline, file preservato vuoto;
- file creato da zero → rimozione del file.

Deattivazione deterministica: non consulta backup globali; rimuove blocco e
separatore solo se il blocco corrisponde a un template noto e non è stato
modificato. In caso di modifiche esterne al blocco preserva tutto il resto.
Blocco modificato/malformato/marcatori duplicati → conflitto senza scritture.

### Nessun metadato Git

Nessuna distinzione `--local`/`--shared`, nessuna modifica a `.git/`
(incluso `.git/info/exclude`), nessun comando Git di stage/commit/checkout.
L'installer elenca i file creati/modificati; l'utente decide se committarli.

### Backup progetto e checkout distinti

- Backup globali sotto `install-backups/project-*` con `projectRoot` canonico.
- La deattivazione non usa mai backup; marker condivisi o clonati non possono
  ripristinare byte di un altro checkout.
- `project restore --backup PATH` è esplicito e verifica che `projectRoot` del
  backup coincida con la root canonica corrente; altrimenti
  `E_BACKUP_PROJECT_MISMATCH`.
- Worktree distinti restano separati per percorso.

## Comandi

```text
msfs-engine install [--dry-run] [--yes] [--opencode-config-dir PATH]
msfs-engine install-health [--opencode-config-dir PATH]
msfs-engine rollback [--backup-id ID]
msfs-engine uninstall [--dry-run] [--yes] [--purge-data]
msfs-engine project status [PATH]
msfs-engine project activate [PATH] [--dry-run] [--yes]
msfs-engine project update [PATH] [--dry-run] [--yes]
msfs-engine project deactivate [PATH] [--dry-run] [--yes]
msfs-engine project restore [PATH] --backup PATH [--dry-run] [--yes]
```

Su TTY le operazioni mostrano l'anteprima e chiedono conferma; in non-TTY
richiedono `--yes`. `--dry-run` non scrive nulla.

## Sicurezza e limiti

- `install-backups` transazionali per install/upgrade; installazioni interrotte
  recuperate al run successivo.
- Rollback installazione e uninstall preservano database e backup utente;
  `uninstall --purge-data` è esplicito.
- `install-health` verifica manifest, hash, runtime, launcher, config e DB.
- Componente plugin segnalato come pending; nessuna directory
  `plugins/msfs-knowledge`, nessuna modifica a `opencode.jsonc` o agenti.
- Test Linux: `test_v3_3_installer.py` 8/8, `test_v3_3_project.py` 10/10;
  suite completa **241 test Python OK**.
- Verifica Windows reale: `UNVERIFIED`; gate multipiattaforma aperto.
