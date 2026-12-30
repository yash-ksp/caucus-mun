"""Local conference workspace. Start with python -m streamlit run app.py."""
from pathlib import Path

import pandas as pd
import streamlit as st

from allocator import lifecycle as lc
from allocator.project_ui import render as render_projects
from allocator.project_backup import projects
from allocator import local_workspace as ws
from allocator.distribution import initial_bundle
from allocator.export_delivery import render_export
from allocator.revision_ui import render as render_revisions
from allocator.special_requests import validate_requests
from allocator.request_review_ui import FIELDS, apply_decision, readiness, readable_error

# Save the conference on the organizer’s own computer. This directory is private and should not
# be committed to the public repository.
ROOT = Path(__file__).resolve().parent / 'data' / 'private' / 'local_projects'
st.set_page_config(page_title='CAUCUS', layout='wide', initial_sidebar_state='expanded')

# Native widgets retain the original validation and saved-draft workflow.
# CSS is local; only static markup and numeric summary values are rendered as HTML.
stylesheet = Path(__file__).resolve().parent / '.streamlit' / 'workspace.css'
if stylesheet.is_file():
    st.markdown('<style>' + stylesheet.read_text(encoding='utf-8') + '</style>', unsafe_allow_html=True)

with st.sidebar:
    st.markdown('**CAUCUS**')
    mode = st.radio('Workspace', ['Assignments', 'Projects & backups'], key='workspace-mode')
    uploaded = None
    selected = None
    if mode == 'Assignments':
        saved_projects = projects(ROOT)
        source = st.radio('Open conference', ['Saved conference', 'New workbook'] if saved_projects else ['New workbook'], key='project-source')
        if source == 'Saved conference':
            selected = st.selectbox('Saved conference', [p for p,_,_ in saved_projects], format_func=lambda p: next(f'{n} · {p.name[:8]}' for q,n,_ in saved_projects if q==p), key='open-project')
        else:
            uploaded = st.file_uploader('Open Excel workbook', type=['xlsx', 'xlsm'])
            st.caption('Complete registration details and preferences in the Excel workbook before uploading. Upload later amendments in Changes.')
        with st.expander('Using Google Sheets?'):
            st.write('In Google Sheets, choose File → Download → Microsoft Excel (.xlsx). Then open the downloaded file here.')

if mode == 'Projects & backups':
    st.title('Projects & backups')
    render_projects(ROOT)
    st.stop()
if uploaded is None and selected is None:
    st.title('Delegate assignments')
    st.write('Open a completed conference workbook from the sidebar to get started.')
    st.caption('Excel or Google Sheets exported as Excel. Files are stored on this computer.')
    st.stop()
try:
    if selected is not None:
        project = selected
        conf, warnings = ws.load_project(project)
    else:
        project, conf, warnings = ws.import_workbook(ROOT, uploaded.name, uploaded.getvalue())
    order = ws.initial_order(conf)
    schools = lc.schools_through(conf, order)
    all_schools = [r for r in conf.registrations if r.status == 'Confirmed']
    saved = ws.attempts(project, conf)
    locked = ws.locked_attempt(project, conf)
except Exception as exc:
    st.title('Unable to open workbook')
    st.error(str(exc))
    st.caption('If the workbook contains confirmed changes, reopen the original saved conference and upload the updated workbook in Changes. Otherwise correct the input workbook.')
    st.stop()

with st.sidebar:
    st.divider()
    st.markdown('**Saved assignments**')
    # Once the initial assignments are locked, they become the reference version. Further
    # changes happen in the Changes tab.
    if locked:
        current = locked
        st.success('Initial assignments locked')
    elif saved:
        current = st.selectbox('Saved draft', saved, index=len(saved)-1,
                               format_func=lambda p: f'Draft {saved.index(p)+1:02d}',
                               key=f'version-{project.name}-{len(saved)}')
        st.caption(f'{len(saved)} saved version(s)')
    else:
        current = None
        st.caption('No draft yet')
    if not locked:
        with st.expander('Advanced settings'):
            seconds = st.selectbox('Calculation time (seconds)', [15,30,60,120], index=2, key='budget-'+project.name)
            st.caption('Longer runs may improve committee preference matching. Exact category quantities take priority.')
    st.divider()
    st.caption('Initial assignments and subsequent revisions are saved locally.')

