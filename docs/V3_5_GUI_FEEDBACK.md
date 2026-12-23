# V3-5 — Feedback GUI minimale per `msfs-knowledge`

**Stato:** implementato, collaudo manuale Desktop PASS e accettazione Product Owner — 22 dicembre 2026; pronto per commit locale, nessun push/merge. Windows reale `UNVERIFIED`.
**Base:** V3-4 consolidata. Branch MCP preservato e non modificato.
**Versione plugin corrente:** `3.6.1` (V3-5 + V3-5.1 IT/EN; 3.5.2 è il consolidamento distributivo senza modifiche funzionali). L’accettazione manuale sotto riportata è stata eseguita sulla 3.5.1.


## V3-5.1 — Localizzazione GUI IT/EN (bloccante per il rilascio)

**Collocazione roadmap:** subito dopo V3-5 e prima del collaudo manuale/accettazione
finale (gate di rilascio). Non è una funzionalità successiva: V3-5 non è
rilasciabile senza catalogo inglese e fallback inglese.

Requisiti recepiti:

- lingue supportate: inglese e italiano;
- inglese come fallback predefinito (catalogo `gui/locales/en.json`);
- selezione automatica dalla lingua di OpenCode tramite servizio nativo `I18n`,
  senza selettore separato;
- traduzione di etichette, stati, conferme, errori e anteprime tramite cataloghi;
- metadati statici del manifest in inglese, unica lingua supportata da
  `plugin.toml`;
- nessuna stringa UI hardcoded in `gui/init.js`.

## Perimetro

Aggiunge esclusivamente una componente GUI Desktop accessoria e un contratto RPC
minimo per stato e azioni del progetto. Non modifica motore, quattro tool,
Knowledge Cache, autorizzazioni o agenti. Nessuna TUI, dashboard, pagina
amministrativa o notifica.

File nuovi/modificati:

- `plugin/msfs-knowledge/rpc.ts`: contratto RPC `msfs` (`status`, `preview`, `apply`).
- `plugin/msfs-knowledge/runtime.mjs`: stato effettivo, guardia fail-closed per
  invocazione tool, anteprima/applicazione con precondizioni e serializzazione.
- `plugin/msfs-knowledge/index.ts`: registrazione RPC prima del gate di
  attivazione; guardia di attivazione passata ai tool.
- `plugin/msfs-knowledge/gui/{plugin.toml,init.js,icons/*.svg,locales/{it,en}.json}`:
  titlebar, popover nativo, conferme, i18n nativo IT/EN con fallback EN,
  metadati nativi sperimentali (contratto 1.22).
- `msfs_engine/v3/installer.py`: inclusione dei nuovi file nel componente plugin
  esistente; nessuna modifica alla logica transazionale o di backup.
- `tests/test_v3_5_gui.py`, test Node estesi.

## Stato effettivo

Lo stato non deriva dal marker né dal lifecycle GUI. Il server plugin legge lo
stato autorevole del progetto tramite il motore e lo confronta con il registro
effettivo dei tool:

- **verde:** progetto attivo, istruzioni correnti, runtime verificato con
  `knowledge info` read-only e tool registrati;
- **rosso:** progetto inattivo, nessun tool residuo e runtime disponibile;
- **giallo:** conflitto marker/istruzioni, template obsoleto, runtime non
  disponibile, disallineamento tra attivazione e registro tool, RPC non
  verificabile. Include sempre il caso di tool residui dopo disattivazione.

Dopo attivazione/disattivazione il tool registry cambia solo con la ricarica:
fino ad allora lo stato è giallo con `reloadRequired: true`.

## RPC e sicurezza

- `status` è disponibile anche con progetto non attivato: la registrazione RPC
  avviene prima del gate di attivazione e non registra tool né risolve il runtime
  durante il setup. Se il runtime manca, risponde giallo.
- `preview` esegue `dry-run` del motore e calcola una precondizione SHA-256 su
  marker, `AGENTS.md`, `CLAUDE.md`, configurazione e template.
- `apply` rivalida sotto coda per progetto la precondizione, riesegue il dry-run
  e applica con le funzioni esistenti. Modifiche concorrenti via CLI o GUI
  invalidano la precondizione (`E_PLUGIN_PRECONDITION_STALE`); una modifica
  concorrente durante l'applicazione viene riconciliata e segnalata.
- Ogni nuova invocazione dei quattro tool esegue prima la guardia autorevole
  `E_PROJECT_NOT_ACTIVE`; un tool residuo dopo disattivazione viene rifiutato
  prima di `permission.assert` e di qualsiasi processo del motore.
- Backup, conflitti e preservazione restano quelli dell'installer/motore.

## UI Desktop

- Pillola titlebar “OpenCode MSFS” con icona distinta per stato e `title`
  accessibile testuale; nessun colore letterale non supportato.
- Nascosta in assenza di progetto corrente.
- Popover nativo al clic con sfondo pieno `bg-base` (nessuna trasparenza
  sotto il 75%), badge semantico, messaggio, anteprima e azioni
  Attiva/Disattiva, oltre a Ricarica quando necessaria.
- Conferma nativa obbligatoria prima delle mutazioni; errori inline, nessun toast.
- Ricarica tramite endpoint pubblico `POST /api/location/reload` con capability
  `server-write` e conferma che avvisa degli effetti sulle altre sessioni.
- Manifest GUI: nome “OpenCode MSFS”, versione 3.5.1, descrizione inglese; la
  riga nativa nelle impostazioni Estensioni mostra il lifecycle GUI, non lo
  stato progetto. Tutte le stringhe dell'interfaccia passano da `I18n.T` e
  cataloghi IT/EN.

## Verifiche

### Deterministiche / repository

