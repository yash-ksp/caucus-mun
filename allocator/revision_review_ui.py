"""Reuse single-request approval validation for later rounds."""
import pandas as pd
import streamlit as st
from .request_review_ui import FIELDS, apply_decision, readiness
from . import local_revisions as rw


# Show the review decisions carried over from the previous allocation alongside any new
# requests.
def render(conf, saved, key, active):
    register_key = key+'-review-register'
    version_key = key+'-review-version'
    if register_key not in st.session_state:
        st.session_state[register_key] = rw.review_register(conf, saved)
    rows = st.session_state[register_key]
    with st.expander('Review special requests'):
        st.caption('Previous decisions carry forward. Pending requests are not enforced. Decisions take effect after calculation.')
        eligible = [r for r in rows if r['School'] in active]
        st.write(f"{len(eligible)} requests from active schools · {sum(r['Status']=='Approved' for r in eligible)} approved")
        if not eligible:
            return rows
        st.dataframe(pd.DataFrame([{'School':r['School'],'Target':r['Target'],'Decision':r['Status'],'Review':readiness(conf,r),'Comment / reason':r['Reason']} for r in eligible]),hide_index=True,use_container_width=True,height=250)
        ids = [r['Request ID'] for r in eligible]
        by_id = {r['Request ID']:r for r in eligible}
        rid = st.selectbox('Select request',ids,format_func=lambda i:f"{by_id[i]['School']} · {by_id[i]['Target'] or 'Unspecified target'} · {ids.index(i)+1}",key=key+'-request-select')
        selected = by_id[rid]
        st.write(selected['Reason'])
        edit = key+'-'+rid+'-'+str(st.session_state.get(version_key,0))
        def choose(col,label,values):
            opts=['']+list(values)
            old=selected[label]
            return col.selectbox(label,opts,index=opts.index(old) if old in opts else 0,format_func=lambda v:v or 'Select…',key=edit+'-'+label)
        a,b = st.columns(2)
        kind=choose(a,'Target type',['Committee','JCC group','Category'])
        targets={'Committee':sorted(c.name for c in conf.committees),'JCC group':sorted({c.jcc_group for c in conf.committees if c.jcc_group}),'Category':['Crisis','GA','Spec/JCC']}
        target=choose(b,'Target',targets.get(kind,[]))
        a,b,c,d=st.columns(4)
        rel=choose(a,'Relation',['Minimum','Maximum','Exact'])
        qty=b.text_input('Quantity',value=selected['Quantity'],key=edit+'-qty')
        unit=choose(c,'Unit',['People','Positions'])
        strength=choose(d,'Strength',['Hard','Soft'])
        fields=dict(zip(FIELDS,[kind,target,rel,qty,unit,strength]))
        a,b,c=st.columns(3)
        decision=None
        if a.button('Leave pending',key=edit+'-pending'): decision='Pending'
        if b.button('Reject request',key=edit+'-reject'): decision='Rejected'
        if c.button('Approve request',key=edit+'-approve'): decision='Approved'
        if decision:
            try:
                st.session_state[register_key]=apply_decision(conf,rows,rid,decision,fields)
                st.session_state[version_key]=st.session_state.get(version_key,0)+1
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
        st.caption('Use a decision button to apply the displayed fields. Unapplied fields are ignored.')
    return rows