try:
    draft = ws.read_draft(conf, current) if current else None
except Exception as exc:
    st.error(str(exc))
    st.stop()

# Include the project and draft in widget keys so that editing one conference does not reuse
# another conference’s form values.
key = project.name + '-' + (current.name if current else 'new')
review = draft.get('requests', []) if draft else ws.proposals(conf)
review_key = 'review-register-' + key
if review_key not in st.session_state:
    st.session_state[review_key] = [dict(r) for r in review]
rows = review if locked else st.session_state[review_key]
registered = sum(r.total for r in all_schools)
capacity = sum(c.capacity for c in conf.committees)
initial = sum(r.total for r in schools)
round_name = next(r.name for r in conf.rounds if r.order == order)

st.title(conf.name)
state = 'Locked (simulation)' if locked else f'Draft {saved.index(current)+1:02d}' if current else 'No draft yet'
st.caption(f'{round_name} allocation  ·  {len(schools)} schools / {initial:,} delegates  ·  {state}')

# Tabs deliberately keep all editors mounted: switching tabs cannot discard
# edits or allow export checks to see only a filtered subset of the inventory.
overview, requests_tab, assignments_tab, export_tab, changes_tab = st.tabs(['Overview', 'Requests', 'Assignments', 'Export & lock', 'Changes'])

with overview:
    a,b,c,d = st.columns(4)
    a.metric('Confirmed schools', len(all_schools))
    b.metric('Registered delegates', registered)
    c.metric('Total capacity', capacity)
    d.metric('Committees', len(conf.committees))
    st.divider()
    # Demand is calculated from registrations, not from an allocation.
    remaining = capacity - registered
    category_rows = []
    for category, attr in [('Crisis','crisis'), ('GA','ga'), ('Spec/JCC','spec')]:
        seats = sum(c.capacity for c in conf.committees if c.category == category)
        demand = sum(getattr(r, attr) for r in all_schools)
        category_rows.append({'Category': category, 'Requested': demand, 'Capacity': seats, 'Balance': seats-demand})
    category_rows.append({'Category':'Total','Requested':registered,'Capacity':capacity,'Balance':remaining})
    pending_changes = sum(c.status == 'Pending' for c in conf.changes)
    confirmed_changes = sum(c.status == 'Confirmed' for c in conf.changes)
    pending_requests = sum(r['Status'] == 'Pending' for r in rows)
    approved_requests = sum(r['Status'] == 'Approved' for r in rows)
    st.subheader('Capacity')
    st.dataframe(pd.DataFrame(category_rows), hide_index=True, use_container_width=True, height=180)
    st.caption('Balance is capacity minus registered demand, before allocation.')
    st.subheader('To review')
    st.write(f'{pending_requests} pending requests · {approved_requests} approved · {pending_changes} pending registration changes · {confirmed_changes} confirmed changes')
    st.caption('Review requests before calculating assignments. These counts reflect the original workbook. See Changes for subsequent revisions.')
    st.divider()
    st.subheader('Registered schools')
    st.caption(f'{len(all_schools)} confirmed schools · {len(review)} request proposals · Workbook validation passed.')
    if warnings:
        with st.expander(f'Input notes ({len(warnings)})', expanded=False):
            for warning in warnings:
                st.write(warning)
    if all_schools:
        st.dataframe(pd.DataFrame([{'School':r.school,'Delegates':r.total,'Crisis':r.crisis,'GA':r.ga,'Spec/JCC':r.spec,'Round scope':'Initial' if r.school in {s.school for s in schools} else 'Later'} for r in all_schools]), hide_index=True,use_container_width=True,height=290)
    with st.expander('Committee configuration'):
        st.dataframe(pd.DataFrame([{'Committee':c.name,'Category':c.category,'Seats':c.capacity,'People per position':c.delegates_per_position,'School position limit':c.max_positions_per_school} for c in conf.committees]), hide_index=True,use_container_width=True)