- Node: `node --test plugin/msfs-knowledge/tests/runtime.test.mjs` — 12/12 OK,
  inclusi precedenza stati, guardia fail-closed, precondizione stale.
- Python: suite completa con `HOME` e XDG temporanei — **252 OK, 1 skipped**.
- Node: suite completa `msfs-cache` + `msfs-knowledge` — **37/37 OK**.
- `test_v3_5_gui` verifica packaging, manifest, assenza di pagine/notifiche,
  stato reale via motore, rifiuto di **tutti e quattro** i tool residui dopo
  disattivazione CLI (prima di permesso e runner) e precondizione stale dopo
  attivazione CLI concorrente.

### Server OpenCode 2.6.6 reale, ambiente isolato

Osservato su istanza `opencode-cli serve` con XDG temporanea:

- progetto inattivo: RPC `msfs.status` disponibile → `red/INACTIVE`, nessun tool;
- `preview` → `apply` attivazione: `yellow/RELOAD_REQUIRED`;
- secondo `apply` con stessa precondizione: rifiutato stale;
- `POST /api/location/reload` → `green/ACTIVE`, `toolsRegistered: true`;
- `preview` → `apply` disattivazione: `yellow/RELOAD_REQUIRED` con tool residui;
- seconda ricarica → `red/INACTIVE`, `toolsRegistered: false`.

Verifica multi-sessione/multi-location su server reale isolato: due location
caricate con una sessione ciascuna; create richieste pendenti (form su entrambe,
permesso `ask` su una). Dopo `location.reload`: entrambe le sessioni preservate,
tutte le richieste pendenti rimosse, location nuovamente interrogabili. Le
sessioni erano inattive (nessun modello): la prosecuzione al confine di step
resta il comportamento documentato dal contratto, non osservato con un run LLM.

### Desktop reale (OpenCode 2.6.6)

- Smoke con HOME/XDG isolati e `--plugin-dir` sulla copia installata: plugin GUI
  caricato senza approvazione globale; osservati pillola titlebar e popover con
  stato rosso “Disattivato”, messaggio “Progetto non attivato” e pulsante
  “Attiva progetto”.
- Il dialog nativo di fiducia ha mostrato nome “OpenCode MSFS”, versione 3.5.1,
  descrizione e capability `server-write`/`server-rpc`.
- **Collaudo manuale Product Owner: PASS** su OpenCode Desktop 2.6.6 in
  installazione operativa `3.5.1`: indicatore titlebar, popover, attivazione e
  disattivazione progetto sul progetto corrente, ricarica, metadati nativi e
  localizzazione IT/EN. PASS registrato il 22 dicembre 2026.
- Verifica manuale del progetto multi-location: corretta la chiamata RPC
  affinché `status`/`preview`/`apply` passino `{ directory: route.directory }`
  e operino sul progetto della sessione, non sulla location predefinita.

## Limiti residui

- GUI API sperimentale (contratto 1.22): può cambiare tra release; eventuali
  errori GUI non coinvolgono il server plugin.
- `location.reload` ricostruisce tutte le location e annulla permessi/form
  pendenti; azione sempre esplicita e confermata.
- La titlebar rappresenta la location/progetto della finestra; con più finestre
  concorrenti resta necessaria verifica manuale dedicata.
- Colori pieni solo nel popover; titlebar usa icona + testo come approvato.
- Windows reale e TUI restano fuori perimetro/UNVERIFIED.

## Procedura semplice di collaudo manuale Desktop

Ambiente isolato, senza modificare l'installazione operativa:

```bash
REPO="$HOME/Documenti/programming_linux/Opencode_MSFS/architecture-v3"
ROOT=/tmp/opencode/v35-manual
rm -rf "$ROOT"
mkdir -p "$ROOT/home/.local/share" "$ROOT/config" "$ROOT/data" "$ROOT/state" "$ROOT/cache"
ln -s "$HOME/.local/share/rune-opencode.stable" "$ROOT/home/.local/share/rune-opencode.stable"

PYTHONPATH="$REPO" python3 -B - "$REPO" "$ROOT/config/opencode" <<'PY'
import sys
from pathlib import Path
from msfs_engine.v3 import installer
installer.install(opencode_config_dir=Path(sys.argv[2]), source_root=Path(sys.argv[1]))
PY

CLI=$(find "$HOME/.local/share/rune-opencode.stable/cli" -name opencode-cli | sort | tail -1)
ROOT="$ROOT" HOME="$ROOT/home" XDG_CONFIG_HOME="$ROOT/config" XDG_DATA_HOME="$ROOT/data" \
  XDG_STATE_HOME="$ROOT/state" XDG_CACHE_HOME="$ROOT/cache" "$CLI" service set port 49375

ROOT="$ROOT" HOME="$ROOT/home" XDG_CONFIG_HOME="$ROOT/config" XDG_DATA_HOME="$ROOT/data" \
  XDG_STATE_HOME="$ROOT/state" XDG_CACHE_HOME="$ROOT/cache" \
  /usr/bin/opencode
```

Checklist:

1. Al primo avvio approvare il plugin quando richiesto e aprire
   Impostazioni › Estensioni › Plugin: verificare OpenCode MSFS 3.6.1 e descrizione.
2. Nel progetto isolato non attivato: pillola titlebar presente; al clic popover
   rosso “Disattivato”, pulsante “Attiva progetto”.
3. Attivare: conferma con anteprima; stato giallo e pulsante “Ricarica”;
   confermare la ricarica; stato verde.
4. Disattivare: conferma; stato giallo con tool residui; ricaricare; stato rosso.
5. Schermata senza progetto corrente: indicatore nascosto.
6. Chiudere l'app; eliminare `$ROOT` al termine.
