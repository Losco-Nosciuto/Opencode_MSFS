# M9.12 — Correzioni mirate deep research, permessi e consolidamento

**Data:** 20 dicembre 2026  
**Stato:** correzioni deterministiche mirate implementate e verificate su Linux con test automatici; **0 nuove invocazioni LLM/benchmark**, E1/D7 non rieseguiti senza autorizzazione esplicita, nessun commit/stage/push/merge/cutover/installazione globale/Browse, cache operativa e baseline invariate, Triage invariato; Windows reale, TUI/Desktop e comportamento agentico reale restano **UNVERIFIED**. **Auditor indipendente: PASS WITH NOTES** (B1/B2 chiusi dopo la prima review); report M9 precedenti preservati.

## 1. Perimetro

Intervento mirato esclusivamente su permessi filesystem degli agenti modificabili, disciplina prompt di Scout/Research/Orchestratore, helper permessi installer e test deterministici. Nessuna modifica all'architettura generale, al motore transazionale, al workflow di ingestione M9.09, al workflow E1, a schema/tooling/CLI/ingest engine, né nuovo agente, tool, livello di coordinamento o sandbox OS; `custom agent/triage-dump.md` resta invariato. Nessuna modifica ai file di configurazione globale o allo stato esterno.

## 2. Permessi filesystem

