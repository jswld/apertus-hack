"""Exercise the receipt DOM lifecycle without a model call or browser dependency."""
from pathlib import Path
import shutil
import subprocess
import pytest


def test_receipt_running_done_failure_sources_and_reduced_motion():
    if not shutil.which('node'):
        pytest.skip('Node required')
    html = (Path(__file__).parents[1] / 'index.html').read_text()
    helpers = html[html.index('const modelLabel='):html.index('async function readChatStream')]
    script = r'''
const assert=require('node:assert/strict');
class Element{
 constructor(tag){this.tag=tag;this.children=[];this.dataset={};this.attrs={};this.textContent='';this.open=false;this.isConnected=true;this.classes=new Set();this.classList={add:x=>this.classes.add(x),remove:x=>this.classes.delete(x)}}
 append(n){n.remove();this.children.push(n);n.parent=this}
 remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null}}
 replaceChildren(){this.children=[]}
 setAttribute(k,v){this.attrs[k]=v}
 scrollIntoView(){this.scrolled=true}
}
const chat=new Element('chat'),$=()=>chat;
function node(tag,text,parent,className){const n=new Element(tag);n.textContent=text??'';n.className=className;if(parent)parent.append(n);return n}
function source(p,path,label){node('button',label,p).path=path}
let reduced=false,now=0,intervals=new Map(),next=0,tasks=[];
global.performance={now:()=>now};global.window={matchMedia:()=>({matches:reduced})};
global.setInterval=fn=>{intervals.set(++next,fn);return next};global.clearInterval=id=>intervals.delete(id);
global.setTimeout=fn=>tasks.push(fn);
function all(n){return [n,...n.children.flatMap(all)]}function text(n){return all(n).map(x=>x.textContent).join(' ')}
''' + helpers + r'''
const receipt=startReceipt(),box=chat.children[0];
assert(box.open);assert(text(box).includes('Working on it…'));assert.equal(intervals.size,1);
receipt.update({id:'read',status:'running',label:'Reading records',model:'apertus-v1-5-70b'});
let row=all(box).find(n=>n.tag==='li');assert.equal(row.dataset.state,'running');assert.equal(row.children[0].attrs['aria-label'],'In progress');assert(text(row).includes('Apertus 70B'));
now=4000;for(const fn of intervals.values())fn();assert(text(box).includes('4 s'));
receipt.update({id:'read',status:'done',label:'Records read',sources:[{path:'/payments?tab=pending',label:'Source'}]});
assert.equal(row.dataset.state,'done');assert.equal(row.children[0].textContent,'✓');assert.equal(all(box).filter(n=>n.tag==='li').length,1);
const answer=node('section','Answer',chat);now=6200;
receipt.finish({models:['apertus-v1-5-70b','unknown-model'],processing:{notice:'Private processing',detail:'Inside bank'},steps:[]});
assert.equal(chat.children.at(-1),box);assert.equal(chat.children[0],answer);assert(box.classes.has('collapsing'));
for(const fn of tasks)fn();tasks=[];assert.equal(box.open,false);assert.equal(intervals.size,0);
assert(text(box).includes('What TrustRoom looked at · 1 step · 6.2 s'));assert(text(box).includes('Models used: Apertus 70B, unknown-model'));assert(text(box).includes('Inside bank'));assert(all(box).some(n=>n.path==='/payments?tab=pending'));
const failed=startReceipt();failed.update({id:'one',label:'Read',status:'running'});failed.finish(null,true);const failure=chat.children.at(-1);assert(failure.open);assert.equal(all(failure).find(n=>n.tag==='li').dataset.state,'failed');assert.equal(intervals.size,0);
reduced=true;const instant=startReceipt();instant.finish({steps:[]});assert.equal(chat.children.at(-1).open,false);assert.equal(tasks.length,0);assert.equal(modelLabel('apertus-v1-5-8b'),'Apertus 8B');
'''
    result = subprocess.run(['node'], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
