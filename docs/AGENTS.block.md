<!-- msfs-knowledge:begin v1 -->
## MSFS 2024 knowledge

For MSFS 2024 technical work (SDK, SimObjects, scenery, tooling, APIs):

- Consult the shared MSFS knowledge cache first with the `msfs` tools:
  `knowledge_search` (find candidates), `knowledge_get` (full entries,
  references, history), `knowledge_info` (schema, status legend, guide path,
  edition and integrity). Check that returned entries exist, are current and
  actually answer the question. A cache miss, or an `unknown`/`inferred`
  entry, is not proof of impossibility.
- Use your normal workflow and sources when the cache is insufficient or
  verification is needed: local MSFS SDK `Documentation` and `Samples`,
  official Microsoft/Asobo documentation, DevSupport and community sources.
  You choose how to investigate, reason and delegate.
- Complete the user's task without requiring a cache update. When relevant,
  report missing, outdated, contradictory or uncorroborated knowledge at the
  end of the task, unless the user requested otherwise.
- Propose a cache update only when useful and only with an explicit user
  request or approval. Persisted knowledge must be atomic, sourced,
  deduplicated and labelled with a valid status. Read the shared
  `KNOWLEDGE_GUIDE.md` via `knowledge_info` before proposing. Submit batch
  inserts/updates only through `knowledge_update`; approval is an explicit
  administrative action. Never edit cache or database files directly;
  structural changes are administrator CLI operations.
Durante le investigazioni complesse, privilegia la delegazione parallela ai subagenti nativi quando individui quesiti, ambiti tecnici o percorsi di ricerca indipendenti. Sfrutta questa possibilità per ampliare la copertura delle fonti, aumentare la profondità investigativa e verificare eventuali evidenze contrastanti. Mantieni piena autonomia nella scelta della strategia, delle fonti, del numero di subagenti e della suddivisione del lavoro.
<!-- msfs-knowledge:end -->
