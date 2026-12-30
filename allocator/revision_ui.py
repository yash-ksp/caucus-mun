"""Render local revisions using the existing Streamlit theme and core engine."""
import pandas as pd
import streamlit as st
from . import local_revisions as rw, revisions as rev, lifecycle as lc
from .revision_review_ui import render as review_requests
from .distribution import revision_bundle
from .export_delivery import render_export


# Later rounds depend on the saved initial release. They are not a new allocation of the whole
# conference.
def render(project, conf, locked):
    st.subheader('Later rounds & registration changes')
    if not locked:
        st.caption('Review and lock the initial assignments in Export & lock before continuing here.')
        return
    try:
        _, chain, draft = rw.state(project, conf)
    except Exception as exc:
        st.error(str(exc))
        return
    parent = chain[-1]
    key = project.name + '-revision-' + str(parent['revision'])
    names = {r.order:r.name for r in conf.rounds}
    st.write(f"Latest locked assignments: {names[parent['round']]} · Revision {parent['revision']}")
    a,b = st.columns(2)
    regs = rev.parse_regs(parent)
    a.metric('Assigned delegates',sum(r.total for r in regs))
    b.metric('Active schools',len(regs))
    st.caption('Previously locked positions stay assigned unless a confirmed withdrawal explicitly releases them. Approved requests carry forward.')
    with st.expander('Find position IDs for withdrawals'):
        school = st.selectbox('School', sorted(r.school for r in regs), key=key+'-surrender-school') if regs else None
        if school:
            st.dataframe(pd.DataFrame([r for r in rw.positions(conf,parent) if r['Assigned school']==school]),hide_index=True,use_container_width=True)
    if draft is None:
        st.markdown('**Prepare the next allocation**')
        st.write('Use your latest workbook. Append newly confirmed late schools in Registrations, and enter additions or withdrawals in Changes. Keep all existing registration rows and previously confirmed changes unchanged.')
        st.caption('New schools must have registration dates in the selected later round. Use Changes to modify an existing school.')
        st.caption('Without an updated workbook, only already-applied changes are retained; no new change rows are processed.')
        uploaded = st.file_uploader('Updated workbook (optional if no changes)',type=['xlsx','xlsm'],key=key+'-updates')
        orders = rw.allowed_orders(conf,parent)
        order = st.selectbox('Allocation round',orders,index=len(orders)-1,format_func=lambda n:names[n],key=key+'-round')
        budget = st.selectbox('Calculation time (seconds)',[15,30,60,120],index=2,key=key+'-budget')
        try:
            if uploaded:
                updated = rw.read_updates(conf, uploaded.name, uploaded.getvalue(), parent)
            else:
                from .models import Change
                # Keep cumulative confirmed history even when no new workbook is supplied.
                updated = rev.registered_baseline(conf,parent).model_copy(update={'changes':[Change.model_validate(e) for e in parent['events']]})
            _, _, new_regs = rev.registration_update(conf,parent,updated,order)
            if new_regs:
                st.write('New registrations')
                st.dataframe(pd.DataFrame([{'School':r.school,'Delegates':r.total,'Registered':r.timestamp.isoformat()} for r in new_regs]),hide_index=True,use_container_width=True)
            # Allow request-only revisions, including changes to existing approvals.
            known, expanded, _ = rev.registration_update(conf,parent,updated,order)
            review_key=key+'-prepare-'+rev.digest([rev.dump_models(expanded.registrations),rev.dump_models(updated.changes),order])[:16]
            # Preview active scope even when only the review register may change.
            _, preview_schools, _, _, _, _ = rev.prepare_revision(conf,parent,updated,order,review_changed=True)
            request_rows=review_requests(expanded,parent.get('requests',[]),review_key,{r.school for r in preview_schools})
            schools, surviving, audit = rw.preview(conf,parent,updated,order,requests=request_rows)
            st.write(f'{len(schools)} active schools · {sum(r.total for r in schools)} delegates · {len(surviving)} preserved positions')
            if audit:
                st.dataframe(pd.DataFrame([{'School':r['school'],'Change':r['type'],'Before':r['before'],'After':r['after'],'Released positions':'; '.join(r['released'])} for r in audit]),hide_index=True,use_container_width=True)
                for r in audit:
                    if r.get('quota_reconciliation'):
                        st.warning(f"{r['school']}: returned positions differ from original requested categories. Remaining category quantities reflect retained positions plus unallocated requests: {r['quota_reconciliation']['remaining_requested']}.")
            else:
                st.caption('No newly confirmed amendments; only the selected registration round will be added.')
            if st.button('Generate revised assignments',type='primary',key=key+'-generate'):
                with st.spinner('Calculating revised assignments…'):
                    result,path = rw.generate(project,conf,updated,order,budget,requests=request_rows,expected_parent=parent)
                if path:
                    st.rerun()
                else:
                    st.error(f'{result.status}: no valid revision. Existing locks are unchanged.')
                    if result.diagnostics:
                        for finding in result.diagnostics.findings:
                            st.write(f'{finding.explanation} {finding.suggestion}')
        except Exception as exc:
            st.warning(str(exc))
    else:
        st.markdown(f"**Revision {draft['revision']} — {names[draft['round']]} draft**")
        regs = rev.parse_regs(draft)
        st.write(f'{len(regs)} active schools · {sum(r.total for r in regs)} delegates · {len(draft["surviving"])} preserved positions')
        if draft['solver']['moved']:
            if draft['solver']['category_proven']:
                st.warning(f"{draft['solver']['moved']} seats differ from requested category quantities. Review before locking.")
            else:
                st.warning('Some category quantities differ and a better fit may exist. Recalculate before locking.')
        if draft['audit']:
            st.dataframe(pd.DataFrame([{'School':r['school'],'Change':r['type'],'Before':r['before'],'After':r['after'],'Released positions':'; '.join(r['released'])} for r in draft['audit']]),hide_index=True,use_container_width=True)
            for r in draft['audit']:
                if r.get('quota_reconciliation'):
                    st.warning(f"{r['school']}: category quantities reconciled to retained positions and unallocated requests: {r['quota_reconciliation']['remaining_requested']}.")
        frame=pd.DataFrame(rw.positions(conf,draft))
        committee=st.selectbox('Filter by committee',['All committees']+[c.name for c in conf.committees],key=key+'-committee')
        school=st.selectbox('Filter by school',['All schools']+sorted(r.school for r in regs),key=key+'-school')
        if committee!='All committees': frame=frame[frame['Committee']==committee]
        if school!='All schools': frame=frame[frame['Assigned school']==school]
        st.dataframe(frame,hide_index=True,use_container_width=True,height=420)
        token=draft['created_at']
        edit_key=key+'-edit-'+token
        request_rows=review_requests(rw.draft_input(conf,draft),draft.get('requests',[]),edit_key,{r.school for r in regs})
        reservations=[]
        pins_ok=True
        with st.expander('Edit and pin available positions'):
            st.caption('Previously released positions are excluded from this editor. Change a school or tick Pin, then recalculate. Unpin rather than clearing an occupied position.')
            editable=rw.editable_positions(conf,draft)
            if editable:
                edits=st.data_editor(pd.DataFrame(editable),disabled=['Position ID','Committee','Character / country','People','Previously locked'],column_order=['Committee','Character / country','Assigned school','Pin','People','Position ID'],column_config={'Assigned school':st.column_config.SelectboxColumn('Assigned school',options=['']+sorted(r.school for r in regs)), 'Pin':st.column_config.CheckboxColumn('Pin')},hide_index=True,num_rows='fixed',key=edit_key+'-positions',use_container_width=True,height=420)
                try:
                    reservations=rw.make_reservations(conf,draft,edits.to_dict('records'))
                    st.caption(f'{len(reservations)} pinned positions on the next calculation.')
                except ValueError as exc:
                    st.error(str(exc))
                    pins_ok=False
            else:
                st.caption('No flexible positions remain.')
        mapping=lambda rs:{r['Position ID']:r['School'] for r in rs}
        dirty=not pins_ok or request_rows!=draft.get('requests',[]) or mapping(reservations)!=mapping(draft.get('reservations',[]))
        if dirty:
            st.warning('Unapplied changes. Recalculate before downloading or locking this draft.')
        budget=st.selectbox('Calculation time (seconds)',[15,30,60,120],index=2,key=edit_key+'-budget')
        if st.button('Recalculate revised assignments',disabled=not pins_ok,type='primary',key=edit_key+'-recalculate'):
            try:
                with st.spinner('Recalculating; previous assignments remain saved…'):
                    result,path=rw.recalculate(project,conf,draft,request_rows,reservations,budget)
                if path:
                    st.rerun()
                else:
                    st.error(f'{result.status}: no valid revision. Previous draft and locks are unchanged.')
                    if result.diagnostics:
                        for finding in result.diagnostics.findings:
                            st.write(f'{finding.explanation} {finding.suggestion}')
            except Exception as exc:
                st.error(str(exc))
        try:
            if not dirty:
                master = rw.report_bytes(project,conf,draft['revision'],expected=draft)
                render_export(st, project, master, lambda: revision_bundle(project,conf,draft['revision'],master,expected=draft),
                              filename=f"revision_{draft['revision']:03d}_draft.zip",
                              master_filename=f"revision_{draft['revision']:03d}_draft.xlsx",
                              key=edit_key+'-draft-export', master_label='Download master revision workbook')
        except Exception as exc:
            st.error(str(exc))
        token=draft['created_at']
        confirm=st.checkbox('I have reviewed this revision and want to lock it.',key=key+'-confirm-'+token)
        if st.button('Lock revised assignments',disabled=dirty or not confirm,type='primary',key=key+'-lock-'+token):
            try:
                rw.approve(project,conf,expected=draft)
                st.rerun()
            except Exception as exc: st.error(str(exc))
        if st.button('Archive draft and start again',key=key+'-archive-'+token):
            try:
                rw.archive(project,conf,expected=draft)
                st.rerun()
            except Exception as exc: st.error(str(exc))
    with st.expander('Locked revision history'):
        number=st.selectbox('Revision',[r['revision'] for r in chain],index=len(chain)-1,key=key+'-history')
        try:
            master = rw.report_bytes(project,conf,number)
            render_export(st, project, master, lambda: revision_bundle(project,conf,number,master),
                          filename=f'revision_{number:03d}_locked.zip', master_filename=f'revision_{number:03d}_locked.xlsx',
                          key=key+'-locked-export', label='Download all locked assignments (.zip)',
                          master_label='Download locked master workbook')
        except Exception as exc: st.error(str(exc))
