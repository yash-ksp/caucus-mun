"""Development benchmark for exact structured extraction and review decisions."""
import argparse
import json
from collections import Counter
from pathlib import Path
from .ingestion import load_conference
from .validation import validate
from .request_nlp import parse_comment


# A correct abstention is useful too. We do not want higher extraction counts at the cost of
# incorrect suggestions.
def evaluate(conf, cases, parser=parse_comment):
    tp=fp=fn=review_correct=exact=0
    for case in cases:
        proposals=parser(conf,conf.registrations[0].school,case['comment'])
        got=Counter((p.target_type,p.target,p.relation,p.quantity,p.unit,p.strength) for p in proposals if p.ready)
        expected=Counter(tuple(row) for row in case['expected'])
        tp+=sum((got&expected).values())
        fp+=sum((got-expected).values())
        fn+=sum((expected-got).values())
        correct=any(not p.ready for p in proposals)==case['review']
        review_correct+=correct
        exact+=correct and got==expected
    precision=tp/(tp+fp) if tp+fp else 0
    recall=tp/(tp+fn) if tp+fn else 0
    return {'cases':len(cases),'true_positive':tp,'false_positive':fp,'false_negative':fn,
            'precision':precision,'recall':recall,'f1':2*precision*recall/(precision+recall) if precision+recall else 0,
            'review_accuracy':review_correct/len(cases) if cases else 0,
            'exact_comment_accuracy':exact/len(cases) if cases else 0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('workbook',type=Path)
    p.add_argument('--cases',type=Path,required=True)
    a=p.parse_args()
    conf,errors,_=validate(load_conference(a.workbook))
    if errors: raise SystemExit('; '.join(errors))
    cases=json.loads(a.cases.read_text())
    print('Synthetic DEVELOPMENT benchmark; not independent or held-out performance.')
    print(json.dumps(evaluate(conf,cases),indent=2))

if __name__=='__main__': main()