with requests_tab:
    st.subheader('School requests')
    st.caption('Review each comment before approving. Pending and rejected requests do not affect assignments. Decisions are saved with the next successful draft; closing the application first loses unsaved decisions.')
    if rows:
        st.dataframe(pd.DataFrame([{'#': i+1, 'School': r['School'], 'Decision': r['Status'],
            'Review': readiness(conf,r), 'Target': r['Target'], 'Source comment / review reason': r['Reason']}
            for i,r in enumerate(rows)]), hide_index=True, use_container_width=True, height=340)
        if not locked:
            idx = st.selectbox('Select a request to review', list(range(len(rows))),
                format_func=lambda i: f"{i+1:02d} · {rows[i]['School']} · {rows[i]['Target'] or 'Unspecified target'}",
                key='selected-request-'+key)
            selected = rows[idx]
            rid = selected['Request ID']
            st.write(selected['Reason'])
            st.caption('Hard = required. Soft = preferred. Do not turn conditional or ambiguous comments into constraints without checking the school’s intent.')
            # Unique widget keys for each request and applied version. No table-wide implicit edits.
            edit_key = key+'-'+rid+'-'+str(st.session_state.get('review-version-'+key,0))
            def choices(label, values, col=st):
                opts = ['']+list(values)
                old = selected[label]
                return col.selectbox(label, opts, index=opts.index(old) if old in opts else 0,
                    format_func=lambda v: v or 'Select…', key=edit_key+'-'+label)
            a,b = st.columns(2)
            target_type = choices('Target type', ['Committee','JCC group','Category'], a)
            targets = {'Committee': sorted(c.name for c in conf.committees),
                'JCC group': sorted({c.jcc_group for c in conf.committees if c.jcc_group}),
                'Category': ['Crisis','GA','Spec/JCC']}
            target = choices('Target', targets.get(target_type, []), b)
            a,b,c,d = st.columns(4)
            relation = choices('Relation', ['Minimum','Maximum','Exact'],a)
            quantity = b.text_input('Quantity', value=selected['Quantity'], key=edit_key+'-quantity')
            unit = choices('Unit', ['People','Positions'],c)
            strength = choices('Strength', ['Hard','Soft'],d)
            fields = dict(zip(FIELDS, [target_type,target,relation,quantity,unit,strength]))
            a,b,c = st.columns(3)
            decision = None
            if a.button('Leave pending',key=edit_key+'-pending'): decision='Pending'
            if b.button('Reject request',key=edit_key+'-reject'): decision='Rejected'
            if c.button('Approve request',key=edit_key+'-approve',type='primary'): decision='Approved'
            if decision:
                try:
                    st.session_state[review_key] = apply_decision(conf, rows, rid, decision, fields)
                    st.session_state['review-version-'+key] = st.session_state.get('review-version-'+key,0)+1
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
            st.caption('Use one of the three buttons to apply your decision. Unapplied field edits have no effect. Applied decisions are written to disk with the next successful calculation.')
    else:
        st.caption('No registration comments to review.')
    a,b,c = st.columns(3)
    a.metric('Pending',sum(r['Status']=='Pending' for r in rows))
    b.metric('Approved',sum(r['Status']=='Approved' for r in rows))
    c.metric('Rejected',sum(r['Status']=='Rejected' for r in rows))
    try:
        approved = validate_requests(conf, rows)
        st.caption(f'{len(approved)} approved across all rounds. Only requests from initial-round schools apply now.')
        review_ok=True
    except ValueError as exc:
        st.error(readable_error(exc,rows))
        review_ok=False