- **Default-deny esplicito** per `read`, `glob`, `grep`, `external_directory` (`resource: "*"`, `effect: deny`) prima degli allow specifici in tutti i ruoli modificabili (`OpenCode MSFS.md`, `msfs-cache-updater.md`, `MSFS-Cache-Writer-Subagent.md`, `MSFS-Research-SubAgent.md`, `MSFS-Source-Scout.md`, `plan-msfs.md`).
- **Writer**: nessun allow filesystem; solo tool plugin.
- **Updater**: allow solo per i root renderizzati `{{REPO}}`/`{{STAGING}}` (esatti e `root/*`) per le azioni filesystem necessarie, con deny sui pattern di traversal; nessun accesso host/workspace.
- **Orchestrator/Planner**: accesso workspace relativo preservato, con deny assoluti host (`/*`, `?:/*`) e deny di traversal per segmenti; Planner mantiene `edit` sotto `~/.opencode/plan/**` e aggiunge `external_directory` esatto per il root plan.
- **Research/Scout**: `glob` e `grep` sono **final-deny** (rimossi tutti gli allow, inclusi quelli SDK assoluti): in OpenCode 2.6.5 la risorsa permesso di `glob`/`grep` è il pattern di query, non il path target, e i path dentro il workspace non passano da `external_directory`. Restano allow `read` + `external_directory` solo per SDK/docs/samples configurati (root esatto e `root/*`), con isolamento fail-closed sui root configurati.
- **Planner**: allow `read`/`glob`/`grep`/`external_directory` per SDK/docs/samples (root esatto e `root/*`), oltre a `~/.opencode/plan` esatto per `external_directory`.
- **Regole di root esatto**: aggiunti allow per il path root senza `/*` oltre a `root/*` per le azioni autorizzate, dopo i default-deny.
- **Traversal preciso**: sostituiti i deny larghi `*..*` con pattern di segmento `..`, `../*`, `*/../*`, `*/..`, consentendo nomi legittimi come `foo..bar`; restano i deny host assoluti `/*` e `?:/*` dove esiste un allow workspace ampio.
- **Installer `_agent_extra_permission_rules`**: regole Docs/Samples separate renderizzate con separatore della piattaforma target (`/`/`\`), escaping YAML single-quote, root esatto + `root/*`, aggiunte dopo i default-deny (last-match-wins); per Research/Scout aggiunge solo `external_directory`+`read`, per Planner le quattro azioni senza toccare Triage/placeholder esistenti. Docstring documenta la limitazione runtime dei root contenuti nel workspace.

## 3. Verifica runtime (non-LLM)

- Runtime installato: OpenCode V2 **2.6.5**; il binario 2.6.4 non è più presente nel percorso atteso, quindi la parità esatta 2.6.4 resta **UNVERIFIED**.
- Ispezione read-only del sorgente embedded 2.6.5 e probe isolato non-LLM `opencode-cli --standalone debug agents` in XDG temporanea (poi rimossa):
  - regole effettive = default agente (`* allow` + ask `.env`) + regole frontmatter ordinate (+ eventuali regole sessione), **last-match-wins**;
  - wildcard `*`/`?` con conversione regex ancorata, dot-all, gestione trailing ` .*`, normalizzazione `\` → `/`, case-insensitive sugli assoluti drive/UNC per `read`/`edit`/`external_directory`;
  - `read` verifica prima `external_directory` per path esterni al workspace e poi l'azione `read` con path relativo nel workspace o assoluto fuori;
  - `glob`/`grep` verificano `external_directory` sul path target e poi l'azione con risorsa = pattern di query.
- La prima review Auditor aveva rilevato B1 (leak glob/grep workspace in Research/Scout) e B2 (root configurati contenuti nel workspace non autorizzabili da pattern assoluti): entrambi corretti/documentati e riaudit chiusi.

## 4. Prompt: disciplina, riuso e ricevute

- **Scout**: limite concreto se il materiale manca dai root SDK configurati senza cercare installazioni alternative o vagare su directory host; distinzione assenza di evidenza/impossibilità tecnica; sigillatura progressiva di finding verificati prima di esplorazione opzionale lunga o esaurimento step, riservando capacità per `result_submit` (nessun submit obbligatorio a ogni tool call, nessuna promozione automatica da parziale a completo); stop solo con ragione semantica concreta (nuovo fatto/contraddizione/gap/limite), ~3 come calibrazione non tetto rigido; community senza scraping di più motori di ricerca via `webfetch` quando Web Search è disabilitata/indisponibile, fonti ufficiali/forum/URL note, nessun nuovo tentativo su fonte già indisponibile/incompatibile senza condizioni cambiate, indisponibilità onesta e nessuna evidenza inventata; lettura mirata `read` senza `glob`/`grep`; ricevuta finale concisa con `resultRef`, `outcome`, finding count, `flags`, `limits/conflicts`, separata dal contenuto semantico persistito.
- **Research**: riuso diretto dei risultati Scout sigillati con `result_get` ed evidenze/snippet; nuova acquisizione della stessa fonte solo per gap/contraddizioni/limiti reali, mai per ripetere la registrazione; registrazione evidenza solo se utile/riusabile e senza registrazioni tardive non riutilizzate; risultato Scout sigillato mancante controllato una sola volta per `requestRef` con assenza/limiti dichiarati e nessun polling/loop; stessa disciplina community; lettura mirata `read` senza `glob`/`grep`; ricevuta concisa dopo la sigillatura/registrazione senza duplicare il report completo (artifact autoritativo, Orchestratore preserva la risposta finale completa); per `incomplete` interim continua solo per un gap semantico concreto.
- **Orchestrator**: quando il consolidamento semantico è delegato a `MSFS-Research-SubAgent`, riceve prevalentemente ref Scout e riepiloghi operativi concisi (`outcome`/counts/limits), senza pre-lettura di envelope completi né ritrasferimento di risultati che Research consoliderà; `result_get(full=true)` solo per risposta finale, recupero/interruzione o gap concreto; niente riletture ridondanti riassunto+full, lookup ripetuti sullo stesso `requestRef` mancante o follow-up senza informazioni nuove; risposta finale utente completa con finding sostanziali, citazioni, distinzioni 2020/2024 e limiti; prompt a **15.999 byte**, sotto il test esistente `<16.000` (margine di 1 byte annotato).

## 5. Verifica deterministica

- Nuovo `tests/test_m9_12_deep_research_corrections.py` (8 test): ordine default-deny, precedenza runtime/matching/risoluzione con root esterni vs contenuti nel workspace, ruoli/path/spazi/Unicode/apostrofo/separatori cross-platform, root esatti/traversal/`foo..bar`, extras installer e health, disciplina prompt, risposta finale completa, preservazione agenti/tool/M9.09/Triage/cache.
- Suite completa: `python3 -B -m unittest discover -s tests -p 'test_*.py'` → **175 test Python OK**; `node --test plugin/msfs-cache/tests/runtime.test.mjs` → **11 pass, 0 fail**.
- Auditor indipendente: **PASS WITH NOTES**; B1/B2 chiusi con test/evidenze.
- Invarianti: Triage `eaac2d06…`; cache operativa e baseline SHA-256 `9e86abc1…`, git blob operativo `55455c41…` invariate; nessuna modifica a ingest/schema/tooling/CLI.

## 6. Limiti e residui UNVERIFIED

- Parità esatta OpenCode V2 2.6.4 **UNVERIFIED** (verifica su runtime installato 2.6.5).
- Root SDK/Docs/Samples o REPO/STAGING **contenuti nel workspace** restano fail-closed per i ruoli default-deny perché il runtime restituisce risorse workspace-relative che non corrispondono ai pattern assoluti; i root configurati esterni funzionano. Limite runtime documentato.
- Escape residuo da risoluzione lessicale/symlink nel perimetro approvato senza sandbox OS.
- Gap cross-component preesistente dei risultati Research parziali (nessun marcatore esplicito di parzialità per `research-result`; l'ingest riconosce `scout-result` `incomplete`/`partialResultRefs` espliciti), fuori scope e non modificato.
- Rifiuto dei pattern `glob`/`grep` relativi nell'Updater: impatto basso, nessun flusso previsto.
- Margine di 1 byte del prompt Orchestrator sotto `<16.000`.
- Effetti reali su Windows, TUI/Desktop, comportamento agentico e prestazioni **UNVERIFIED**; nessun risparmio prestazionale dichiarato.

## 7. Piano minimo di re-test (non eseguito; solo dopo autorizzazione esplicita del Product Owner)

1. **D7 mirato per primo** in sandbox standard isolata: verificare nessuna scoperta host SDK, limite concreto su root configurati assenti, sigillatura progressiva, nessuno scraping multi-motore/tentativi ripetuti su fonti indisponibili, riuso ref senza riletture ridondanti, ricevute concise e risposta finale completa entro il timeout invariato.
2. **Eventuale regressione E1 minima** solo se esplicitamente autorizzata, data la modifica a permessi/prompt; nessuna invocazione LLM/benchmark eseguita in M9.12, nessun aumento timeout o riduzione completezza, nessuna promessa di risparmio prima di misure.

## 8. File modificati

- `custom agent/OpenCode MSFS.md`
- `custom agent/msfs-cache-updater.md`
- `custom agent/MSFS-Cache-Writer-Subagent.md`
- `custom agent/MSFS-Research-SubAgent.md`
- `custom agent/MSFS-Source-Scout.md`
- `custom agent/plan-msfs.md`
- `msfs_engine/installer.py`
- `tests/test_m9_12_deep_research_corrections.py`
- `docs/M9_12_DEEP_RESEARCH_CORRECTIONS.md` (questo report)
- `docs/ROADMAP.md` (paragrafo di stato M9.12)

Report M9 precedenti e `docs/BENCHMARK.md` preservati senza modifiche; nessun commit/staging.
