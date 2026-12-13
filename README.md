# Capstone – TR-DABench

Turkish data-analysis agent with self-correction, evaluated on Turkish public datasets with known data-processing traps.

| Folder | Contents | Owner |
|---|---|---|
| `data/` | Raw TÜİK files, clean tables, trap-injected copies, questions and answer key, plus the scripts that build them. See `data/README.md`. | Zehra |
| `profiler/` | Data profiler: builds the Context Card for each file (facts / hints modes), its evaluation, and agent task files with and without cards. See `profiler/README.md`. | Zehra |
| `agent/` | Docker sandbox (image, executor harness, warm-pool executor), LLM gateway and agent. See `agent/README.md`. | Kutay |

Run the data scripts from inside `data/` (commands in `data/README.md`), the profiler from inside `profiler/`, and the agent tooling from inside `agent/`.
