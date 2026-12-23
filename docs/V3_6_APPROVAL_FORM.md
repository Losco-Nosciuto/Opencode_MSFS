# V3.6 — Native Form approval channel

**Status:** implemented locally, awaiting Product Owner acceptance. Windows Desktop `UNVERIFIED`.

## Scope

V3.6 adds a deterministic native OpenCode Form channel for approving ordinary `knowledge_update` proposals. The four agent tools are unchanged; no fifth tool, no new agent, no custom dialog and no external authentication are introduced. The interactive terminal (`knowledge approve` / `deny`) remains the administrative fallback.

## Flow

1. `knowledge_update` stages a pending proposal, correlated server-side with proposal ID, digest, OpenCode session and project.
2. The Desktop plugin polls the internal RPC control plane for pending proposals of the current session. No panel or terminal must be opened manually.
3. Exactly one native Form is created in the originating session. The single field has three selectable options plus the native free-text input:
   - Approve the whole batch
   - Decide by single entry
   - Deny
   - free text = Open Question, never an approval.
4. Option values are opaque, session-specific HMAC identifiers derived from a random nonce; labels/descriptions are localized IT/EN. Labels and short strings typed as free text do not match and become Open Question.
5. A trusted Desktop flow reads the Form state and sends the answer to the internal RPC; the engine verifies approval session, proposal, digest, nonce, form, expiry and state before any mutation.

## State machine and integrity

Approval sessions and per-operation decisions are persisted in SQLite (migration 2, additive). States: `awaiting_form`, `awaiting_decision`, `selecting`, `clarification`, `applied`, `denied`, `cancelled`, `expired`, `invalidated`, `superseded`.

- Whole approval, selective approval and original-proposal consumption occur in one SQLite transaction with pre-write backup, validation, receipt and Edition Trail.
- Selective approval collects all operation decisions before mutation, preserves original order, validates the derived sub-batch via V3-2 simulation and rejects unsatisfied dependencies (`E_APPROVAL_DEPENDENCY_UNSATISFIED`) without implicitly approving other entries.
- Reload invalidates the in-memory Form; late answers are rejected. Native Form API has no TTL; the engine enforces `expiresAt`.
- Duplicate replies hit `FormAlreadySettled`; stale or conflicting engine decisions are rejected. TTY and Form cannot apply the same proposal twice.

## Local security model

OpenCode MSFS is **not an OS security boundary**. A same-user process with shell, filesystem and local credentials can call the public Form API and reply; a same-user process can also automate a pseudo-terminal for the TTY channel. The Form API has a lower operational barrier than TTY but is accepted by the Product Owner for normal use. The model must never receive an apply tool; Form answers are not proof of human identity. The extreme case of manually typing the exact opaque session-bound option value is indistinguishable at Form level and falls under this accepted same-user boundary.

## Unchanged

- V3-2 transaction guarantees: digest, revision checks, pre-write backup, receipts, Edition Trail, idempotent replay.
- Four tools, Knowledge Cache format, installer, agents, permissions, GUI titlebar and IT/EN localization.
- TTY commands remain available and unchanged.

## Procedura di collaudo manuale Desktop (Product Owner)

Ambiente isolato, nessun contatto con l'installazione operativa:

1. Installare la build V3.6 in una config temporanea e avviare OpenCode Desktop con HOME/XDG isolati e `--plugin-dir <config>/plugins/msfs-knowledge`; approvare il plugin se richiesto.
2. Aprire un progetto temporaneo attivato e creare una nuova sessione dalla UI.
3. Chiedere all'agente di usare `knowledge_update` con una proposta sintetica (`entry.insert` su titolo riconoscibile). Verificare che la Form compaia automaticamente nella stessa conversazione, senza pannelli o terminali.
4. Esaminare titolo, descrizione, opzioni e riepilogo; verificare che prima della risposta `knowledge info` / `knowledge proposals` mostrino ancora 65 entry e proposta `pending`.
5. Provare in sequenza su proposte sintetiche separate:
   - **Approve the whole batch**: ricevuta, backup, `appliedBatchDigest`, Edition Trail +1, proposta `consumed`;
   - **Decide by single entry**: approvare/rifiutare singole operazioni, verificare raccolta completa prima della mutazione e rifiuto dipendenze mancanti;
   - **Deny**: proposta `revoked`, cache invariata;
   - **Open Question**: testo libero, nessuna mutazione, conversazione proseguita con il testo dell'utente;
   - testo libero uguale a `approve_all`, `deny` o alla label: deve restare Open Question.
6. Verificare annullamento, reload (`FormNotFound` → invalidazione, proposta ancora pending), risposta duplicata (`FormAlreadySettled`) e scadenza.
7. Aprire una seconda sessione/progetto: verificare che la Form compaia solo nella sessione originaria e non venga duplicata.
8. Eseguire un'approvazione da TTY (`knowledge approve`) sulla stessa proposta: deve funzionare come prima; una risposta Form successiva non deve applicare due volte.

### Aggiornamento 3.5.1 → 3.6.0 e rollback

1. Backup installazione e DB prima dell'aggiornamento (`install` crea il backup dei file gestiti; la prima apertura del DB V3.5.1 crea `<db>.pre-migration-v2.bak`).
2. Eseguire `install --dry-run`, poi `install --yes` e `install-health`.
3. Aprire il DB: la migrazione 2 è additiva e idempotente; `knowledge validate` deve restare `ok`.
4. Per rollback a 3.5.1: eseguire `rollback` dell'installer **e** ripristinare il DB dal backup `.pre-migration-v2.bak` (o da backup esplicito pre-aggiornamento). Il codice 3.5.1 non apre uno schema 2 (`E_KNOWLEDGE_SCHEMA_NEWER`); il solo rollback dei file non è sufficiente.


## V3.6.1 — Automatic engine outcome in the conversation

After a terminal approval transition (applied, denied, cancelled, expired, invalidated or error) the server plugin sends a single synthetic product event via `ctx.session.synthetic` (delivery `queue`, deterministic message ID) to the originating session. The event is explicitly labelled as product-generated, not user input; entry titles and all outcome strings are data to report only. The agent is instructed to summarize the engine outcome without calling tools or changing the cache. Delivery failures remain recoverable because the engine stores the outcome and delivery marker; `approval sync` retries undelivered outcomes and the native message ID deduplicates retries. Session busy is handled by the native queue, without interrupting the current turn.
