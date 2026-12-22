# Refresh tools for the forensic index

Read-only generators used on 2026-12-18. Order:
1. Clone the repo to /home/user/repo; dump API data to /home/user/fx/api with `gh api` (workflows, runs per workflow, artifacts pages 1..N, branches, compare main...branch per branch, pulls, issues, releases).
2. `python3 wf.py`, `scr.py`, `data.py` (write JSON to /home/user/fx).
3. `python3 build_csv.py` and `edges.py` write the CSVs in the parent folder.
edges.py is a hand-curated edge list; update it when the system changes.
