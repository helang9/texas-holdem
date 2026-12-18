"""Build with the lab's Python environment and Pandoc, then go build."""
import base64
import json
import subprocess
import sys
from pathlib import Path

here=Path(__file__).resolve().parent
root=here.parent
lab=root/'lab'
sys.path.insert(0,str(lab))
from tests.compare_showdowns import deals
from engine.hand_evaluator import rank

fixtures=[]
for board, hands in deals():
    scores=[rank(tuple(hand),tuple(board)) for hand in hands]
    fixtures.append([board,hands,[i for i,v in enumerate(scores) if v==max(scores)]])
docs=[]
for name in ('docs/ARENA.md','docs/RULES-DRAFT.md','docs/PLAN.md','README.md','CLAUDE.md'):
    s=(lab/name).read_text()
    import re
    s=re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',s)
    s=s.replace('<details>','').replace('</details>','').replace('<summary>','### ').replace('</summary>','')
    docs.append(subprocess.check_output(['pandoc','-f','gfm-raw_html','-t','html5','--wrap=none'],input=s,text=True))
prompt='\n\n'.join((lab/name).read_text() for name in ['CLAUDE.md','docs/ARENA.md','docs/RULES-DRAFT.md'])
(here/'review.txt').write_text(prompt)
engine='\n'.join((root/'src'/file).read_text() for file in ['cards.js','evaluator.js'])
engine=re.sub(r'^import .*$', '',engine,flags=re.M).replace('export ','')
engine=engine[:engine.index('// Fisher')] + engine[engine.index('const HAND_CATEGORIES'):]
bundle=subprocess.check_output(['git','archive','--format=zip','--prefix=texas-holdem/','HEAD','--','.',':(exclude)desktop'],cwd=root)
data=json.dumps(dict(fixtures=fixtures,docs=docs,prompt=prompt,zip=base64.b64encode(bundle).decode()),ensure_ascii=False).replace('<','\\u003c')
s=(here/'shell.html').read_text()
for k,v in {'__STYLES__':(here/'style.css').read_text(),'__ART__':(here/'art.svg').read_text(),'__ENGINE__':engine,'__APP__':(here/'app.js').read_text(),'__DATA__':data}.items():
    assert s.count(k)==1
    s=s.replace(k,v)
(here/'PokerAILab.html').write_text(s)
