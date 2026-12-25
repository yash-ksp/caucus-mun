# Delegate Assignment Tool — interface update

This update replaces only `app.py`, `.streamlit/config.toml` and `.streamlit/workspace.css`. It is compatible with the local workspace from Phase 16 (revised) and can be installed directly over the first local interface, the dark UI or the violet UI. No Google Cloud integration is required.

The conference name is the main heading. There is no logo or product wordmark. The overview uses native tables, plain status text and a small metric row. The four tabs retain the existing request editor, full assignment editor, draft selection, validation, download and simulated locking. Saved project storage and solver logic are unchanged. The local interface remains initial-round only; later rounds and amendments are not yet available through it.

Restart with `python -m streamlit run app.py --server.address 127.0.0.1 --browser.gatherUsageStats false` and open in Chrome if Safari displays a blank page.
