# Reproducing the audit outputs

From the root of this folder:

```bash
python3 -m pip install -r requirements.txt
python3 scripts/analyze_pff_main.py --input data/raw/pff_main --output derived
```

The script regenerates:

- `derived/RESULTS_AUDIT.md`
- seven derived CSV tables and their Markdown renditions under `derived/tables/`
- eight PNG and eight PDF figures under `derived/figures/`
- `derived/derived_summary.json`

It performs no live network operations and does not launch Mininet or OVS.