reservations=[]
pins_ok=True
with assignments_tab:
    st.subheader('Initial assignments')
    if locked:
        st.success('Initial assignments are locked in this local simulation. Editing and recalculation are disabled.')
    if draft:
        positions = ws.position_rows(conf, draft)
        pos_frame = pd.DataFrame(positions)
        assigned = sum(r['People'] for r in positions if r['Assigned school'])
        a,b,c = st.columns(3)
        a.metric('Assigned delegates',assigned)
        b.metric('Open seats',capacity-assigned)
        c.metric('Saved pinned positions',sum(r['Pin'] for r in positions))
        if draft['solver']['moved']:
            if draft['solver']['category_proven']:
                st.warning(f"{draft['solver']['moved']} seats differ from the requested category quantities. Review School Summary before locking.")
            else:
                st.warning('Some category quantities differ and a better fit may exist. Recalculate before locking.')
        with st.expander('Calculation details'):
            st.write(f"Solver status: {draft['solver']['status']} · Category reallocations: {draft['solver']['moved']} · Saved objective optimum proven: {draft['solver']['quality_proven']}")
        if locked:
            st.dataframe(pos_frame, hide_index=True, use_container_width=True, height=480)
        else:
            st.caption('Change a school or tick Pin, then recalculate. To make an occupied position flexible, unpin it rather than clearing the school. Empty-position reservations are not supported.')
            edits = st.data_editor(pos_frame, disabled=['Position ID','Committee','Character / country','People'], column_order=['Committee','Character / country','Assigned school','Pin','People','Position ID'], column_config={'Assigned school':st.column_config.SelectboxColumn('Assigned school', options=['']+[r.school for r in schools],width='medium'), 'Pin':st.column_config.CheckboxColumn('Pin'), 'Character / country':st.column_config.TextColumn('Character / country',width='medium')}, hide_index=True, num_rows='fixed', key='positions-'+key, use_container_width=True, height=480)
            try:
                reservations=ws.make_reservations(conf,draft,edits.to_dict('records'))
                st.caption(f'{len(reservations)} positions will be pinned on the next run.')
            except ValueError as exc:
                st.error(str(exc))
                pins_ok=False
        with st.expander('Browse saved assignments by committee or school'):
            st.caption('Read-only view of the saved draft. Make changes in the full assignment table above.')
            a,b=st.columns(2)
            committee_filter=a.selectbox('Committee', ['All committees']+[c.name for c in conf.committees],key='committee-filter-'+key)
            school_filter=b.selectbox('School', ['All schools']+[r.school for r in schools],key='school-filter-'+key)
            view=pos_frame
            if committee_filter!='All committees': view=view[view['Committee']==committee_filter]
            if school_filter!='All schools': view=view[view['Assigned school']==school_filter]
            st.dataframe(view,hide_index=True,use_container_width=True)
    else:
        st.write(f'{initial:,} delegates from {len(schools)} schools are ready for allocation.')
        st.caption('Generate a draft, review it, then export or lock the assignments.')
    if not locked:
        if not review_ok or not pins_ok:
            st.warning('Correct the request or assignment errors before generating a draft.')
        if st.button('Recalculate assignments' if draft else 'Generate initial assignments', type='primary', disabled=not(review_ok and pins_ok), key='generate-'+key):
            try:
                with st.spinner('Calculating assignments…'):
                    result, path = ws.generate(project,conf,rows,previous=review,reservations=reservations,time_limit=seconds)
                if path:
                    st.rerun()
                else:
                    st.error(f'{result.status}: no valid draft generated. Existing saved drafts are unchanged.')
                    if result.diagnostics:
                        for finding in result.diagnostics.findings:
                            st.write(f'{finding.explanation} {finding.suggestion}')
                        st.caption('Suggestions only. No rules or assignments were automatically changed.')
            except Exception as exc:
                st.error(str(exc))

with export_tab:
    st.subheader('Export assignments')
    if draft:
        dirty = not locked and (rows != review or not pins_ok or not review_ok)
        if not locked and pins_ok:
            mapping=lambda rs: {r['Position ID']:r['School'] for r in rs}
            dirty = not review_ok or rows != review or mapping(reservations)!=mapping(draft.get('reservations',[]))
        with st.container(border=True):
            st.write('**Excel assignment workbook**')
            st.caption('Complete saved assignments, school and committee summaries, and request outcomes.')
            if dirty:
                st.warning('Unapplied edits. Recalculate assignments before exporting or locking.')
            else:
                try:
                    master = ws.report_bytes(conf,current)
                    render_export(st, project, master, lambda: initial_bundle(project,conf,current,master),
                                  filename='initial_assignments_'+('locked' if locked else 'draft')+'.zip',
                                  master_filename='initial_assignments.xlsx', key='initial-export-'+key)
                except Exception as exc:
                    st.error(str(exc))
        if not locked:
            st.subheader('Approve & lock')
            st.caption('Simulation only. Locking preserves this exact saved draft and disables further initial-round edits. No documents are sent automatically.')
            confirm = st.checkbox('I have reviewed this saved draft and want to lock its assignments.',key='confirm-'+key)
            if st.button('Lock saved assignments', disabled=dirty or not confirm, key='lock-'+key):
                try:
                    ws.approve(project,conf,current)
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        else:
            st.success('Saved assignments are locked in this simulation.')
    else:
        st.caption('Generate a valid draft before exporting or locking assignments.')

with changes_tab:
    render_revisions(project, conf, locked)

st.divider()
st.caption('Saved on this computer in data/private/local_projects.')
