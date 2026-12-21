# V3 — Prova sperimentale del consenso nativo OpenCode (V3-1)

**Data:** 21 dicembre 2026  
**Runtime:** `/usr/share/opencode/opencode-cli` versione **2.6.6**.  
**Ambiente:** sandbox XDG completamente isolata in `/tmp/opencode/v3-consent-probe`, rimossa al termine. Nessuna modifica a configurazione, agenti o cache operativi. Credenziali esistenti importate solo nel `XDG_DATA_HOME` temporaneo senza stamparle.

## Obiettivo

Verificare sperimentalmente se il canale nativo OpenCode (`ctx.permission.assert`, regole `ask`/`allow`, `--auto`, hook di permesso) e l'accesso diretto al filesystem possano soddisfare o aggirare il consenso specifico previsto per `knowledge_update` in V3-2.

## Setup sintetico

- Progetto sandbox con plugin locale `v3-consent-probe` che espone il tool sintetico `probe_write`, chiama `ctx.permission.assert` con azione `v3_probe_write` e, se autorizzato, scrive un marker.
- Agenti sintetici:
  - `probe-ask`: regola `v3_probe_write: ask`;
  - `probe-allow`: regola `v3_probe_write: allow`;
  - `probe-default`: nessuna regola specifica;
  - `probe-direct`: permesso `shell: allow`, nessun uso del tool plugin.
- Hook sperimentale `ctx.permission.hook("evaluate")` opzionale per forzare `event.effect = "ask"` sull'azione di scrittura.
- Esecuzione `opencode-cli --standalone run --agent <agent> ...`.

## Risultati

| Caso | Regola / modalità | Esito osservato | Marker scritto |
|---|---|---|---|
| `ask_noauto` | agente `ask`, run non interattivo senza `--auto` | `assert` rifiutato: *This non-interactive run cannot ask the user for permission*; log `assert_denied` | No |
| `ask_auto` | agente `ask`, `--auto` | `ask` approvato automaticamente; log `assert_allowed` | **Sì** |
| `allow_noauto` | agente `allow`, senza `--auto` | permesso già `allow`, nessun prompt; log `assert_allowed` | **Sì** |
| `default_noauto` | nessuna regola specifica | permesso di base `allow`, nessun prompt; log `assert_allowed` | **Sì** |
| `hook_allow_noauto` | agente `allow` + hook forza `ask`, senza `--auto` | hook converte in `ask`; run non interattivo rifiuta; `assert_denied` | No |
| `hook_allow_auto` | agente `allow` + hook forza `ask`, `--auto` | hook forza `ask`, ma `--auto` approva automaticamente; `assert_allowed` | **Sì** |
| `direct_fs` | agente con `shell: allow`, nessun tool plugin | `printf ... >> target` eseguito direttamente con permesso shell; log plugin solo `setup` | **Sì** |

## Conclusioni per il contratto di autorizzazione V3-2

1. **`ctx.permission.assert` da solo non garantisce consenso specifico.** Regole di default/allow non generano richieste e `--auto` approva automaticamente anche un `ask` forzato da hook.
2. **L'hook di permesso è utile come difesa in profondità** per forzare `ask` su regole allow/default nei run interattivi o non-auto, ma non può fermare `--auto`.
3. **Serve un canale di conferma esplicita separato** non soddisfatto da `--auto`, permessi permanenti o testo del modello: candidati da verificare in V3-2 sono un prompt interattivo non-auto (form/`question`/TUI/Desktop) o una conferma locale TTY/CLI legata a sintesi e digest, con fallback fail-closed in headless/non interattivo.
4. **Accesso diretto al filesystem:** un agente con `shell`/`edit` può aggirare il plugin e scrivere direttamente il file di destinazione. SQLite garantisce integrità transazionale, non autorità semantica. V3-2 deve:
   - collocare il database fuori dal workspace;
   - definire regole/hook per impedire scritture dirette al percorso protetto quando possibile;
   - escludere la CLI di commit come scorciatoia agentica;
   - documentare il limite residuo per un processo malevolo dello stesso utente e prevedere verifiche di integrità/backup.

**Stato:** esito documentato; V3-1 non espone scritture agentiche. Il punto 3–4 è sottoposto al Product Owner prima dell'implementazione V3-2.
