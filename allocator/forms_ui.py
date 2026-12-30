"""Optional registration import tool, separate from saved allocation projects."""
from hashlib import sha256
import pandas as pd
import streamlit as st
from .forms_import import convert, csv_template


# The import produces an updated workbook for review rather than directly changing a saved
# allocation.
def render():
    st.subheader('Import registration responses')
    st.caption('Download Google Forms responses as CSV. Merge them into a copy of your conference workbook. No account connection is needed.')
    with st.expander('Form setup and CSV column names'):
        st.write('Use the question titles in the CSV template. Google Forms adds Timestamp automatically. Use short answers for counts and comma-separated rankings; use the committee names in your workbook (JCC group names, not sides). Match the response sheet timezone to your conference.')
        st.download_button('Download response column template', csv_template(), 'registration_responses_template.csv', 'text/csv', key='forms-template', on_click='ignore')
    base = st.file_uploader('Conference workbook (latest copy)', type=['xlsx','xlsm'], key='forms-base')
    response = st.file_uploader('Google Forms responses (.csv)', type=['csv'], key='forms-responses')
    date_format = st.selectbox('Response date format', ['US','Day first'], format_func=lambda x: 'Month/day/year' if x=='US' else 'Day/month/year', key='forms-date')
    confirm = st.checkbox('Include valid new registrations in assignments (Confirmed)', value=True, key='forms-confirm')
    st.caption('Uncheck only if a registration is not yet accepted. Payment is not tracked. Existing schools and their statuses are never changed.')
    if not base or not response:
        return
    content, csv_bytes = base.getvalue(), response.getvalue()
    key = (sha256(content).hexdigest(),sha256(csv_bytes).hexdigest(),date_format,confirm,base.name)
    if st.button('Prepare updated workbook', key='forms-prepare', type='primary'):
        st.session_state.pop('forms-result',None)
        try:
            result = convert(base.name,content,csv_bytes,status='Confirmed' if confirm else 'Pending',date_format=date_format)
            st.session_state['forms-result'] = (key,result)
        except Exception as exc:
            st.error(str(exc))
    saved = st.session_state.get('forms-result')
    if not saved or saved[0] != key:
        return
    data, added, skipped, warnings = saved[1]
    st.success(f'{len(added)} new registrations · {len(skipped)} unchanged responses skipped')
    if added:
        st.dataframe(pd.DataFrame([{'School':r.school,'Delegates':r.total,'Crisis':r.crisis,'GA':r.ga,'Spec/JCC':r.spec,'Status':r.status} for r in added]),hide_index=True,use_container_width=True)
    for w in warnings:
        st.caption(w)
    st.download_button('Download updated workbook',data,'conference_registrations_updated.xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='forms-result-download',on_click='ignore')
    st.caption('Before initial assignments: open the downloaded workbook as a new project. After locking: use your original project and upload the latest updated workbook in Changes; new registrations must be Confirmed and in the selected later round. Do not replace the saved original.')
