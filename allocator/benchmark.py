"""Compare the category-fit baseline and preference solver on the same synthetic input."""
import argparse
import csv
import platform
from pathlib import Path
from time import perf_counter
from . import optimizer, quality
from .local_workspace import read_input

METRICS = ('preference','worst_school','diversity','occupancy_balance','quality','legacy_quality','ranked_seat_percent','top_three_seat_percent','first_choice_seat_percent','category_moves')


# Compare against the category-fit baseline with the same input. A single run is useful for
# development but not a general estimate of performance.
def compare(conf, scope, seconds, repeats):
    schools = optimizer.select_registrations(conf, scope)
    if not schools:
        raise ValueError('No confirmed schools in selected scope')
    rows = []
    for trial in range(1, repeats+1):
        for name, solve in [('category-fit baseline',optimizer.solve),('category-first preferences',quality.solve_quality)]:
            started = perf_counter()
            result = solve(conf, scope, seconds)
            elapsed = perf_counter()-started
            errors = optimizer.check_solution(conf,schools,result.allocations) if result.allocations else []
            row = dict(trial=trial, method=name, scope=scope, schools=len(schools), delegates=sum(r.total for r in schools), budget_seconds=seconds, elapsed_seconds=round(elapsed,3), status=result.status, valid=bool(result.allocations) and not errors, category_proven=getattr(result,'category_proven',result.status=='OPTIMAL'), quality_proven=getattr(result,'quality_proven',False), python=platform.python_version(), system=platform.system(), machine=platform.machine())
            if row['valid']:
                scores=quality.metrics(conf,schools,result.allocations)
                row.update({k:round(scores[k],4) for k in METRICS})
            else:
                row.update({k:'' for k in METRICS})
            rows.append(row)
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('workbook',type=Path)
    p.add_argument('--scope',choices=['initial','all'],default='initial')
    p.add_argument('--seconds',type=float,default=60)
    p.add_argument('--repeats',type=int,default=1)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.seconds<=0 or args.repeats<1: p.error('Positive budget and repeats required')
    if args.output.exists(): p.error('Output already exists; choose a new filename')
    conf,_=read_input(args.workbook)
    rows=compare(conf,args.scope,args.seconds,args.repeats)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(f"{row['method']} | {row['status']} | valid={row['valid']} | quality={row['quality']} | seconds={row['elapsed_seconds']}")
    print(f'Saved {args.output}. Synthetic simultaneous comparisons; no releases or special requests applied.')


if __name__=='__main__': main()
