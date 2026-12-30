"""Conservative, offline NLP proposals. No comment can approve itself."""
import argparse
import csv
import hashlib
import json
import re
from dataclasses import dataclass, asdict, replace
from pathlib import Path
from .special_requests import HEADERS

NUMBERS = dict(zip('zero one two three four five six seven eight nine ten eleven twelve'.split(), range(13)))
NUM = r'(?:\d{1,6}|'+ '|'.join(NUMBERS) + r')'
UNIT = r'(?:delegates?|people|students?|positions?|spots?|seats?|countr(?:y|ies)|characters?)'

@dataclass(frozen=True)
# A proposal is just an interpretation of the comment. It is not permission to make the actual
# change.
class Proposal:
    school: str
    source: str
    clause: str
    target_type: str = ''
    target: str = ''
    relation: str = ''
    quantity: int | None = None
    unit: str = ''
    strength: str = ''
    issue: str = ''

    @property
    def ready(self):
        return not self.issue

    def row(self):
        digest = hashlib.sha256(json.dumps(asdict(self), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        reason = ('Review required: '+self.issue+' | ' if self.issue else 'Proposed; verify intent | ') + 'Source comment: '+self.source
        return dict(zip(HEADERS, ['NLP-'+digest,self.school,self.target_type,self.target,
                    self.relation,'' if self.quantity is None else str(self.quantity),self.unit,self.strength,'Pending',reason]))


# Build the list from this conference. A committee name from a different year is not necessarily
# a valid choice.
def catalog(conf):
    entries = [(c.name,'Committee',[c]) for c in conf.committees]
    groups = sorted({c.jcc_group for c in conf.committees if c.jcc_group})
    entries += [(g,'JCC group',[c for c in conf.committees if c.jcc_group==g]) for g in groups]
    # Longest first prevents the JCC group from swallowing a named side.
    return sorted(entries,key=lambda e:(-len(e[0]),e[0]))


# Explicit aliases only; never fuzzy-match arbitrary committee names. A configured
# exact name always wins over an alias. Canonical targets remain unchanged.
ALIASES = {
    'who': ('W.H.O.', 'World Health Organization', 'World Health Organisation'),
    'disec': ('D.I.S.E.C.', 'Disarmament and International Security Committee'),
    'unodc': ('U.N.O.D.C.', 'United Nations Office on Drugs and Crime'),
    'eu': ('E.U.', 'European Union'),
    'icj': ('I.C.J.', 'International Court of Justice'),
    'security council': ('UNSC', 'U.N.S.C.', 'United Nations Security Council'),
}


def find_targets(text, entries):
    hits = []
    for name,kind,committees in entries:
        for m in re.finditer(r'(?<!\w)'+re.escape(name)+r'(?!\w)',text,re.I):
            if not any(m.start()<end and m.end()>start for start,end,*_ in hits):
                hits.append((m.start(),m.end(),name,kind,committees))
    aliases = [(alias, name, kind, committees) for name,kind,committees in entries
               if kind == 'Committee' for alias in ALIASES.get(name.casefold(), ())]
    for alias,name,kind,committees in sorted(aliases, key=lambda a: -len(a[0])):
        for m in re.finditer(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',text,re.I):
            if not any(m.start()<end and m.end()>start for start,end,*_ in hits):
                hits.append((m.start(),m.end(),name,kind,committees))
    return sorted(hits)


# This is intentionally not trying to understand all English. The aim is to help with common
# requests and leave the more complicated ones for the organizer to read.
def parse_comment(conf, school, source):
    """One proposal per sentence; incomplete/unsupported clauses remain auditable.

    Only exact configured names are recognized. Conditional alternatives, multi-target
    clauses, ranking changes and unsupported language abstain rather than guessing.
    """
    if not source or not source.strip(): return []
    entries = catalog(conf)
    proposals = []
    # Split only sentence endings, not semicolons or conjunctions: those can carry scope.
    clauses = re.split(r'(?<=[.!?])\s+(?=[A-Z])|\n+', source.strip())
    for clause in clauses:
        clause=clause.strip()
        if not clause: continue
        hits=find_targets(clause,entries)
        def unresolved(issue, **kw):
            if len(hits)==1:
                kw.setdefault('target',hits[0][2])
                kw.setdefault('target_type',hits[0][3])
            return Proposal(school,source,clause,issue=issue,**kw)
        # A sentence introducing an alternative or cross-clause qualification must be reviewed as a whole.
        if re.search(r'\b(?:otherwise|instead|alternative|provided|unless|only if|on condition|on each side|both sides|if needed|if we|but|however|rather than|except|or)\b',clause,re.I):
            proposals.append(unresolved('Conditional, alternative or qualified request; review the complete comment.'))
            continue
        if re.search(r'\b(?:prioriti[sz]e|first choice|rank(?:ing|ings)?|spread|same committee|beginner.friendly|advanced committees)\b',clause,re.I) and not re.search(r'\bexclude\b',clause,re.I):
            proposals.append(unresolved('Ranking, distribution or other unsupported intent.'))
            continue
        if len(hits)!=1:
            proposals.append(unresolved('No exact configured committee/JCC name found.' if not hits else 'Multiple targets; split or clarify the request.'))
            continue
        start,end,target,kind,committees=hits[0]
        text=(clause[:start]+' @ '+clause[end:]).casefold()
        text=text.replace('’',"'")
        text=re.sub(r'\s+',' ',text).strip().rstrip('.!?').strip()
        text=re.sub(r'\s+([,;])',r'\1',text)
        text=re.sub(r'\bthe\s+@','@',text)
        text=re.sub(r'^(?:please|pls|plz),?\s+','',text)
        text=re.sub(r',?\s+(?:please|pls|plz)$','',text)
        # Explicit exclusions; 'avoid' is deliberately soft, 'no' is hard proposal.
        hard = [r'(?:do not|don\'t) assign (?:us|our delegates|our school)(?: to)? @',r'(?:exclude|no) @(?: even though we included it in the ranking)?',r'we cannot participate in @(?: under any circumstances)?',r"(?:do not|don't) (?:put|place) (?:us|our delegates|our school) in @"]
        soft = [r'avoid @(?: if possible|; our students have limited crisis experience)?',r'we would prefer no @(?: assignments)?',r'no @,? if possible']
        if any(re.fullmatch(p,text) for p in hard+soft):
            proposals.append(Proposal(school,source,clause,kind,target,'Maximum',0,'People','Hard' if any(re.fullmatch(p,text) for p in hard) else 'Soft'))
            continue
        # 'Prefer X' is a request for at least one position, not a ranking rewrite.
        if re.fullmatch(r'we (?:would )?prefer @',text):
            proposals.append(Proposal(school,source,clause,kind,target,'Minimum',1,'Positions','Soft'))
            continue
        # Narrow anchored quantity grammar; unrecognized qualifiers are never discarded.
        prefix=r'(?:(?:ideally,?\s*)?(?:we (?:would like|would prefer|want|need|require)|can we have|could we have|give us|assign us)\s+)?'
        pat=prefix+r'(?P<rel>at least|at most|no more than|exactly)?\s*(?P<n>'+NUM+r')\s+(?P<unit>'+UNIT+r')\s+(?:in|for|from)\s+@(?P<tail> if possible| to work together as a double delegation|, with both seats assigned to our school)?'
        m=re.fullmatch(pat,text)
        if not m:
            proposals.append(unresolved('Unsupported wording or additional qualifiers; manual interpretation required.'))
            continue
        n=m['n']
        q=NUMBERS[n] if n in NUMBERS else int(n)
        raw=m['unit']
        relation={'at least':'Minimum','at most':'Maximum','no more than':'Maximum','exactly':'Exact',None:'Exact'}[m['rel']]
        strength='Hard' if re.match(r'^we (?:need|require)\b',text) and m['tail']!=' if possible' else 'Soft'
        if m['rel']=='no more than' and not m['tail']: strength='Hard'
        if raw.startswith(('delegate','student')) or raw=='people': unit='People'
        elif raw.startswith(('position','countr','character')): unit='Positions'
        elif all(c.delegates_per_position==1 for c in committees): unit='Positions'
        else:
            proposals.append(unresolved('Ambiguous spots/seats in a double-delegation target: people or positions?',relation=relation,quantity=q,strength=strength))
            continue
        if m['tail'] and m['tail']!=' if possible':
            # These two supported qualifiers explicitly require a whole double position.
            if len(committees)!=1 or committees[0].delegates_per_position!=2 or (unit,q) not in [('People',2),('Positions',1)]:
                proposals.append(unresolved('Togetherness qualifier requires clarification.',relation=relation,quantity=q,unit=unit,strength=strength))
                continue
        proposals.append(Proposal(school,source,clause,kind,target,relation,q,unit,strength))
    # A later sentence can qualify, reverse or contradict an earlier request.
    # Keep independently worded requests, but abstain on dependent/corrective
    # sentences and differing clauses concerning the same target.
    dependent = any(re.match(r"^(?:unless|if\b|but\b|however|actually|otherwise|instead|except|although|not\b|ignore|scratch|correction|i meant|we meant|we changed|we can do|we can accept|only if|on second thought)\b", p.clause, re.I) for p in proposals[1:])
    dependent = dependent or (len(proposals)>1 and any(not p.ready and re.search(
        r"\b(?:unless|if|otherwise|instead|actually|correction|ignore|approve|changed our mind|on second thought)\b", p.clause, re.I)
        for p in proposals))
    dependent = dependent or (len(proposals)>1 and any(not p.ready and not p.target
        and not re.fullmatch(r'(?:thanks|thank you|many thanks|thanks so much)[.! ]*', p.clause, re.I)
        for p in proposals))
    repeated = {p.target.casefold() for p in proposals if p.target and any(
        q.target.casefold()==p.target.casefold() and q.clause!=p.clause for q in proposals)}
    # If a later sentence changes the meaning of an earlier one, a confident-looking exclusion
    # would be misleading. Keep the source text and clear the suggested constraint.
    def caution(p):
        if dependent or p.target.casefold() in repeated:
            return replace(p, relation='', quantity=None, unit='', strength='',
                issue='Cross-sentence qualification or repeated target; review the complete comment.')
        return p
    # Deduplicate exact repetitions to keep stable unique IDs.
    return list(dict.fromkeys(caution(p) for p in proposals))


def extract(conf):
    return [p for r in conf.registrations if r.status=='Confirmed' for p in parse_comment(conf,r.school,r.comments)]


def write_outputs(proposals, csv_path, audit_path, evidence=None):
    if csv_path.resolve()==audit_path.resolve(): raise ValueError('Output paths must differ')
    if csv_path.exists() or audit_path.exists(): raise ValueError('Output already exists; choose fresh filenames to protect decisions')
    for path in (csv_path,audit_path): path.parent.mkdir(parents=True,exist_ok=True)
    # Never overwrite an administrator's approval file.
    created=[]
    try:
        with csv_path.open('x',encoding='utf-8',newline='') as stream:
            created.append(csv_path)
            writer=csv.DictWriter(stream,fieldnames=HEADERS)
            writer.writeheader()
            writer.writerows(p.row() for p in proposals)
        with audit_path.open('x',encoding='utf-8') as stream:
            created.append(audit_path)
            json.dump([asdict(p)|{'ready_for_review':p.ready,'request_id':p.row()['Request ID'],'status':'Pending'}|({'extraction_evidence': evidence.get(p.row()['Request ID'], {})} if evidence is not None else {}) for p in proposals],stream,indent=2,ensure_ascii=False)
    except Exception:
        for path in created: path.unlink(missing_ok=True)
        raise


def main():
    from .ingestion import load_conference
    from .validation import validate
    from .special_requests import validate_requests
    parser=argparse.ArgumentParser(description='Extract pending rule-based special-request proposals; never runs the optimizer')
    parser.add_argument('workbook',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--audit',type=Path,required=True)
    args=parser.parse_args()
    try:
        conf,errors,_=validate(load_conference(args.workbook))
        if errors: raise ValueError('; '.join(errors))
        proposals=extract(conf)
        assert not validate_requests(conf,[p.row() for p in proposals])
        write_outputs(proposals,args.output,args.audit)
        print('REVIEW ONLY — all proposals Pending; zero approved constraints; no optimization performed.')
        print(f'Comments: {len({p.school for p in proposals})} | Proposals: {len(proposals)} | Structured: {sum(p.ready for p in proposals)} | Needs clarification: {sum(not p.ready for p in proposals)}')
        for p in proposals:
            print(f'{p.school} | '+(f'{p.strength}: {p.relation} {p.quantity} {p.unit} in {p.target}' if p.ready else 'REVIEW: '+p.issue))
        print('Review CSV:',args.output,'| Audit JSON:',args.audit)
        return 0
    except (ValueError,OSError,KeyError) as exc:
        print('ERROR:',exc)
        return 1

if __name__=='__main__': raise SystemExit(main())
