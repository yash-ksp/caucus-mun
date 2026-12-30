"""Reproducible synthetic workload for release auditing, not a production benchmark.

No real school or student data. A feasible allocation is constructed first, then
capacities and registrations are derived from it. Real optimizer runs are optional.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from random import Random
from time import perf_counter
import json
from openpyxl import load_workbook
from .models import Committee, Registration
from .local_workspace import read_input
from .optimizer import check_solution, category_moves
from .quality import solve_quality, QualityResult, metrics
from .lifecycle import inventory, fill_positions, schools_through
from .reporting import build_report
from .distribution import build_bundle
from io import BytesIO
from dataclasses import replace


# Construct a feasible example first and then test the optimizer on it. This helps distinguish a
# genuinely impossible conference from one where the solver has not found a solution yet.
def synthetic(base, delegates, seed=2027):
    if delegates < 10 or delegates % 10:
        raise ValueError('Stress workload uses 10 people per school; choose a multiple of 10')
    rng = Random(seed)
    # Diverse, realistic single/double and paired position types. Each school
    # receives two crisis singles, two GA doubles and four specialized singles.
    defs = [('Crisis '+str(i),'Crisis',1,None) for i in range(1,5)]
    defs += [('GA '+str(i),'GA',2,None) for i in range(1,5)]
    defs += [('Specialized '+str(i),'Spec/JCC',1,None) for i in range(1,5)]
    defs += [('Joint '+str(i)+': '+side,'Spec/JCC',1,'Joint '+str(i)) for i in range(1,3) for side in ('A','B')]
    names = [d[0] for d in defs]
    lookup={d[0]:d for d in defs}
    regs=[]
    witness={}
    used=Counter()
    comments=['No GA 1 unless GA 2 fills up.', 'pls 2 seats in GA 2', 'Our preference is for one country in GA 3.', 'No Crisis 2. Actually, we can take it.', None]
    first = min(base.phases,key=lambda p:p.start).start
    stamp = datetime.combine(first,datetime.min.time()) + timedelta(hours=10)
    for i in range(delegates//10):
        school=f'Audit School {i+1:03d}'
        a=rng.sample(names[:4],2)
        b=rng.sample(names[4:8],2)
        c=rng.sample(names[8:12],2)
        j=rng.randint(1,2)
        selected=a+b+c+[f'Joint {j}: A',f'Joint {j}: B']
        for committee in selected:
            witness[school,committee]=1
            used[committee]+=1
        crisis_rank=names[:4]
        ga_rank=names[4:8]
        spec_rank=names[8:12]+['Joint 1','Joint 2']
        for ranking in (crisis_rank,ga_rank,spec_rank):rng.shuffle(ranking)
        regs.append(Registration.model_validate({'School name':school,'Registration timestamp':stamp+timedelta(seconds=i), 'Status':'Confirmed','Total delegates':10,'Crisis requested':2,'GA requested':4,'Spec/JCC requested':4,'Crisis rankings (best first)':', '.join(crisis_rank),'GA rankings (best first)':', '.join(ga_rank),'Spec/JCC rankings (best first)':', '.join(spec_rank),'Comments / concerns':comments[i%len(comments)]}))
    committees=[]
    for name,category,seats,group in defs:
        positions=max(2,used[name]+max(1,(used[name]+9)//10))
        committees.append(Committee.model_validate({'Committee name':name,'Category':category,'Capacity (people)':positions*seats,'Delegates per position':seats,'Max positions per school':2,'JCC group (if any)':group}))
    conf=base.model_copy(update={'name':f'Synthetic stress conference — {delegates} people','committees':committees,'registrations':regs,'changes':[]})
    assert not check_solution(conf,regs,witness)
    assert category_moves(conf,regs,witness)==0
    return conf,witness


def workbook(template, conf, destination):
    """Write the synthetic workload into a copy of the real template."""
    destination=Path(destination)
    if destination.exists(): raise FileExistsError(destination)
    book=load_workbook(template)
    try:
        setup=book['Conference Setup']
        for row in setup.iter_rows(max_col=2):
            if row[0].value=='Conference name': row[1].value=conf.name
        for sheet,items,model in [('Committees',conf.committees,Committee),('Registrations',conf.registrations,Registration)]:
            ws=book[sheet]
            headers=[f.alias for f in model.model_fields.values()]
            for row in ws.iter_rows(min_row=2,max_col=len(headers)):
                for cell in row: cell.value=None
            for i,item in enumerate(items,2):
                fields=item.model_dump(by_alias=True)
                for j,header in enumerate(headers,1):
                    cell=ws.cell(i,j,fields[header])
                    cell.value=fields[header]
                    if isinstance(cell.value,str): cell.data_type='s'
        ws=book['Changes']
        for row in ws.iter_rows(min_row=2,max_col=9):
            for cell in row: cell.value=None
        destination.parent.mkdir(parents=True,exist_ok=True)
        with destination.open('xb') as out:book.save(out)
    finally:book.close()
    saved,_=read_input(destination)
    assert saved==conf
    return destination


def package(conf, witness):
    """Exercise real inventory/report/export code, without the optimizer."""
    schools=conf.registrations
    owners=fill_positions(conf,schools,witness,{})
    result=QualityResult('FEASIBLE',witness,category_moves(conf,schools,witness),True,False,0,len(schools))
    rows=[replace(p,school=owners.get(p.id)) for p in inventory(conf)]
    wb=build_report(conf,schools,result,'Synthetic stress witness',rows=rows)
    out=BytesIO()
    wb.save(out)
    wb.close()
    return owners,build_bundle(conf,owners,out.getvalue(),scope='Synthetic audit',locked=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('template',type=Path)
    p.add_argument('--delegates',type=int,nargs='+',default=[500,1000,2000])
    p.add_argument('--seconds',type=float,default=30)
    p.add_argument('--seed',type=int,default=2027)
    p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--witness-only',action='store_true',help='Generate and validate fixtures and exports without OR-Tools')
    args=p.parse_args()
    if args.seconds<=0 or len(set(args.delegates))!=len(args.delegates):p.error('Use positive time and distinct workload sizes')
    if args.output_dir.exists():p.error('Choose a new output directory')
    base,_=read_input(args.template)
    args.output_dir.mkdir(parents=True)
    results=[]
    for n in args.delegates:
        conf,witness=synthetic(base,n,args.seed)
        file=workbook(args.template,conf,args.output_dir/f'stress_{n}.xlsx')
        t=perf_counter()
        owners,bundle=package(conf,witness)
        export_s=perf_counter()-t
        (args.output_dir/f'witness_{n}.zip').write_bytes(bundle)
        row={'people':n,'schools':len(conf.registrations),'committees':len(conf.committees),'positions':len(inventory(conf)),'known_feasible':True,'witness_export_seconds':round(export_s,3),'export_bytes':len(bundle),'optimizer_status':'NOT RUN'}
        if not args.witness_only:
            t=perf_counter()
            result=solve_quality(conf,'all',args.seconds)
            row['solver_seconds']=round(perf_counter()-t,3)
            row['optimizer_status']=result.status
            row['valid']=bool(result.allocations) and not check_solution(conf,conf.registrations,result.allocations)
            if result.allocations:
                assert row['valid'], 'Invalid solver result'
                row['category_moves']=category_moves(conf,conf.registrations,result.allocations)
                scores=metrics(conf,conf.registrations,result.allocations)
                row.update({k: scores[k] for k in ('quality','legacy_quality','ranked_seat_percent','top_three_seat_percent','first_choice_seat_percent')})
                row['category_minimum_proven']=result.category_proven
                row['preference_optimum_proven']=result.quality_proven
            # A timeout is not infeasibility. A known feasible instance must never
            # be reported INFEASIBLE or MODEL_INVALID.
            if result.status in ('INFEASIBLE','MODEL_INVALID'):
                row['release_blocker']='Solver contradicted a known feasible witness'
        results.append(row)
        print(json.dumps(row),flush=True)
        (args.output_dir/'results.json').write_text(json.dumps(results,indent=2)+'\n')
    return int(any('release_blocker' in r for r in results))

if __name__=='__main__':raise SystemExit(main())
