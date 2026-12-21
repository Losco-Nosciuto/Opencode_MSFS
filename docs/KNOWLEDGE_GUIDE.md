# OpenCode MSFS — Knowledge Guide

Shared semantic maintenance guide for the OpenCode MSFS knowledge cache.
Consult it when proposing or reviewing cache updates; normal tasks may proceed
without updating the cache.

## 1. What belongs in the cache

- Reusable, atomic MSFS 2024 technical facts: SDK, SimObjects, scenery,
  animations, tooling, APIs and verified platform behaviour.
- One claim per entry. Do not store generic conversation notes, project-local
  conventions or unverified guesses.
- Never invent APIs, parameters or capabilities.

## 2. Entry contract

Required entry fields: `id`, `title`, `kind`, `claim`, `status`, `statusValues`,
`confidence`, `sources`, `user`, `added`, `updated`, `resolved`, `supersedes`,
`related`, `tags`, `_notes`.

- `id` is the stable UUIDv5 of the verbatim title; it is immutable.
- `statusValues` uses the guide status ladder:
  `fact (cited)`, `fact (memory)`, `empirical`, `inferred`, `unknown`,
  `user-typed (authoritative)`.
- `status` is the readable summary consistent with `statusValues`.
- `confidence` is set only when the source explicitly states it; legacy
  `medium` remains confined to the frozen baseline fingerprint.
- `sources` lists the actual sources; `user` is set only when applicable.
- `added` is mandatory for `kind: entry`; `updated` records dated corrections;
  `resolved` marks answered open questions.
- `unknown`/`inferred` are honest uncertainty labels, never proof of
  impossibility.

## 3. Categories and relations

- An entry lives in one home category; other categories reference it through
  `crossReferences` with `{title, entryId}`.
- Cross-reference titles match the target entry title.
- `related` links entries with a short note; `supersedes` points to older
  entries retained in the cache.
- Category numbers and order are structural. Do not silently renumber.
- The Edition Trail is append-only: each committed batch adds one newest row;
  historical rows are never removed or rewritten.

## 4. Proposals and updates

- Search the cache first and deduplicate before inserting.
- Prefer updating an existing entry to creating a duplicate; preserve identity,
  immutable fields and fields not named by the update.
- A proposal is an ordinary batch of `entry.insert` / `entry.update` operations
  with `expectedRevision` for updates, a non-empty summary and an idempotency
  key. Validation checks status, references, relations and UUIDs.
- Conflicting updates to the same entry fail closed. Independent entries remain
  independent; the whole batch is atomic.
- Report missing, outdated, contradictory or uncorroborated knowledge at the
  end of a task unless the user asked otherwise.

## 5. Administrative authorization and data safety

- Agents may only submit proposals through the approved tool interface.
- Approval is a separate explicit administrative action outside OpenCode
  auto-approval and permanent permission rules. TTY is an operational barrier,
  not proof of human identity.
- Approval applies the exact proposed payload: entries, FTS index, Edition
  Trail row and receipt commit in one SQLite transaction, with a pre-write
  backup.
- Structural operations (categories, retitle, merge) are administrator CLI
  actions, not agent tools.
- Backups and JSON exports are administrative tools. Never edit the SQLite
  database or JSON cache files directly.
