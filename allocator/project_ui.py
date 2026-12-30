"""Project management UI; backups contain private conference data."""
import streamlit as st
from .project_backup import projects, backup, restore


# Keep backup and restoration in the project section so organizers can use them without finding
# the hidden saved files themselves.
def render(root):
    st.subheader('Saved conferences & backups')
    st.caption('Backups include the original workbook, saved drafts, released assignments, revisions and locally saved exports. Keep them private.')
    saved = projects(root)
    if saved:
        choice = st.selectbox('Conference to back up', [p for p,_,_ in saved], format_func=lambda p: next(f'{n} · {p.name[:8]}' for q,n,_ in saved if q==p), key='backup-choice')
        issue = next(e for p,_,e in saved if p==choice)
        if issue:
            st.error(issue)
        elif st.button('Prepare backup',key='prepare-backup'):
            st.session_state.pop('prepared-backup',None)
            try:
                st.session_state['prepared-backup']=(choice, backup(choice))
            except Exception as exc:
                st.error(str(exc))
        prepared = st.session_state.get('prepared-backup')
        if not issue and prepared and prepared[0]==choice:
            st.download_button('Download conference backup (.zip)',prepared[1],f'conference-backup-{choice.name[:8]}.zip','application/zip',on_click='ignore',key='backup-download')
            st.caption('Prepare a fresh backup after any new allocation or revision.')
    else:
        st.caption('No saved conferences yet. Open a workbook to create one.')
    st.divider()
    st.subheader('Restore a conference')
    uploaded=st.file_uploader('Select a conference backup ZIP',type=['zip'],key='backup-restore')
    if uploaded is not None and st.button('Restore backup',key='restore-confirm'):
        try:
            restored=restore(root,uploaded.getvalue())
            st.success(f'Restored conference {restored.name[:8]}. Open it from Saved conference in the Assignments workspace.')
        except Exception as exc:
            st.error(str(exc))
    st.caption('Restore never overwrites an existing conference. To transfer to another computer, install the tool there and import this backup.')
