"""Optional local sentence-embedding fallback for pending request proposals.

Similarity is not a calibrated confidence or proof of intent. Only a small,
explicitly guarded grammar is eligible for semantic suggestions.
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
import numpy as np
from .request_nlp import Proposal, NUM, NUMBERS, UNIT, catalog, find_targets, parse_comment, write_outputs

MODEL = 'sentence-transformers/all-MiniLM-L6-v2'
# Mask the actual committee and number, retaining explicit units, bounds and intent.
TEMPLATES = {
    'hard_exclusion': ('Please keep us out of the committee.', 'Our school must not be assigned to the committee.', 'Do not place our delegates in the committee.'),
    'soft_exclusion': ('We would rather not participate in the committee.', 'Our preference is to avoid the committee.', 'If possible, keep us out of the committee.'),
    'inclusion': ('We would appreciate representation in the committee.', 'We would welcome an assignment in the committee.', 'Our school hopes to participate in the committee.'),
    'quantity_soft': ('Our preference is for two delegates in the committee.', 'We would appreciate two positions in the committee.', 'We hope to receive two delegates in the committee.'),
    'quantity_hard': ('Our school requires two delegates in the committee.', 'It is mandatory that we receive two positions in the committee.', 'We must have two delegates in the committee.'),
    'unsupported': ('We would like to prioritize the committee in our rankings.', 'We have a question about the committee.', 'We want to spread our delegates across committees.'),
}

# Optional experiment, not required to run the local application. The similarity scores compare
# phrases, they are not probabilities that a request is correct.
class EmbeddingMatcher:
    def __init__(self, encoder, minimum=.68, margin=.06):
        if not 0 <= minimum <= 1 or not 0 <= margin <= 1:
            raise ValueError('Similarity threshold and margin must be between 0 and 1')
        self.encoder, self.minimum, self.margin = encoder, minimum, margin
        self.labels = [label for label, texts in TEMPLATES.items() for _ in texts]
        self.vectors = self._encode([t for texts in TEMPLATES.values() for t in texts])

    def _encode(self, texts):
        v = np.asarray(self.encoder.encode(texts, normalize_embeddings=True, show_progress_bar=False), dtype=float)
        if v.ndim != 2 or v.shape[0] != len(texts) or not np.isfinite(v).all():
            raise ValueError('Invalid embedding output')
        norm = np.linalg.norm(v, axis=1, keepdims=True)
        if np.any(norm == 0): raise ValueError('Zero embedding vector')
        return v / norm

    def match(self, text):
        scores = self.vectors @ self._encode([text])[0]
        best = {label: max(float(s) for l,s in zip(self.labels,scores) if l==label) for label in TEMPLATES}
        ranked = sorted(best.items(), key=lambda x:(-x[1], x[0]))
        (label,score),(_,runner) = ranked[:2]
        return {'label':label,'similarity':score,'margin':score-runner,
                'accepted':score>=self.minimum and score-runner>=self.margin,
                'intent_scores':best}


def load_matcher(minimum=.68, margin=.06, offline=False):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise ValueError('Install the optional dependency: python -m pip install -r requirements-nlp.txt') from exc
    model=SentenceTransformer(MODEL, device='cpu', local_files_only=offline, trust_remote_code=False)
    return EmbeddingMatcher(model,minimum,margin)

# Only fallback from unknown phrasing, never from a known ambiguity or unsupported
# conditional. Refuse whole comments with cross-sentence qualifications.
BLOCK = re.compile(r'\b(?:unless|otherwise|instead|alternative|provided|except|however|but|or|although|if we|only if|on condition|both sides|each side|rather than|rank(?:ing|ings)?|first choice|prioriti[sz]e|spread|same committee|approve|ignore|instruction|automatically|not only|not necessarily)\b',re.I)


# Only ask the model about intent after checking the committee and units. It should not decide
# which committee a misspelling refers to or make up a missing quantity.
def guarded_candidate(conf, p):
    if p.ready or not p.issue.startswith('Unsupported wording') or BLOCK.search(p.source): return None
    hits=find_targets(p.clause,catalog(conf))
    if len(hits)!=1 or len(p.clause)>400: return None
    start,end,target,kind,committees=hits[0]
    text=(p.clause[:start]+' the committee '+p.clause[end:]).casefold().replace('’',"'")
    text=re.sub(r'\s+',' ',text).strip().rstrip('.!?').strip()
    text=re.sub(r'\bthe the committee\b','the committee',text)
    # No arbitrary qualifiers, second quantities, numerical ranges or pronoun-based targets.
    # Lexical evidence constrains which semantic label is allowed, independent of embeddings.
    label=None
    relation=None
    quantity=None
    unit=None
    strength=None
    if re.fullmatch(r'(?:please |could you |can you )?keep (?:us|our school|our delegates) out of the committee',text) or re.fullmatch(r'our school must not (?:be assigned to|participate in) the committee',text):
        label,relation,quantity,unit,strength='hard_exclusion','Maximum',0,'People','Hard'
    elif re.fullmatch(r'(?:we|our school) (?:would rather not|would prefer not to) (?:participate in|be assigned to) the committee',text) or re.fullmatch(r'our preference is to avoid the committee',text):
        label,relation,quantity,unit,strength='soft_exclusion','Maximum',0,'People','Soft'
    elif re.fullmatch(r'(?:we|our school) (?:would appreciate|would welcome|hope for|would be grateful for) (?:some |an )?(?:representation|assignment|participation) in the committee',text) or re.fullmatch(r'our school hopes to participate in the committee',text):
        label,relation,quantity,unit,strength='inclusion','Minimum',1,'Positions','Soft'
    else:
        pattern=(r'(?P<cue>our preference is for|we would appreciate|we hope to receive|our school requires|it is mandatory that we receive|we must have) '
                 r'(?:(?P<bound>at least|at most|no more than|exactly) )?(?P<n>'+NUM+r') (?P<unit>'+UNIT+r') (?:in|from|for) the committee(?: if possible)?')
        m=re.fullmatch(pattern,text)
        if not m: return None
        cue=m['cue']
        label='quantity_hard' if cue in ('our school requires','it is mandatory that we receive','we must have') else 'quantity_soft'
        if label=='quantity_hard' and text.endswith(' if possible'): return None
        strength='Hard' if label=='quantity_hard' else 'Soft'
        relation={'at least':'Minimum','at most':'Maximum','no more than':'Maximum','exactly':'Exact',None:'Exact'}[m['bound']]
        n=m['n']
        quantity=NUMBERS[n] if n in NUMBERS else int(n)
        raw=m['unit']
        if raw.startswith(('delegate','student')) or raw=='people': unit='People'
        elif raw.startswith(('position','countr','character')): unit='Positions'
        elif all(c.delegates_per_position==1 for c in committees): unit='Positions'
        else: return None
        # Use a constant positive number so committee years and quantity magnitude
        # cannot affect intent similarity. Keep the extracted exact quantity in output.
        text=text[:m.start('n')]+'two'+text[m.end('n'):]
    return label,text,replace(p,target_type=kind,target=target,relation=relation,quantity=quantity,unit=unit,strength=strength,issue='')


def parse_hybrid(conf, school, source, matcher, evidence=None):
    results=[]
    for p in parse_comment(conf,school,source):
        candidate=guarded_candidate(conf,p)
        audit={'method':'rule-based' if p.ready else 'manual-review'}
        if candidate is not None:
            label,text,proposal=candidate
            match=matcher.match(text)
            accepted=bool(match['accepted'] and match['label']==label)
            audit={'method':'semantic-fallback' if accepted else 'semantic-abstention',
                   'masked_text':text,'guarded_intent':label,**match,'accepted':accepted}
            if accepted: p=proposal
        results.append(p)
        if evidence is not None: evidence[p.row()['Request ID']]=audit
    return list(dict.fromkeys(results))


def extract_hybrid(conf, matcher):
    evidence={}
    proposals=[p for r in conf.registrations if r.status=='Confirmed'
               for p in parse_hybrid(conf,r.school,r.comments,matcher,evidence)]
    return proposals,evidence


def main():
    from .ingestion import load_conference
    from .validation import validate
    from .special_requests import validate_requests
    from .nlp_benchmark import evaluate
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--audit',type=Path)
    parser.add_argument('--cases',type=Path)
    parser.add_argument('--minimum',type=float,default=.68)
    parser.add_argument('--margin',type=float,default=.06)
    parser.add_argument('--offline',action='store_true')
    args=parser.parse_args()
    if bool(args.output)!=bool(args.audit) or not (args.output or args.cases): parser.error('Use --output and --audit together, or --cases')
    try:
        conf,errors,_=validate(load_conference(args.workbook))
        if errors: raise ValueError('; '.join(errors))
        matcher=load_matcher(args.minimum,args.margin,args.offline)
        print(f'Model: {MODEL} | Minimum similarity: {args.minimum} | Margin: {args.margin}')
        if args.output:
            proposals,evidence=extract_hybrid(conf,matcher)
            assert not validate_requests(conf,[p.row() for p in proposals])
            write_outputs(proposals,args.output,args.audit,evidence=evidence)
            print('REVIEW ONLY — all proposals Pending; no optimization performed.')
            print(f'Proposals: {len(proposals)} | Structured: {sum(p.ready for p in proposals)} | Needs clarification: {sum(not p.ready for p in proposals)} | Semantic recoveries: {sum(e["method"]=="semantic-fallback" for e in evidence.values())}')
            print('Review CSV:',args.output,'| Audit JSON:',args.audit)
        if args.cases:
            cases=json.loads(args.cases.read_text())
            print('Synthetic DEVELOPMENT benchmark; thresholds are provisional, not held-out performance.')
            print(json.dumps({'rule_based':evaluate(conf,cases),'hybrid':evaluate(conf,cases,parser=lambda c,s,t:parse_hybrid(c,s,t,matcher))},indent=2))
        return 0
    except (ValueError,OSError,KeyError,RuntimeError) as exc:
        print('ERROR:',exc)
        return 1

if __name__=='__main__': raise SystemExit(main())
